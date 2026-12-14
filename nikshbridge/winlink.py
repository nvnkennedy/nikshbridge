"""
Windows shortcuts (.lnk) through the shell's own ShellLink object, with ctypes:
no PowerShell to start, nothing to install. :func:`write` sets a shortcut's
target, arguments, working folder, icon, description and AppUserModelID
(``System.AppUserModel.ID``): a shortcut carrying the ID the running app sets
for its process is the one the taskbar shows that app's window and pins with,
icon and name. :func:`read` reads them back.
"""

from __future__ import annotations

import os
import uuid
from typing import Dict, Optional

_COM: Dict[str, object] = {}
_VT_LPWSTR = 31
_RPC_E_CHANGED_MODE = -2147417850       # COM already set up otherwise on this thread


def _com() -> Dict[str, object]:
    if _COM:
        return _COM
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

    class PROPVARIANT(ctypes.Structure):         # 24 bytes on 64-bit, 16 on 32-bit
        _fields_ = [("vt", wintypes.USHORT), ("r1", wintypes.USHORT),
                    ("r2", wintypes.USHORT), ("r3", wintypes.USHORT),
                    ("ptr", ctypes.c_void_p), ("pad", ctypes.c_void_p)]

    def guid(text):
        g = GUID()
        ctypes.memmove(ctypes.byref(g), uuid.UUID(text).bytes_le, 16)
        return g

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    ole32.CoUninitialize.restype = None
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = (ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
    ole32.PropVariantClear.argtypes = (ctypes.POINTER(PROPVARIANT),)
    _COM.update(
        ctypes=ctypes, wintypes=wintypes, GUID=GUID, PROPERTYKEY=PROPERTYKEY,
        PROPVARIANT=PROPVARIANT, ole32=ole32,
        # PKEY_AppUserModel_ID
        app_id=PROPERTYKEY(guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5),
        CLSID_ShellLink=guid("{00021401-0000-0000-C000-000000000046}"),
        IID_IShellLinkW=guid("{000214F9-0000-0000-C000-000000000046}"),
        IID_IPersistFile=guid("{0000010B-0000-0000-C000-000000000046}"),
        IID_IPropertyStore=guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}"))
    return _COM


def _call(obj, index: int, argtypes, *args) -> None:
    """Method *index* of COM object *obj*; OSError on a failed HRESULT."""
    ctypes = _com()["ctypes"]
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    hr = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])(obj, *args)
    if hr < 0:
        raise OSError(f"COM method {index} failed: HRESULT {hr & 0xFFFFFFFF:#010x}")


def _release(obj) -> None:
    if obj:
        ctypes = _com()["ctypes"]
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])(obj)


def _query(obj, iid):
    c = _com()
    ctypes = c["ctypes"]
    out = ctypes.c_void_p()
    _call(obj, 0, (ctypes.POINTER(c["GUID"]), ctypes.POINTER(ctypes.c_void_p)),
          ctypes.byref(iid), ctypes.byref(out))
    return out


class _Apartment:
    """COM on this thread for a ``with`` block (first-run work runs on a thread
    of its own; a thread Qt or someone else set up is used as it is)."""

    def __enter__(self):
        hr = _com()["ole32"].CoInitializeEx(None, 0x2)       # COINIT_APARTMENTTHREADED
        if hr < 0 and hr != _RPC_E_CHANGED_MODE:
            raise OSError(f"CoInitializeEx failed: {hr & 0xFFFFFFFF:#010x}")
        self._mine = hr >= 0
        return self

    def __exit__(self, *exc):
        if self._mine:
            _com()["ole32"].CoUninitialize()


def _new_link():
    c = _com()
    ctypes = c["ctypes"]
    link = ctypes.c_void_p()
    hr = c["ole32"].CoCreateInstance(ctypes.byref(c["CLSID_ShellLink"]), None, 1,
                                     ctypes.byref(c["IID_IShellLinkW"]), ctypes.byref(link))
    if hr < 0 or not link:
        raise OSError(f"no ShellLink object: HRESULT {hr & 0xFFFFFFFF:#010x}")
    return link


