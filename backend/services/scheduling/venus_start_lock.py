"""Windows mutex shared with PyHSL across the VENUS check-to-launch interval."""
import logging
import os
import time

import psutil

if os.name == 'nt':
    import _winapi
    import ctypes
    from ctypes import wintypes

    _create_mutex = ctypes.WinDLL('kernel32', use_last_error=True).CreateMutexExW
    _create_mutex.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    _create_mutex.restype = wintypes.HANDLE

MUTEX_NAME = r'Global\PyHSL.VenusStart'
_SYNCHRONIZE = 0x00100000
_MUTEX_MODIFY_STATE = 0x0001
logger = logging.getLogger(__name__)


class VenusStartLock:
    """One worker-thread acquisition. close() is safe after early release."""
    def __init__(self):
        self._handle = None

    def acquire(self):
        if os.name != 'nt':
            return True
        handle = _create_mutex(None, MUTEX_NAME, 0, _SYNCHRONIZE | _MUTEX_MODIFY_STATE)
        if not handle:
            logger.warning('Cannot open VENUS start mutex: %s', ctypes.WinError(ctypes.get_last_error()))
            return False
        try:
            result = _winapi.WaitForSingleObject(handle, 3000)
            if result in (_winapi.WAIT_OBJECT_0, _winapi.WAIT_ABANDONED_0):
                self._handle = handle
                return True
            return False
        except OSError:
            logger.exception('Cannot acquire VENUS start mutex')
            return False
        finally:
            if self._handle is None:
                _winapi.CloseHandle(handle)

    def release_after_launch(self, process):
        if self._handle is None:
            return
        while process.poll() is None:
            try:
                if process.pid in psutil.pids() and psutil.Process(process.pid).name().lower() == 'hxrun.exe':
                    break
            except (OSError, psutil.Error):
                # Only the Popen handle can confirm exit while the PID is unseen.
                pass
            time.sleep(0.05)
        self.close()

    def close(self):
        if self._handle is not None:
            try:
                _winapi.ReleaseMutex(self._handle)
            finally:
                _winapi.CloseHandle(self._handle)
                self._handle = None
