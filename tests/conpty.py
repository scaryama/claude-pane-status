import ctypes
import subprocess
import sys
import threading
import time
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

EXTENDED_STARTUPINFO_PRESENT = 0x00080000
STARTF_USESTDHANDLES = 0x00000100
PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016


class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


kernel32.CreatePseudoConsole.argtypes = [COORD, wintypes.HANDLE, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
kernel32.CreatePseudoConsole.restype = ctypes.c_long
kernel32.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
kernel32.CreateProcessW.argtypes = [
    wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
    wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(PROCESS_INFORMATION),
]
kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]


class PseudoConsole:
    """가상 콘솔 하나를 만들고 그 안에서 명령을 돌린다. 콘솔이 바깥으로 내보내는 VT 출력을 모은다."""

    def __init__(self, cmdline, cols=100, rows=30, cwd=None):
        in_read, in_write = wintypes.HANDLE(), wintypes.HANDLE()
        out_read, out_write = wintypes.HANDLE(), wintypes.HANDLE()
        if not kernel32.CreatePipe(ctypes.byref(in_read), ctypes.byref(in_write), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel32.CreatePipe(ctypes.byref(out_read), ctypes.byref(out_write), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        self._hpc = ctypes.c_void_p()
        hr = kernel32.CreatePseudoConsole(COORD(cols, rows), in_read, out_write, 0, ctypes.byref(self._hpc))
        if hr != 0:
            raise OSError(f"CreatePseudoConsole hr={hr:#x}")
        kernel32.CloseHandle(in_read)
        kernel32.CloseHandle(out_write)
        self._in_write = in_write
        self._out_read = out_read

        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        self._attr = ctypes.create_string_buffer(size.value)
        if not kernel32.InitializeProcThreadAttributeList(self._attr, 1, 0, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel32.UpdateProcThreadAttribute(
            self._attr, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE, self._hpc, ctypes.sizeof(ctypes.c_void_p), None, None
        ):
            raise ctypes.WinError(ctypes.get_last_error())

        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        si.lpAttributeList = ctypes.cast(self._attr, ctypes.c_void_p)
        pi = PROCESS_INFORMATION()
        buf = ctypes.create_unicode_buffer(subprocess.list2cmdline(cmdline))
        if not kernel32.CreateProcessW(
            None, buf, None, None, False, EXTENDED_STARTUPINFO_PRESENT, None, cwd, ctypes.byref(si), ctypes.byref(pi),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        kernel32.CloseHandle(pi.hThread)
        self._hproc = pi.hProcess
        self.pid = pi.dwProcessId

        self._lock = threading.Lock()
        self._data = b""
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self):
        buf = ctypes.create_string_buffer(65536)
        n = wintypes.DWORD()
        while True:
            ok = kernel32.ReadFile(self._out_read, buf, len(buf), ctypes.byref(n), None)
            if not ok or n.value == 0:
                return
            with self._lock:
                self._data += buf.raw[: n.value]

    def send(self, text):
        data = text.encode("utf-8")
        n = wintypes.DWORD()
        if not kernel32.WriteFile(self._in_write, data, len(data), ctypes.byref(n), None):
            raise ctypes.WinError(ctypes.get_last_error())

    def output(self):
        with self._lock:
            return self._data.decode("utf-8", errors="replace")

    def wait_for(self, needle, timeout, start=0):
        """start 위치 뒤에 needle 이 나타나면 그 끝 위치를, 시간 안에 없으면 -1 을 돌려준다."""
        deadline = time.monotonic() + timeout
        while True:
            text = self.output()
            idx = text.find(needle, start)
            if idx >= 0:
                return idx + len(needle)
            if time.monotonic() >= deadline:
                return -1
            time.sleep(0.05)

    def close(self):
        kernel32.TerminateProcess(self._hproc, 0)
        kernel32.CloseHandle(self._hproc)
        kernel32.ClosePseudoConsole(self._hpc)
        kernel32.CloseHandle(self._in_write)


def fake_shell_cmdline(pid_file):
    """'셸' 역할 파이썬이 '가짜 claude' 손자 프로세스를 같은 콘솔에 띄우고 그 pid 를 파일에 적는다."""
    code = (
        "import subprocess,sys,time;"
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(600)']);"
        f"open(r'{pid_file}','w').write(str(p.pid));"
        "time.sleep(600)"
    )
    return [sys.executable, "-c", code]
