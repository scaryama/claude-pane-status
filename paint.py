"""claude-pane-status mod 가 부르는 칠하기 스크립트. 자기를 띄운 claude 의 콘솔에 배경색을 쓴다.

python paint.py <question|working|done|reset> [--pid N]
성공하면 실제로 칠한 상태 이름을 출력한다(done 인데 백그라운드 셸이 돌면 working).
"""
import argparse
import ctypes
import json
import os
import re
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
LOG_PATH = ROOT / "state" / "paint.log"
LOG_LIMIT = 256 * 1024
SESSIONS_DIR = Path.home() / ".claude" / "sessions"
DEFAULT_COLORS = {"question": "#2f1820", "working": "#161c2e", "done": "#15241b"}
STATES = ("question", "working", "done", "reset")
CLAUDE_EXES = ("claude.exe", "node.exe")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel32.AttachConsole.argtypes = [wintypes.DWORD]
kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.WriteConsoleW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
HANDLER_ROUTINE = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
kernel32.SetConsoleCtrlHandler.argtypes = [HANDLER_ROUTINE, wintypes.BOOL]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]


def load_colors(path=CONFIG_PATH):
    colors = dict(DEFAULT_COLORS)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return colors
    given = data.get("colors") if isinstance(data, dict) else None
    if isinstance(given, dict):
        for key, value in given.items():
            if key in colors and isinstance(value, str) and COLOR_RE.match(value):
                colors[key] = value
    return colors


def background_sequence(color):
    if color is None:
        return "\x1b]111\x1b\\"
    return f"\x1b]11;{color}\x1b\\"


def process_table():
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return {}
    table = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            table[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile.lower())
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return table


def find_claude_pid(start_pid=None, table=None):
    """조상 프로세스를 거슬러 올라가 처음 만나는 claude.exe(없으면 node.exe)의 pid."""
    table = process_table() if table is None else table
    pid = os.getpid() if start_pid is None else start_pid
    found = {}
    for _ in range(16):
        info = table.get(pid)
        if info is None:
            break
        parent = info[0]
        parent_info = table.get(parent)
        if parent_info is None or parent == pid:
            break
        exe = parent_info[1]
        if exe in CLAUDE_EXES and exe not in found:
            found[exe] = parent
        pid = parent
    for exe in CLAUDE_EXES:
        if exe in found:
            return found[exe]
    return None


def registry_status(pid, sessions_dir=SESSIONS_DIR):
    try:
        data = json.loads((Path(sessions_dir) / f"{pid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data.get("status") if isinstance(data, dict) else None


def resolve(state, pid, sessions_dir=SESSIONS_DIR):
    """mod 가 원한 상태를 실제로 칠할 상태로 바꾼다. 턴이 끝났어도 백그라운드 셸이 돌면 작업 중."""
    if state == "done" and registry_status(pid, sessions_dir) == "shell":
        return "working"
    return state


def write_console(pid, seq):
    """pid 의 콘솔에 붙어 seq 를 쓴다. 성공하면 None, 실패하면 이유."""
    handler = HANDLER_ROUTINE(lambda event: True)
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(pid):
        return f"AttachConsole({pid}) 실패 {ctypes.get_last_error()}"
    kernel32.SetConsoleCtrlHandler(handler, True)
    try:
        h = kernel32.CreateFileW(
            "CONOUT$", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None
        )
        if not h or h == INVALID_HANDLE_VALUE:
            return f"CONOUT$ 열기 실패 {ctypes.get_last_error()}"
        try:
            mode = wintypes.DWORD()
            if not kernel32.GetConsoleMode(h, ctypes.byref(mode)):
                return f"GetConsoleMode 실패 {ctypes.get_last_error()}"
            if not mode.value & ENABLE_VIRTUAL_TERMINAL_PROCESSING:
                return "VT 처리가 꺼진 콘솔"
            written = wintypes.DWORD()
            if not kernel32.WriteConsoleW(h, seq, len(seq), ctypes.byref(written), None):
                return f"WriteConsoleW 실패 {ctypes.get_last_error()}"
            return None
        finally:
            kernel32.CloseHandle(h)
    finally:
        kernel32.FreeConsole()


def append_log(path, line):
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_LIMIT:
            keep = path.read_bytes()[-LOG_LIMIT // 2 :]
            path.write_bytes(keep[keep.find(b"\n") + 1 :])
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except OSError:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="claude 콘솔 배경색 칠하기")
    parser.add_argument("state", choices=STATES)
    parser.add_argument("--pid", type=int, help="칠할 claude 의 pid (생략하면 조상에서 찾음)")
    parser.add_argument("--config", default=str(CONFIG_PATH))
    parser.add_argument("--sessions-dir", default=str(SESSIONS_DIR))
    parser.add_argument("--log", default=str(LOG_PATH))
    args = parser.parse_args(argv)

    pid = args.pid or find_claude_pid()
    if pid is None:
        error = "claude 프로세스를 조상에서 찾지 못함"
        append_log(args.log, f"pid=? {args.state} 실패: {error}")
        print(error, file=sys.stderr)
        return 1
    state = resolve(args.state, pid, args.sessions_dir)
    color = None if state == "reset" else load_colors(args.config)[state]
    error = write_console(pid, background_sequence(color))
    if error:
        append_log(args.log, f"pid={pid} {args.state}->{state} 실패: {error}")
        print(error, file=sys.stderr)
        return 1
    append_log(args.log, f"pid={pid} {args.state}->{state} ok")
    print(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
