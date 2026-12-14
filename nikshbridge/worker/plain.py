"""What a worker may say to the window: plain data, written and read field by field.

No pickle on this way: reading one can set attributes on classes or call functions, and a worker may have been taken over by a hostile
server. Here a message can only become None, numbers, texts, bytes, lists, tuples, dicts, sets, an object of one of the classes in
:data:`CLASSES` with the fields named there, an error (see :mod:`.wire`), or a stand-in.
"""

from __future__ import annotations

import datetime
import importlib
import struct
from collections import deque
from pathlib import PurePath

_U32, _I64, _F64 = struct.Struct(">I"), struct.Struct(">q"), struct.Struct(">d")
_DEEPEST = 60
# (module, class) -> the fields that travel
CLASSES = {
    ("nikshbridge.results", "CommandResult"): "command exit_code stdout stderr duration host started_at cancelled",
    ("nikshbridge.results", "TransferResult"): None,
    ("nikshbridge.results", "ShellResult"): None,
    ("nikshbridge.results", "OperationResult"): "success action value error",
    ("paramiko.sftp_attr", "SFTPAttributes"): "filename longname st_size st_uid st_gid st_mode st_atime st_mtime _flags attr",
}
_ORDER = list(CLASSES)


def fields_of(kind, name):
    if CLASSES[name] is None:
        import dataclasses
        CLASSES[name] = " ".join(f.name for f in dataclasses.fields(kind))
    return CLASSES[name].split()


class Writer:
    """*refer(obj)* answers ``(tag, number)`` for what cannot travel: an object kept here, or one of the other side's."""

    def __init__(self, refer, pack_error):
        self.out = bytearray()
        self._refer, self._pack_error = refer, pack_error

    def _block(self, tag, data):
        self.out += tag
        self.out += _U32.pack(len(data))
        self.out += data

    def write(self, value, depth=0):
        out = self.out
        if depth > _DEEPEST:
            raise ValueError("the answer is nested too deeply")
        if value is None:
            out += b"N"
        elif value is True or value is False:
            out += b"T" if value else b"F"
        elif isinstance(value, str):
            self._block(b"s", value.encode("utf-8", "surrogatepass"))
        elif isinstance(value, int):
            if -(1 << 63) <= value < 1 << 63:
                out += b"i"
                out += _I64.pack(value)
            else:
                self._block(b"I", str(int(value)).encode())
        elif isinstance(value, float):
            out += b"f"
            out += _F64.pack(value)
        elif isinstance(value, (bytes, bytearray, memoryview)):
            self._block(b"b", value)
        elif isinstance(value, dict):
            out += b"d"
            out += _U32.pack(len(value))
            for key, item in value.items():
                self.write(key, depth + 1)
                self.write(item, depth + 1)
        elif isinstance(value, (list, tuple, deque, set, frozenset)):
            out += b"t" if isinstance(value, tuple) else b"e" if isinstance(value, (set, frozenset)) else b"l"
            out += _U32.pack(len(value))
            for item in value:
                self.write(item, depth + 1)
        elif isinstance(value, BaseException):
            out += b"X"
            self.write(self._pack_error(value), depth + 1)
        elif isinstance(value, (PurePath, datetime.date)):
            self._block(b"s", str(value).encode("utf-8"))
        elif (type(value).__module__, type(value).__qualname__) in CLASSES:
            name = (type(value).__module__, type(value).__qualname__)
            out += b"c"
            out += bytes([_ORDER.index(name)])
            self.write({f: getattr(value, f) for f in fields_of(type(value), name) if hasattr(value, f)}, depth + 1)
        else:
            tag, number = self._refer(value)
            out += tag
            out += _I64.pack(number)


class Reader:
    """*stand_in(number)* for an object of the worker's, *own(number)* for one it was given, *unpack_error(...)* for an error."""

    def __init__(self, data, stand_in, own, unpack_error):
        self._data, self._at = memoryview(data), 0
        self._stand_in, self._own, self._unpack_error = stand_in, own, unpack_error

    def _take(self, size):
        end = self._at + size
        if end > len(self._data):
            raise ValueError("the message ends too early")
        piece, self._at = self._data[self._at:end], end
        return piece

    def left(self):
        return self._at < len(self._data)

    def count(self):
        number = _U32.unpack(self._take(4))[0]
        if number > len(self._data) - self._at:         # each item has a byte at least
            raise ValueError("a number in the message cannot be right")
        return number

    def read(self, depth=0):
        if depth > _DEEPEST:
            raise ValueError("the message is nested too deeply")
        tag = bytes(self._take(1))
        if tag == b"N":
            return None
        if tag in b"TF":
            return tag == b"T"
        if tag == b"s":
            return str(self._take(self.count()), "utf-8", "surrogatepass")
        if tag == b"i":
            return _I64.unpack(self._take(8))[0]
        if tag == b"I":
            text = str(self._take(min(self.count(), 4000)), "ascii")
            return int(text)
        if tag == b"f":
            return _F64.unpack(self._take(8))[0]
        if tag == b"b":
            return bytes(self._take(self.count()))
        if tag in b"lte":
            items = [self.read(depth + 1) for _ in range(self.count())]
            return items if tag == b"l" else tuple(items) if tag == b"t" else set(items)
        if tag == b"d":
            return {self.read(depth + 1): self.read(depth + 1) for _ in range(self.count())}
        if tag == b"X":
            kinds, args, details, text = self.read(depth + 1)
            return self._unpack_error(kinds, args, details, text)
        if tag == b"c":
            return self._object(self._take(1)[0], self.read(depth + 1))
        if tag == b"r":
            return self._stand_in(_I64.unpack(self._take(8))[0])
        if tag == b"o":
            return self._own(_I64.unpack(self._take(8))[0])
        raise ValueError(f"unknown mark {tag!r} in the message")

    @staticmethod
    def _object(index, values):
        name = _ORDER[index]
        kind = getattr(importlib.import_module(name[0]), name[1])
        fields = fields_of(kind, name)
        if not isinstance(values, dict) or not set(values) <= set(fields):
            raise ValueError(f"{name[1]} has other fields")
        made = kind.__new__(kind)
        for field, value in values.items():
            object.__setattr__(made, field, value)
        return made
