import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import paint  # noqa: E402
from conpty import PseudoConsole, fake_shell_cmdline  # noqa: E402


class ColorsTest(unittest.TestCase):
    def write(self, data):
        d = tempfile.mkdtemp()
        p = Path(d) / "config.json"
        p.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")
        return p

    def test_defaults_without_file(self):
        self.assertEqual(paint.load_colors(Path(tempfile.mkdtemp()) / "none.json"), paint.DEFAULT_COLORS)

    def test_override_and_ignore_bad_values(self):
        p = self.write({"colors": {"question": "#112233", "working": "blue", "unknown": "#000000"}})
        colors = paint.load_colors(p)
        self.assertEqual(colors["question"], "#112233")
        self.assertEqual(colors["working"], paint.DEFAULT_COLORS["working"])
        self.assertNotIn("unknown", colors)

    def test_broken_json_falls_back(self):
        self.assertEqual(paint.load_colors(self.write("{not json")), paint.DEFAULT_COLORS)

    def test_sequences(self):
        self.assertEqual(paint.background_sequence("#2f1820"), "\x1b]11;#2f1820\x1b\\")
        self.assertEqual(paint.background_sequence(None), "\x1b]111\x1b\\")

    def test_done_restores_original_color_by_default(self):
        colors = paint.load_colors(Path(tempfile.mkdtemp()) / "none.json")
        self.assertEqual(paint.background_sequence(colors["done"]), "\x1b]111\x1b\\")


class FindClaudeTest(unittest.TestCase):
    def test_nearest_claude_ancestor(self):
        table = {
            10: (20, "python.exe"),
            20: (30, "bash.exe"),
            30: (40, "claude.exe"),
            40: (50, "powershell.exe"),
            50: (1, "windowsterminal.exe"),
        }
        self.assertEqual(paint.find_claude_pid(10, table), 30)

    def test_claude_exe_wins_over_node(self):
        table = {10: (20, "python.exe"), 20: (30, "node.exe"), 30: (40, "claude.exe"), 40: (1, "pwsh.exe")}
        self.assertEqual(paint.find_claude_pid(10, table), 30)

    def test_node_when_no_claude_exe(self):
        table = {10: (20, "python.exe"), 20: (30, "node.exe"), 30: (1, "pwsh.exe")}
        self.assertEqual(paint.find_claude_pid(10, table), 20)

    def test_none_when_absent_or_cycle(self):
        self.assertIsNone(paint.find_claude_pid(10, {10: (20, "python.exe"), 20: (10, "cmd.exe")}))
        self.assertIsNone(paint.find_claude_pid(10, {}))


class ResolveTest(unittest.TestCase):
    def registry(self, pid, status):
        d = tempfile.mkdtemp()
        (Path(d) / f"{pid}.json").write_text(json.dumps({"pid": pid, "status": status}), encoding="utf-8")
        return d

    def test_done_with_background_shell_is_working(self):
        self.assertEqual(paint.resolve("done", 7, self.registry(7, "shell")), "working")

    def test_done_stays_done_when_idle_or_missing(self):
        self.assertEqual(paint.resolve("done", 7, self.registry(7, "idle")), "done")
        self.assertEqual(paint.resolve("done", 7, tempfile.mkdtemp()), "done")

    def test_other_states_untouched(self):
        d = self.registry(7, "shell")
        for state in ("question", "working", "reset"):
            self.assertEqual(paint.resolve(state, 7, d), state)


def start_console():
    pid_file = Path(tempfile.mkdtemp()) / "pid.txt"
    pc = PseudoConsole(fake_shell_cmdline(pid_file))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if pid_file.exists() and pid_file.read_text().strip():
            break
        time.sleep(0.05)
    claude_pid = int(pid_file.read_text())
    time.sleep(0.3)
    return pc, claude_pid


def run_paint(*args, sessions_dir=None, config=None, log=None):
    cmd = [sys.executable, str(ROOT / "paint.py"), *args]
    cmd += ["--sessions-dir", sessions_dir or tempfile.mkdtemp()]
    cmd += ["--config", config or str(Path(tempfile.mkdtemp()) / "none.json")]
    cmd += ["--log", log or str(Path(tempfile.mkdtemp()) / "paint.log")]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=20)


class LogTest(unittest.TestCase):
    def test_dead_pid_fails_and_is_logged(self):
        log = Path(tempfile.mkdtemp()) / "state" / "paint.log"
        ran = run_paint("done", "--pid", "999999", log=str(log))
        self.assertEqual(ran.returncode, 1)
        self.assertIn("AttachConsole", ran.stderr)
        self.assertIn("pid=999999 done->done 실패: AttachConsole", log.read_text(encoding="utf-8"))

    def test_log_is_trimmed(self):
        log = Path(tempfile.mkdtemp()) / "paint.log"
        log.write_text(("y" * 99 + "\n") * (paint.LOG_LIMIT // 100 + 10), encoding="utf-8")
        paint.append_log(log, "last")
        self.assertLess(log.stat().st_size, paint.LOG_LIMIT)
        self.assertTrue(log.read_text(encoding="utf-8").rstrip().endswith("last"))


class ConsoleTest(unittest.TestCase):
    """가상 콘솔 두 개를 띄워, 칠한 콘솔에만 배경색 제어 문자가 나가는지 본다."""

    @classmethod
    def setUpClass(cls):
        cls.a, cls.a_pid = start_console()
        cls.b, cls.b_pid = start_console()

    @classmethod
    def tearDownClass(cls):
        cls.a.close()
        cls.b.close()

    def test_each_state_reaches_only_its_console(self):
        for state in ("question", "working"):
            with self.subTest(state=state):
                a_mark, b_mark = len(self.a.output()), len(self.b.output())
                ran = run_paint(state, "--pid", str(self.a_pid))
                self.assertEqual(ran.returncode, 0, ran.stderr)
                self.assertEqual(ran.stdout.strip(), state)
                seq = f"\x1b]11;{paint.DEFAULT_COLORS[state]}"
                self.assertGreaterEqual(self.a.wait_for(seq, 3, a_mark), 0, repr(self.a.output()[a_mark:]))
                time.sleep(0.3)
                self.assertNotIn("]11;", self.b.output()[b_mark:])

    def test_background_shell_paints_working(self):
        d = tempfile.mkdtemp()
        (Path(d) / f"{self.b_pid}.json").write_text(json.dumps({"status": "shell"}), encoding="utf-8")
        mark = len(self.b.output())
        ran = run_paint("done", "--pid", str(self.b_pid), sessions_dir=d)
        self.assertEqual(ran.stdout.strip(), "working")
        self.assertGreaterEqual(self.b.wait_for(f"\x1b]11;{paint.DEFAULT_COLORS['working']}", 3, mark), 0)

    def test_config_colors_are_used(self):
        cfg = Path(tempfile.mkdtemp()) / "config.json"
        cfg.write_text(json.dumps({"colors": {"done": "#010203"}}), encoding="utf-8")
        mark = len(self.a.output())
        ran = run_paint("done", "--pid", str(self.a_pid), config=str(cfg))
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertGreaterEqual(self.a.wait_for("\x1b]11;#010203", 3, mark), 0)

    def test_reset_and_done_write_to_console(self):
        for state in ("reset", "done"):
            with self.subTest(state=state):
                ran = run_paint(state, "--pid", str(self.a_pid))
                self.assertEqual(ran.returncode, 0, ran.stderr)
                self.assertEqual(ran.stdout.strip(), state)


if __name__ == "__main__":
    unittest.main()
