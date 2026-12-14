"""The wire between the window and a worker process: calls, results, callbacks, over two private pipes.

Plain data travels by value. Everything else (a connection, an open file, a generator, a callback, an event) stays where
it is, and the other side gets a :class:`Remote` that passes calls on. Both sides run the same :class:`Peer`.

A message is four bytes of length and a pickle. The reader accepts only the classes in :data:`_MODULES` and a few
built-ins, so data from a worker that a hostile server has taken over cannot run code in the window's process.
"""

from __future__ import annotations

import builtins
import collections
import io
import itertools
import pickle
import queue
import struct
import threading
import types
import weakref

_HEAD = struct.Struct(">I")
_LIMIT = 256 * 1024 * 1024
# modules whose classes may travel by value: results, configurations, errors
_MODULES = ("nikshbridge.", "paramiko.ssh_exception", "paramiko.sftp_attr", "serial.serialutil", "serial.tools.list_ports")
_BUILTINS = {"set", "frozenset", "bytearray", "complex", "slice", "range", "object", "NotImplemented"}
_OTHERS = {("collections", "OrderedDict"), ("collections", "deque"), ("datetime", "datetime"), ("datetime", "date"),
           ("datetime", "timedelta"), ("pathlib", "WindowsPath"), ("pathlib", "PosixPath"), ("pathlib", "PurePosixPath"),
           ("socket", "timeout"), ("socket", "gaierror"), ("copyreg", "_reconstructor")}
# classes of this package that hold a value without being a dataclass
_VALUES = {("nikshbridge.ssh.engine.credentials", "Secret")}
_BY_VALUE = (type(None), bool, int, float, complex, str, bytes, bytearray, list, tuple, dict, set, frozenset, type,
             BaseException)


def _is_data(kind) -> bool:
    """A class that only holds values: an error, a result, a configuration."""
    return isinstance(kind, type) and (issubclass(kind, (BaseException, tuple)) or hasattr(kind, "__dataclass_fields__")
                                       or kind.__module__ in _MODULES
                                       or (kind.__module__, kind.__name__) in _VALUES)


class WorkerGone(ConnectionError):
    """The worker process has ended; what it was asked for has no answer."""


class _Pickler(pickle.Pickler):
    def __init__(self, fh, peer):
        super().__init__(fh, protocol=4)
        self._peer = peer

    def persistent_id(self, obj):
        if isinstance(obj, Remote):
            peer, ref = object.__getattribute__(obj, "_peer"), object.__getattribute__(obj, "_ref")
            if peer is not self._peer:
                raise TypeError("an object of one worker cannot be given to another")
            return ("yours", ref)
        if isinstance(obj, _Method):
            return ("method", object.__getattribute__(obj.remote, "_ref"), obj.name)
        if isinstance(obj, _BY_VALUE):
            return None
        if isinstance(obj, types.FunctionType) and "<" not in obj.__qualname__ and obj.__module__.startswith("nikshbridge."):
            return None
        if isinstance(obj, threading.Event):
            return ("event", self._peer.keep(obj), obj.is_set())
        kind = type(obj)
        if kind.__module__.startswith("nikshbridge.") and hasattr(kind, "__dataclass_fields__"):
            return None
        if any((kind.__module__ + ".").startswith(m.rstrip(".") + ".") for m in _MODULES[1:]):
            return None
        if (kind.__module__, kind.__name__) in _OTHERS or (kind.__module__, kind.__name__) in _VALUES:
            return None
        return ("mine", self._peer.keep(obj), callable(obj))


class _Unpickler(pickle.Unpickler):
    def __init__(self, fh, peer):
        super().__init__(fh)
        self._peer = peer

    def persistent_load(self, pid):
        if pid[0] == "yours":
            return self._peer.kept(pid[1])
        if pid[0] == "method":
            return getattr(self._peer.kept(pid[1]), pid[2])
        if pid[0] == "event":
            return self._peer.event(pid[1], pid[2])
        return Remote(self._peer, pid[1])

    def find_class(self, module, name):
        if module == "builtins":
            value = getattr(builtins, name, None)
            if name in _BUILTINS or (isinstance(value, type) and issubclass(value, BaseException)):
                return value
        elif (module, name) in _OTHERS or (module + ".").startswith(_MODULES[0]) or module in _MODULES:
            if "." not in name:
                value = super().find_class(module, name)
                if (module, name) in _OTHERS or self._peer.trusts or _is_data(value):
                    return value
        raise pickle.UnpicklingError(f"{module}.{name} may not travel")


