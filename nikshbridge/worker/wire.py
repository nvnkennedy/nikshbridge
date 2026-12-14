"""The wire between the window and a worker process: calls, results, callbacks, over two private pipes.

Plain data travels by value. What has to stay where it is (a connection, an open file, a generator) is kept there, and the window gets a
:class:`Remote` that passes calls on. A callback or an event of the window may be an argument of a call.

The two ends are not equal. The worker does what the window asks. The window takes from a worker only answers and calls of the callbacks it has
handed out itself: no attribute, no method, no other object. What it sends is plain data (:mod:`.plain`), never a pickle. So a worker that a
hostile server has taken over cannot reach into the window.

A message is four bytes of length and its data: a pickle on the way to the worker, :mod:`.plain` on the way back.
"""

from __future__ import annotations

import builtins
import collections
import importlib
import io
import itertools
import os
import pickle
import queue
import struct
import threading
import time
import types
import weakref

from . import plain

_HEAD = struct.Struct(">I")
LIMIT = 256 * 1024 * 1024
# the classes whose objects travel to the worker by value: (module, name)
VALUES = {(module, name) for module, names in {
    "nikshbridge.results": "CommandResult TransferResult ShellResult OperationResult",
    "nikshbridge.ssh.engine.config": "SSHConfig FTPConfig",
    "nikshbridge.ssh.engine.credentials": "Secret",
    "paramiko.sftp_attr": "SFTPAttributes",
    "collections": "OrderedDict deque",
    "datetime": "datetime date timedelta timezone",
    "pathlib": "WindowsPath PosixPath PurePosixPath PureWindowsPath",
}.items() for name in names.split()}
# the errors that arrive as themselves, besides Python's own; any other arrives as the nearest of these it descends from, with its text
ERRORS = {
    "nikshbridge.ssh.engine.exceptions": "SSHError SSHConnectionError SSHAuthenticationError SSHTimeoutError SSHCommandError SSHCancelledError "
                                         "SSHTransferError SSHNotConnectedError FTPError CredentialError",
    "nikshbridge.ssh.engine.serial_handler": "SerialError SerialBusyError SerialMissingError",
    "nikshbridge.ssh.engine.winrm_bootstrap": "WinRMError WinRMTimeoutError WinRMUnreachableError",
    "nikshbridge.ssh.engine._transfer": "NotInPlace",
    "nikshbridge.ssh.far": "Cancelled",
    "paramiko.ssh_exception": "SSHException AuthenticationException BadAuthenticationType ChannelException ProxyCommandFailure "
                              "NoValidConnectionsError BadHostKeyException PasswordRequiredException PartialAuthentication",
}
ERRORS = {(module, name) for module, names in ERRORS.items() for name in names.split()}
_PLAIN = (type(None), bool, int, float, complex, str, bytes, bytearray, list, tuple, dict, set, frozenset)
_SAFE_BUILTINS = {"set", "frozenset", "bytearray", "complex", "slice", "range"}
_METHOD = "\0method"
# ident of the thread that must never wait for a worker (the window's); set by the program
window_thread = None
_WINDOW_WAIT = 1.0


class WorkerGone(ConnectionError):
    """The worker process has ended; what it was asked for has no answer."""


# ---- errors ----
def _name(kind):
    return kind.__module__, kind.__qualname__


def _plain(value, depth=0):
    """Whether *value* travels by value as it is (an error's details; anything else is told as text)."""
    if isinstance(value, (list, tuple, set, frozenset)):
        return depth < 4 and all(_plain(v, depth + 1) for v in value)
    if isinstance(value, dict):
        return depth < 4 and all(_plain(k, depth + 1) and _plain(v, depth + 1) for k, v in value.items())
    return isinstance(value, (*_PLAIN, BaseException)) or _name(type(value)) in VALUES


def _pack_error(exc):
    kinds = [_name(k) for k in type(exc).__mro__ if issubclass(k, BaseException)]
    args = tuple(a if _plain(a) else str(a) for a in exc.args)
    details = {k: v for k, v in getattr(exc, "__dict__", {}).items() if isinstance(k, str) and not k.startswith("__") and _plain(v)}
    if isinstance(exc, OSError) and len(args) == 2 and exc.filename is not None:
        args += (exc.filename if _plain(exc.filename) else str(exc.filename),)      # (it is not among the args an OSError shows)
    return kinds, args, details, str(exc)


