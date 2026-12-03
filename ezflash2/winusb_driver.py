"""The writer's WinUSB driver on Windows, through the script the installer puts next to the app
(driver/ezdriver.ps1, with libwdi's wdi-simple.exe): see packaging/driver/ezdriver.ps1."""
import ctypes
import os
import pathlib
import sys

ERROR_CANCELLED = 1223          # the user said No to the UAC prompt


def script():
    """driver/ezdriver.ps1 of the installed app, or None (another system, or running from source)."""
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return None
    folder = pathlib.Path(sys.executable).resolve().parent / 'driver'
    p = folder / 'ezdriver.ps1'
    return p if p.is_file() and (folder / 'wdi-simple.exe').is_file() else None


def log_path():
    p = script()
    return p.with_name('ezdriver.log') if p else None


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_ulong), ('fMask', ctypes.c_ulong), ('hwnd', ctypes.c_void_p),
                ('lpVerb', ctypes.c_wchar_p), ('lpFile', ctypes.c_wchar_p), ('lpParameters', ctypes.c_wchar_p),
                ('lpDirectory', ctypes.c_wchar_p), ('nShow', ctypes.c_int), ('hInstApp', ctypes.c_void_p),
                ('lpIDList', ctypes.c_void_p), ('lpClass', ctypes.c_wchar_p), ('hkeyClass', ctypes.c_void_p),
                ('dwHotKey', ctypes.c_ulong), ('hIconOrMonitor', ctypes.c_void_p), ('hProcess', ctypes.c_void_p)]


class Elevated:
    """ezdriver.ps1 -Install (or another action) started with administrator rights: the UAC prompt shows
    while start() runs; then poll() until it gives the exit code (0 = done)."""

    def __init__(self, action='-Install'):
        self.action = action
        self.handle = None

    def start(self, hwnd=None):
        """True when it started; False when the user cancelled; raises OSError on other failures."""
        s = script()
        log = log_path()
        try:
            log.unlink()
        except OSError:
            pass
        powershell = (pathlib.Path(os.environ.get('SystemRoot', r'C:\Windows'))
                      / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe')
        info = _ShellExecuteInfo()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = 0x00000040 | 0x00000400       # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
        info.hwnd = hwnd
        info.lpVerb = 'runas'
        info.lpFile = str(powershell)
        info.lpParameters = (f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{s}" {self.action} '
                             f'-Log "{log}"')
        info.nShow = 0                              # SW_HIDE
        shell32 = ctypes.WinDLL('shell32', use_last_error=True)
        if not shell32.ShellExecuteExW(ctypes.byref(info)):
            err = ctypes.get_last_error()
            if err == ERROR_CANCELLED:
                return False
            raise ctypes.WinError(err)
        self.handle = info.hProcess
        return True

    def poll(self):
        """None while it runs, then its exit code."""
        k32 = ctypes.windll.kernel32
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        if self.handle is None or k32.WaitForSingleObject(self.handle, 0) != 0:   # WAIT_OBJECT_0
            return None
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(self.handle, ctypes.byref(code))
        k32.CloseHandle(self.handle)
        self.handle = None
        return code.value
