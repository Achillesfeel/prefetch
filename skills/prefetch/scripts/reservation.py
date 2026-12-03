"""Reservation : keep what the holder holds from being overwritten or paged out.

Three things, all released when the holder's process ends:
  - Files. Every finished piece of the index (vectors, hashes, text) is opened so that other processes may read it
    but none may write, rename or delete it. The file records are appended through the one handle held here.
    So the only way to change the index is through the holder, which is reached through the tunnel.
  - Memory. The process's minimum working set is raised to what it holds, so Windows keeps it in RAM and does
    not page it out while other work runs.
  - Sleep. The computer is asked not to sleep while the holder is live.
On systems that are not Windows it does nothing and says so.
"""
import ctypes
import os
from pathlib import Path

GENERIC_READ, FILE_APPEND_DATA = 0x80000000, 0x0004
SHARE_READ = 0x1
OPEN_EXISTING, OPEN_ALWAYS = 3, 4
INVALID = ctypes.c_void_p(-1).value
QUOTA_LIMITS_HARDWS_MIN_ENABLE, QUOTA_LIMITS_HARDWS_MAX_DISABLE = 0x1, 0x8
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x1


class Reservation:
    def __init__(self, folder):
        self.dir = Path(folder)
        self.handles = {}
        self.windows = os.name == "nt"
        self.append_handle = None
        self.notes = []
        if self.windows:
            self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.k32.CreateFileW.restype = ctypes.c_void_p
            self.k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                             ctypes.c_uint32, ctypes.c_void_p]
            self.k32.GetCurrentProcess.restype = ctypes.c_void_p
            self.k32.SetProcessWorkingSetSizeEx.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint32]
            self.k32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
            self.k32.CloseHandle.argtypes = [ctypes.c_void_p]
        else:
            self.notes.append("not Windows: nothing is reserved")

    def hold(self, name):
        """Others may read this file; nobody may write, rename or delete it while this process lives."""
        if not self.windows or name in self.handles:
            return
        h = self.k32.CreateFileW(str(self.dir / name), GENERIC_READ, SHARE_READ, None, OPEN_EXISTING, 0, None)
        if h and h != INVALID:
            self.handles[name] = h

    def hold_all(self):
        for p in sorted(self.dir.iterdir()):
            if p.name.startswith(("vectors-", "hashes-", "texts-")) and not p.name.endswith(".tmp"):
                self.hold(p.name)
        return len(self.handles)

    def open_append(self, name="files.jsonl"):
        """The single handle through which file records are added. Others may read the file, none may write it."""
        if not self.windows:
            return
        h = self.k32.CreateFileW(str(self.dir / name), FILE_APPEND_DATA, SHARE_READ, None, OPEN_ALWAYS, 0, None)
        if h and h != INVALID:
            self.append_handle = h

    def append(self, text):
        data = text.encode("utf-8")
        done = ctypes.c_uint32(0)
        if not self.k32.WriteFile(self.append_handle, data, len(data), ctypes.byref(done), None) or done.value != len(data):
            raise OSError(ctypes.get_last_error(), "the reserved append failed")

    def pin_memory(self, megabytes):
        """Ask Windows to keep this much of the process in RAM."""
        if not self.windows:
            return False
        low = int(megabytes * 1024 * 1024)
        ok = bool(self.k32.SetProcessWorkingSetSizeEx(self.k32.GetCurrentProcess(), low, low * 2 + (512 << 20),
                                                      QUOTA_LIMITS_HARDWS_MIN_ENABLE | QUOTA_LIMITS_HARDWS_MAX_DISABLE))
        self.notes.append(f"memory: {megabytes:,.0f} MB kept in RAM" if ok else f"memory: Windows refused to pin {megabytes:,.0f} MB (error {ctypes.get_last_error()})")
        return ok

    def stay_awake(self):
        if self.windows:
            self.k32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            self.notes.append("sleep: the computer will not sleep while the holder is live")

    def release(self):
        if not self.windows:
            return
        for h in list(self.handles.values()) + ([self.append_handle] if self.append_handle else []):
            self.k32.CloseHandle(h)
        self.handles, self.append_handle = {}, None
        self.k32.SetThreadExecutionState(ES_CONTINUOUS)


def blocked(path):
    """True when writing to this file is refused: the test that a reservation holds."""
    try:
        with open(path, "ab"):
            return False
    except OSError:
        return True