def write(path: str, target: str, args: str = "", workdir: str = "", icon: str = "",
          description: str = "", app_id: Optional[str] = None) -> None:
    """Create or replace the shortcut *path* (whole or not at all: written
    beside it, then renamed over it). Raises OSError."""
    if os.name != "nt":
        raise OSError("shortcuts are Windows-only")
    tmp = f"{path}.{os.getpid()}.tmp.lnk"
    try:
        with _Apartment():
            c = _com()
            ctypes, wt = c["ctypes"], c["wintypes"]
            link = _new_link()
            try:
                _call(link, 20, (wt.LPCWSTR,), target)                       # SetPath
                _call(link, 11, (wt.LPCWSTR,), args or "")                   # SetArguments
                _call(link, 9, (wt.LPCWSTR,), workdir or "")                 # SetWorkingDirectory
                if icon:
                    _call(link, 17, (wt.LPCWSTR, ctypes.c_int), icon, 0)     # SetIconLocation
                _call(link, 7, (wt.LPCWSTR,), description or "")             # SetDescription
                if app_id:
                    store = _query(link, c["IID_IPropertyStore"])
                    try:
                        text = ctypes.create_unicode_buffer(app_id)
                        value = c["PROPVARIANT"](_VT_LPWSTR, 0, 0, 0,
                                                 ctypes.cast(text, ctypes.c_void_p), None)
                        _call(store, 6, (ctypes.POINTER(c["PROPERTYKEY"]),   # SetValue
                                         ctypes.POINTER(c["PROPVARIANT"])),
                              ctypes.byref(c["app_id"]), ctypes.byref(value))
                        _call(store, 7, ())                                  # Commit
                    finally:
                        _release(store)
                persist = _query(link, c["IID_IPersistFile"])
                try:
                    _call(persist, 6, (wt.LPCWSTR, wt.BOOL), tmp, True)      # Save
                finally:
                    _release(persist)
            finally:
                _release(link)
        os.replace(tmp, path)
    except Exception as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise exc if isinstance(exc, OSError) else OSError(str(exc))


def read(path: str) -> Optional[Dict[str, Optional[str]]]:
    """``target``, ``args``, ``workdir``, ``icon`` (its file, no index) and
    ``app_id`` of the shortcut *path*; None when it cannot be read."""
    if os.name != "nt" or not os.path.isfile(path):
        return None
    try:
        with _Apartment():
            c = _com()
            ctypes, wt = c["ctypes"], c["wintypes"]
            link = _new_link()
            try:
                persist = _query(link, c["IID_IPersistFile"])
                try:
                    _call(persist, 5, (wt.LPCWSTR, wt.DWORD), path, 0)       # Load, STGM_READ
                finally:
                    _release(persist)
                buf = ctypes.create_unicode_buffer(32768)
                out: Dict[str, Optional[str]] = {}
                _call(link, 3, (wt.LPWSTR, ctypes.c_int, ctypes.c_void_p, wt.DWORD),
                      buf, len(buf), None, 0x4)                              # GetPath, RAWPATH
                out["target"] = buf.value
                _call(link, 10, (wt.LPWSTR, ctypes.c_int), buf, len(buf))   # GetArguments
                out["args"] = buf.value
                _call(link, 8, (wt.LPWSTR, ctypes.c_int), buf, len(buf))    # GetWorkingDirectory
                out["workdir"] = buf.value
                index = ctypes.c_int()
                _call(link, 16, (wt.LPWSTR, ctypes.c_int, ctypes.POINTER(ctypes.c_int)),
                      buf, len(buf), ctypes.byref(index))                    # GetIconLocation
                out["icon"] = buf.value
                store = _query(link, c["IID_IPropertyStore"])
                try:
                    value = c["PROPVARIANT"]()
                    _call(store, 5, (ctypes.POINTER(c["PROPERTYKEY"]),       # GetValue
                                     ctypes.POINTER(c["PROPVARIANT"])),
                          ctypes.byref(c["app_id"]), ctypes.byref(value))
                    try:
                        out["app_id"] = (ctypes.wstring_at(value.ptr)
                                         if value.vt == _VT_LPWSTR and value.ptr else None)
                    finally:
                        c["ole32"].PropVariantClear(ctypes.byref(value))
                finally:
                    _release(store)
                return out
            finally:
                _release(link)
    except Exception:
        return None