def _error_class(name):
    if name[0] == "builtins":
        kind = getattr(builtins, name[1], None)
        return kind if isinstance(kind, type) and issubclass(kind, BaseException) else None
    if name == ("socket", "gaierror") or name == ("socket", "herror"):
        return getattr(importlib.import_module("socket"), name[1])
    return getattr(importlib.import_module(name[0]), name[1], None) if tuple(name) in ERRORS else None


def _unpack_error(kinds, args, details, text):
    args, text = tuple(args), str(text)
    for at, name in enumerate(kinds):
        kind = _error_class(tuple(name))
        if kind is None:
            continue
        if at and kind in (Exception, BaseException):
            break                           # nothing near: its text says more than that name
        try:
            exc = kind.__new__(kind, *args)     # not __init__: an error may take other arguments there than it keeps
            if not (isinstance(exc, OSError) and exc.filename is not None):
                exc.args = args
            exc.__dict__.update({k: v for k, v in details.items() if isinstance(k, str) and k.isidentifier() and not k.startswith("__")})
            if at and str(exc) != text:
                exc.args = (text,)
            return exc
        except Exception:
            break
    return RuntimeError(f"{kinds[0][1]}: {text}" if kinds else text)


class _Pickler(pickle.Pickler):
    def __init__(self, fh, peer, sent):
        super().__init__(fh, protocol=4)
        self._peer, self._sent = peer, sent

    def persistent_id(self, obj):
        if isinstance(obj, _PLAIN):
            return None
        if isinstance(obj, Remote):
            return ("yours", self._mine(obj), None)
        if isinstance(obj, _Callback):
            return ("yours", obj.ref, None)
        if isinstance(obj, _Method):
            return ("yours", self._mine(obj.remote), obj.name)
        if isinstance(obj, BaseException):
            return ("error", *_pack_error(obj))
        kind = type(obj)
        if _name(kind) in VALUES:
            return None
        if isinstance(obj, type) and (_name(obj) in VALUES or obj.__module__ == "builtins"):
            return None
        if isinstance(obj, (type, types.FunctionType)) and "<" not in obj.__qualname__ and (obj.__module__ or "").startswith("nikshbridge."):
            return ("function", obj.__module__, obj.__qualname__)
        ref = self._peer.keep(obj)
        self._sent.append(ref)
        if isinstance(obj, threading.Event):
            return ("event", ref, obj.is_set())
        return ("mine", ref, None)

    def _mine(self, remote):
        if object.__getattribute__(remote, "_peer") is not self._peer:
            raise TypeError("an object of one worker cannot be given to another")
        return object.__getattribute__(remote, "_ref")


class _Unpickler(pickle.Unpickler):
    """In the worker only: what the window asks for."""

    def __init__(self, fh, peer):
        super().__init__(fh)
        self._peer = peer

    def persistent_load(self, pid):
        kind, peer = pid[0], self._peer
        if kind == "mine":
            return _Callback(peer, pid[1])
        if kind == "error":
            return _unpack_error(*pid[1:])
        if kind == "yours":
            obj = peer.kept(pid[1])
            return obj if pid[2] is None else getattr(obj, pid[2])
        if kind == "event":
            return peer.event(pid[1], pid[2])
        if kind == "function":
            obj = importlib.import_module(pid[1])
            for name in pid[2].split("."):
                obj = getattr(obj, name)
            return obj
        raise pickle.UnpicklingError(f"unknown mark {kind!r}")

    def find_class(self, module, name):
        if (module, name) in VALUES:
            return getattr(importlib.import_module(module), name)
        if module == "builtins" and name in _SAFE_BUILTINS:
            return getattr(builtins, name)
        raise pickle.UnpicklingError(f"{module}.{name} may not travel")


