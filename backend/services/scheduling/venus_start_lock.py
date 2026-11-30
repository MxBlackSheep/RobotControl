"""Windows mutex shared with PyHSL across the VENUS check-to-launch interval."""
import logging
import os
import time

if os.name == 'nt':
    import _winapi
    import ctypes
    from ctypes import wintypes

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [
            ('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
            ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
            ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', wintypes.LONG), ('dwFlags', wintypes.DWORD),
            ('szExeFile', wintypes.WCHAR * wintypes.MAX_PATH),
        ]

    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for _read_entry in (_kernel32.Process32FirstW, _kernel32.Process32NextW):
        _read_entry.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
        _read_entry.restype = wintypes.BOOL
    _create_mutex = _kernel32.CreateMutexExW
    _create_mutex.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    _create_mutex.restype = wintypes.HANDLE

MUTEX_NAME = r'Global\PyHSL.VenusStart'
VISIBILITY_TIMEOUT_SECONDS = 30
_LOCK_UNAVAILABLE = "VENUS start lock cannot be opened"
_SYNCHRONIZE = 0x00100000
_MUTEX_MODIFY_STATE = 0x0001
logger = logging.getLogger(__name__)


def _hxrun_visible(pid):
    """Match the child in one process snapshot without opening a process handle."""
    snapshot = _kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snapshot == _winapi.INVALID_HANDLE_VALUE:
        return False
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        found = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            if entry.th32ProcessID == pid:
                return entry.szExeFile.lower() == 'hxrun.exe'
            found = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return False
    finally:
        _winapi.CloseHandle(snapshot)


class VenusStartLock:
    """One worker-thread acquisition. close() is safe after early release."""
    def __init__(self):
        self._handle = None

    def acquire(self) -> str | None:
        """Return the queue wait reason, or None when dispatch may continue."""
        if os.name != 'nt':
            return None
        handle = _create_mutex(None, MUTEX_NAME, 0, _SYNCHRONIZE | _MUTEX_MODIFY_STATE)
        if not handle:
            logger.warning('Cannot open VENUS start mutex: %s', ctypes.WinError(ctypes.get_last_error()))
            return _LOCK_UNAVAILABLE
        try:
            result = _winapi.WaitForSingleObject(handle, 3000)
            if result in (_winapi.WAIT_OBJECT_0, _winapi.WAIT_ABANDONED_0):
                self._handle = handle
                return None
            if result == _winapi.WAIT_TIMEOUT:
                return 'PyHSL is starting a run'
            return _LOCK_UNAVAILABLE
        except OSError:
            logger.exception('Cannot acquire VENUS start mutex')
            return _LOCK_UNAVAILABLE
        finally:
            if self._handle is None:
                _winapi.CloseHandle(handle)

    def release_after_launch(self, process):
        if self._handle is None:
            return
        deadline = time.monotonic() + VISIBILITY_TIMEOUT_SECONDS
        while process.poll() is None and not _hxrun_visible(process.pid):
            if time.monotonic() >= deadline:
                logger.warning('HxRun PID %s still not visible after %s seconds; releasing VENUS start lock',
                               process.pid, VISIBILITY_TIMEOUT_SECONDS)
                break
            time.sleep(0.05)
        self.close()

    def close(self):
        if self._handle is not None:
            try:
                _winapi.ReleaseMutex(self._handle)
            finally:
                _winapi.CloseHandle(self._handle)
                self._handle = None