class Remote:
    """Stands for an object of the other process. Methods, attributes, calls, iteration and ``with`` pass through."""

    __slots__ = ("_peer", "_ref", "__weakref__")

    def __init__(self, peer, ref):
        object.__setattr__(self, "_peer", peer)
        object.__setattr__(self, "_ref", ref)
        weakref.finalize(self, peer.forget, ref).atexit = False

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        peer = self._peer
        if (self._ref, name) in peer.methods:
            return _Method(self, name)
        value = peer.ask("get", self._ref, name)
        if value == _METHOD:
            peer.methods.add((self._ref, name))
            return _Method(self, name)
        return value

    def __setattr__(self, name, value):
        self._peer.ask("set", self._ref, name, value)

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


_METHOD = "\0method"


class _Method:
    """``remote.method``: called in one trip. It keeps its object alive, as a bound method does."""

    __slots__ = ("remote", "name")

    def __init__(self, remote, name):
        self.remote, self.name = remote, name

    def __call__(self, *args, **kwargs):
        remote = self.remote
        return remote._peer.ask("call", remote._ref, self.name, args, kwargs)


class Peer:
    """One end of the wire."""

    def __init__(self, read, write, *, trusts=False, on_end=None):
        self._read, self._write = read, write
        self.trusts = trusts                      # the worker trusts the window; never the other way round
        self._on_end = on_end
        self._out = threading.Lock()
        self._numbers = itertools.count(1)
        self._waiting: dict = {}
        self._objects: dict = {}                  # ref -> [object, times sent]
        self._refs: dict = {}                     # id(object) -> ref
        self._events: dict = {}                   # ref -> our copy of the other side's event
        self._idle: queue.SimpleQueue = queue.SimpleQueue()
        self._free = 0
        self._lock = threading.Lock()
        self._gone = None
        self.methods: set = set()                 # (ref, name) known to be methods
        # dropped stand-ins are reported by the next message: a finalizer may run anywhere, also while a lock is held
        self._dropped: collections.deque = collections.deque()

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

    def forget(self, ref) -> None:
        self._dropped.append(ref)

    def _release(self, refs) -> None:
        with self._lock:
            for ref in refs:
                entry = self._objects.get(ref)
                if entry is None:
                    continue
                entry[1] -= 1
                if entry[1] <= 0:
                    del self._objects[ref]
                    self._refs.pop(id(entry[0]), None)

    def event(self, ref, is_set):
        """Our copy of an event of the other side; it is told when the original is set."""
        with self._lock:
            mine = self._events.get(ref)
            if mine is None:
                mine = self._events[ref] = threading.Event()
        (mine.set if is_set else mine.clear)()
        return mine

    # ---- messages ----
    def send(self, *message) -> None:
        fh = io.BytesIO()
        fh.write(b"\0\0\0\0")
        _Pickler(fh, self).dump(message)
        data = fh.getbuffer()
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
        number, answer = next(self._numbers), queue.SimpleQueue()
        self._waiting[number] = answer
        dropped = []
        while self._dropped:
            dropped.append(self._dropped.popleft())
        watched = self._watch(rest)
        try:
            self.send("ask", number, what, ref, rest, dropped)
            if self._gone is not None and answer.empty():
                raise WorkerGone(self._gone)
            good, value = answer.get() if not watched else self._get(answer, watched)
        finally:
            self._waiting.pop(number, None)
        if good:
            return value
        raise value

    def _watch(self, rest) -> list:
        """The events among the arguments: while the call runs, setting one here sets its copy there."""
        if not rest or len(rest) < 2:
            return []
        args = rest[1] if isinstance(rest[1], tuple) else ()
        named = rest[2] if len(rest) > 2 else {}
        return [e for e in (*args, *named.values()) if isinstance(e, threading.Event)]

    def _get(self, answer, watched):
        told = set()
        while True:
            try:
                return answer.get(timeout=0.05)
            except queue.Empty:
                for e in watched:
                    if id(e) not in told and e.is_set():
                        told.add(id(e))
                        self.send("set", self._refs.get(id(e)))

    def serve(self) -> None:
        """Read until the other side is gone. Answers go to whoever waits, each question gets a thread."""
        why = "the process has ended"
        try:
            while True:
                head = self._exactly(4)
                if head is None:
                    break
                size = _HEAD.unpack(head)[0]
                if size > _LIMIT:
                    why = "a broken message"
                    break
                data = self._exactly(size)
                if data is None:
                    break
                self._take(data)
        except (OSError, ValueError) as exc:
            why = str(exc) or why
        finally:
            self.end(why)

    def _take(self, data) -> None:
        try:
            message = _Unpickler(io.BytesIO(data), self).load()
        except Exception as exc:            # one bad answer is that call's error, never the end of the reader
            number = _number_of(data)
            waiting = self._waiting.get(number)
            if waiting is not None:
                waiting.put((False, TypeError(f"an answer could not be read: {exc}")))
            elif number:
                self.send("answer", number, False, TypeError(f"a question could not be read: {exc}"))
            return
        kind = message[0]
        if kind == "answer":
            waiting = self._waiting.get(message[1])
            if waiting is not None:
                waiting.put((message[2], message[3]))
        elif kind == "ask":
            if message[5]:
                self._release(message[5])
            self._run(message)
        elif kind == "set":
            event = self._events.get(message[1])
            if event is not None:
                event.set()

    def _exactly(self, size):
        parts = []
        while size:
            data = self._read(size)
            if not data:
                return None
            parts.append(data)
            size -= len(data)
        return parts[0] if len(parts) == 1 else b"".join(parts)

    def _run(self, message) -> None:
        with self._lock:
            fresh = self._free == 0
            if not fresh:
                self._free -= 1
        if fresh:
            threading.Thread(target=self._thread, args=(message,), name="wire", daemon=True).start()
        else:
            self._idle.put(message)

    def _thread(self, message) -> None:
        while message is not None:
            self._answer(message)
            message = None
            with self._lock:
                if self._gone is not None:
                    return
                self._free += 1
            message = self._idle.get()

    def _answer(self, message) -> None:
        _, number, what, ref, rest, _ = message
        try:
            obj = self.kept(ref)
            if what == "get":
                value = getattr(obj, rest[0])
                if isinstance(value, types.MethodType) and value.__self__ is obj:
                    value = _METHOD
            elif what == "set":
                value = setattr(obj, *rest)
            elif what == "next":
                try:
                    value = (True, next(obj))
                except StopIteration:
                    value = (False, None)
            else:
                name, args, kwargs = rest
                value = (obj if name is None else getattr(obj, name))(*args, **kwargs)
            good = True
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

    def end(self, why) -> None:
        with self._lock:
            if self._gone is not None:
                return
            self._gone = why
            free, self._free = self._free, 0
        for answer in list(self._waiting.values()):
            answer.put((False, WorkerGone(why)))
        for event in list(self._events.values()):
            event.set()                     # who waits for a cancel of a window that is gone is cancelled
        for _ in range(free):
            self._idle.put(None)
        if self._on_end is not None:
            self._on_end(why)


def _number_of(data):
    """The call number of a message that cannot be read as a whole (it is the second thing in it)."""
    import pickletools
    seen = 0
    try:
        for op, arg, _ in pickletools.genops(data):
            if op.name in ("SHORT_BINUNICODE", "BINUNICODE") and seen == 0:
                if arg not in ("answer", "ask"):
                    return None
                seen = 1
            elif seen and isinstance(arg, int) and op.name.startswith(("BININT", "LONG")):
                return arg
    except Exception:
        pass
    return None