class Remote:
    """Stands for an object of the worker. Methods, attributes, calls, iteration and ``with`` pass through."""

    __slots__ = ("_peer", "_ref", "__weakref__")

    def __init__(self, peer, ref):
        object.__setattr__(self, "_peer", peer)
        object.__setattr__(self, "_ref", ref)
        weakref.finalize(self, peer.dropped.append, ref).atexit = False

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        peer, ref = self._peer, self._ref
        if name in peer.methods.get(ref, ()):
            return _Method(self, name)
        value = peer.ask("get", ref, name)
        if isinstance(value, str) and value == _METHOD:
            peer.methods.setdefault(ref, set()).add(name)
            return _Method(self, name)
        return value

    def __setattr__(self, name, value):
        self._peer.ask("set", self._ref, name, value)

    def __delattr__(self, name):
        self._peer.ask("del", self._ref, name)

    def __call__(self, *args, **kwargs):
        return self._peer.ask("call", self._ref, None, args, kwargs)

    def __iter__(self):
        return self

    def __next__(self):
        more, value = self._peer.ask("next", self._ref)
        if not more:
            raise StopIteration
        return value

    def __enter__(self):
        return self._peer.ask("call", self._ref, "__enter__", (), {})

    def __exit__(self, *exc):
        return self._peer.ask("call", self._ref, "__exit__", (None, None, None), {})

    def __repr__(self):
        return f"<Remote {self._ref}>"


class _Method:
    """``remote.method``: called in one trip. It keeps its object alive, as a bound method does."""

    __slots__ = ("remote", "name")

    def __init__(self, remote, name):
        self.remote, self.name = remote, name

    def __call__(self, *args, **kwargs):
        remote = self.remote
        return remote._peer.ask("call", remote._ref, self.name, args, kwargs)


class _Callback:
    """In the worker: something of the window, which can be called and nothing else."""

    __slots__ = ("peer", "ref", "__weakref__")

    def __init__(self, peer, ref):
        self.peer, self.ref = peer, ref
        weakref.finalize(self, peer.dropped.append, ref).atexit = False

    def __call__(self, *args, **kwargs):
        return self.peer.ask("call", self.ref, None, args, kwargs)


def beside(obj, function, *args, **kwargs):
    """``function(*args, **kwargs)`` in the process *obj* lives in: here, or the worker *obj* stands for something of."""
    if isinstance(obj, Remote):
        return obj._peer.ask("call", 0, "run", (function, *args), kwargs)
    return function(*args, **kwargs)


class Peer:
    """One end of the wire. *serves*: this is the worker, which does what it is asked; the window only runs its own callbacks."""

    _TICK, _TICK_EVENTS = 0.5, 0.05

    def __init__(self, read, write, *, serves=False, on_end=None):
        self._read, self._write = read, write
        self.serves = serves
        self._on_end = on_end
        self._out = threading.Lock()
        self._numbers = itertools.count(1)
        self._waiting: dict = {}
        self._objects: dict = {}                  # ref -> [object, times sent]
        self._refs: dict = {}                     # id(object) -> ref
        self._copies = weakref.WeakValueDictionary()    # ref -> our copy of the window's event
        self._told: dict = {}                     # ref -> what the other side knows of our event
        self._idle: queue.SimpleQueue = queue.SimpleQueue()
        self._free = 0
        self._lock = threading.Lock()
        self._gone = None
        self.methods: dict = {}                   # ref -> names known to be methods
        # stand-ins that are gone; a finalizer only appends here (it may run anywhere, also while a lock is held), the keeper sends them
        self.dropped: collections.deque = collections.deque()
        self._trash: collections.deque = collections.deque()
        self.answered = 0                         # messages read: a sign of life

    # ---- objects that stay here ----
    def keep(self, obj) -> int:
        with self._lock:
            ref = self._refs.get(id(obj))
            if ref is None:
                ref = next(self._numbers)
                self._refs[id(obj)], self._objects[ref] = ref, [obj, 0]
            self._objects[ref][1] += 1
            return ref

    def kept(self, ref):
        try:
            return self._objects[ref][0]
        except KeyError:
            raise ReferenceError("that object is closed") from None

    def release(self, refs) -> None:
        """The other side has dropped its stand-ins. The objects go later and elsewhere: what an object does at its end may wait for a
        message, and this is the thread that reads them."""
        with self._lock:
            for ref in refs:
                entry = self._objects.get(ref)
                if entry is None:
                    continue
                entry[1] -= 1
                if entry[1] <= 0:
                    del self._objects[ref]
                    self._refs.pop(id(entry[0]), None)
                    self._told.pop(ref, None)
                    self._trash.append(entry[0])

    def _empty_trash(self) -> None:
        while self._trash:
            try:
                self._trash.popleft()
            except IndexError:
                return

    def event(self, ref, is_set):
        with self._lock:
            mine = self._copies.get(ref)
            if mine is None:
                mine = self._copies[ref] = threading.Event()
                weakref.finalize(mine, self.dropped.append, ref).atexit = False
            else:
                self.dropped.append(ref)          # one stand-in for several sendings
        (mine.set if is_set else mine.clear)()
        return mine

    # ---- messages ----
    def _plain(self, message, sent) -> bytearray:
        """A message of the worker's."""
        def refer(obj):
            if isinstance(obj, _Callback):
                return b"o", obj.ref
            ref = self.keep(obj)
            sent.append(ref)
            return b"r", ref
        writer = plain.Writer(refer, _pack_error)
        writer.out += b"\0\0\0\0"
        for part in message:
            writer.write(part)
        return writer.out

    def _pickled(self, message, sent):
        fh = io.BytesIO()
        fh.write(b"\0\0\0\0")
        _Pickler(fh, self, sent).dump(message)
        return fh.getbuffer()

    def send(self, *message) -> None:
        sent = []
        try:
            data = (self._plain if self.serves else self._pickled)(message, sent)
            if len(data) - 4 > LIMIT:
                raise ValueError(f"{(len(data) - 4) / 1e6:.0f} MB are too much for one message")
        except BaseException:
            self.release(sent)
            raise
        _HEAD.pack_into(data, 0, len(data) - 4)
        with self._out:
            if self._gone is not None:
                raise WorkerGone(self._gone)
            try:
                self._write(data)
            except (OSError, ValueError) as exc:
                raise WorkerGone(str(exc)) from None

    def ask(self, what, ref, *rest):
        if self._gone is not None:
            raise WorkerGone(self._gone)
        window = window_thread is not None and threading.get_ident() == window_thread
        if window and os.environ.get("NIKSHBRIDGE_TESTS") == "1":
            raise RuntimeError(f"the window's thread must not wait for a worker ({what} {rest[:1]})")
        number, answer = next(self._numbers), queue.SimpleQueue()
        self._waiting[number] = answer
        try:
            if window:                      # (a full pipe would hold it, too)
                def send():
                    try:
                        self.send("ask", number, what, ref, rest)
                    except Exception as exc:
                        answer.put((False, exc))
                threading.Thread(target=send, name="wire-window", daemon=True).start()
            else:
                self.send("ask", number, what, ref, rest)
            if self._gone is not None and answer.empty():
                raise WorkerGone(self._gone)
            try:
                good, value = answer.get(timeout=_WINDOW_WAIT if window else None)
            except queue.Empty:
                raise WorkerGone("no answer in time") from None
        finally:
            self._waiting.pop(number, None)
            self._empty_trash()
        if good:
            return value
        raise value

    def serve(self) -> None:
        """Read until the other side is gone. Answers go to whoever waits, each question gets a thread."""
        why = "the process has ended"
        try:
            while True:
                head = self._exactly(4)
                if head is None:
                    break
                size = _HEAD.unpack(head)[0]
                if size > LIMIT:
                    why = "a broken message"
                    break
                data = self._exactly(size)
                if data is None:
                    break
                self.answered += 1
                self._take(data)
        except (OSError, ValueError) as exc:
            why = str(exc) or why
        finally:
            self.end(why)

    def _take(self, data) -> None:
        number = None
        try:
            if self.serves:
                message = _Unpickler(io.BytesIO(data), self).load()
            else:
                reader = plain.Reader(data, lambda ref: Remote(self, ref), self._given, _unpack_error)
                message = []
                while reader.left():
                    message.append(reader.read())
                    if len(message) == 2 and message[0] == "answer":
                        number = message[1]
            kind = message[0]
        except Exception as exc:            # one bad message is that call's error, never the end of the reader
            if self.serves:
                number = _number_of(data)
                if number is not None:
                    self.send("answer", number, False, TypeError(f"the question could not be read: {exc}"))
                return
            waiting = self._waiting.get(number)
            if waiting is not None:
                waiting.put((False, TypeError(f"the answer could not be read: {exc}")))
            return
        if kind == "answer" and len(message) == 4:
            waiting = self._waiting.get(message[1])
            if waiting is not None:
                good, value = message[2:]
                waiting.put((True, value) if good is True else
                            (False, value if isinstance(value, BaseException) else RuntimeError("the worker did not say why")))
        elif kind == "ask":
            self._run(message)
        elif kind == "drop" and isinstance(message[1], list):
            self.release(message[1])
        elif kind == "event" and self.serves:
            mine = self._copies.get(message[1])
            if mine is not None:
                (mine.set if message[2] else mine.clear)()
        elif kind == "ping" and self.serves:
            self.send("pong")

    def _given(self, ref):
        """A callback that comes back as an argument: the same object, in case it is one the worker was given."""
        obj = self.kept(ref)
        if not callable(obj) or isinstance(obj, type):
            raise ValueError("a worker may only name what it was given to call")
        return obj

    def _exactly(self, size):
        parts = []
        while size:
            data = self._read(size)
            if not data:
                return None
            parts.append(data)
            size -= len(data)
        return parts[0] if len(parts) == 1 else b"".join(parts)

    # ---- what is asked of this side ----
    def _run(self, message) -> None:
        with self._lock:
            fresh = self._free == 0
            if not fresh:
                self._free -= 1
        if fresh:
            threading.Thread(target=self._thread, args=([message],), name="wire", daemon=True).start()
        else:
            self._idle.put(message)

    def _thread(self, first) -> None:
        message = first.pop()                # (taken out: a thread keeps what it was started with as long as it runs)
        while message is not None:
            self._answer(message)
            message = None
            with self._lock:
                if self._gone is not None:
                    return
                self._free += 1
            message = self._idle.get()

    def _answer(self, message) -> None:
        try:
            _, number, what, ref, rest = message
        except ValueError:
            return
        try:
            value, good = self._do(what, ref, rest), True
        except BaseException as exc:        # everything goes to the one who asked
            good, value = False, exc
        message = rest = None
        try:
            self.send("answer", number, good, value)
        except WorkerGone:
            pass
        except Exception as exc:            # an answer that does not travel
            text = f"{type(value).__name__}: {value}" if not good else f"the answer cannot travel: {exc}"
            try:
                self.send("answer", number, False, RuntimeError(text))
            except Exception:
                pass
        value = None
        self._empty_trash()

    def _do(self, what, ref, rest):
        obj = self.kept(ref)
        if not self.serves:
            # the window: only its own callbacks, called as they are
            if what != "call" or len(rest) != 3 or rest[0] is not None or not callable(obj) or isinstance(obj, (type, threading.Event)) \
                    or not isinstance(rest[1], tuple) or not isinstance(rest[2], dict):
                raise PermissionError("a worker may only call what it was given to call")
            return obj(*rest[1], **rest[2])
        if what == "get":
            value = getattr(obj, rest[0])
            return _METHOD if isinstance(value, types.MethodType) and value.__self__ is obj else value
        if what == "set":
            return setattr(obj, *rest)
        if what == "del":
            return delattr(obj, rest[0])
        if what == "next":
            try:
                return True, next(obj)
            except StopIteration:
                return False, None
        name, args, kwargs = rest
        return (obj if name is None else getattr(obj, name))(*args, **kwargs)

    # ---- from time to time ----
    def look_after(self) -> None:
        """Until the end: tell the other side what was dropped here and which events changed."""
        while self._gone is None:
            events = [(ref, entry[0]) for ref, entry in list(self._objects.items()) if isinstance(entry[0], threading.Event)]
            time.sleep(self._TICK_EVENTS if events else self._TICK)
            try:
                for ref, event in events:
                    now = event.is_set()
                    if self._told.get(ref) != now:
                        self._told[ref] = now
                        self.send("event", ref, now)
                drops = []
                while self.dropped:
                    ref = self.dropped.popleft()
                    self.methods.pop(ref, None)
                    drops.append(ref)
                if drops:
                    self.send("drop", drops)
                self._empty_trash()
            except WorkerGone:
                return
            except Exception:
                pass

    def end(self, why) -> None:
        with self._lock:
            if self._gone is not None:
                return
            self._gone = why
            free, self._free = self._free, 0
            copies = list(self._copies.values())
        for answer in list(self._waiting.values()):
            answer.put((False, WorkerGone(why)))
        for event in copies:
            event.set()                     # who waits for a cancel of a window that is gone is cancelled
        for _ in range(free):
            self._idle.put(None)
        if self._on_end is not None:
            self._on_end(why)


def _number_of(data):
    """The call number of a message that cannot be read as a whole (it is the second thing in it)."""
    import pickletools
    seen = False
    try:
        for op, arg, _ in pickletools.genops(data):
            if op.name in ("SHORT_BINUNICODE", "BINUNICODE") and not seen:
                if arg not in ("answer", "ask"):
                    return None
                seen = True
            elif seen and isinstance(arg, int) and op.name.startswith(("BININT", "LONG")):
                return arg
    except Exception:
        pass
    return None
