"""실제 claude 를 mod 와 함께 가상 콘솔에서 띄워 장면마다 칠한 상태를 paint.log 로 본다(모델 호출이 든다).

python tests/live_claude.py <결과 폴더>
"""
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import paint  # noqa: E402
from conpty import PseudoConsole  # noqa: E402

PAINTED = re.compile(r"pid=(\d+) \w+->(\w+) ok$")
ANSI = re.compile(r"\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[=>()][0-9A-Za-z]?")


class Live:
    def __init__(self, out_dir):
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix="pane-status-live-"))
        self.log_mark = paint.LOG_PATH.stat().st_size if paint.LOG_PATH.exists() else 0
        argv = [
            shutil.which("claude"), "--plugin-dir", str(ROOT), "--model", "haiku",
            "--permission-mode", "default", "--allowedTools", "Bash(sleep:*)",
        ]
        self.t0 = time.monotonic()
        self.pc = PseudoConsole(argv, cols=140, rows=45, cwd=str(self.work))
        self.results = []

    def now(self):
        return round(time.monotonic() - self.t0, 2)

    def text(self, start=0):
        return ANSI.sub("", self.pc.output()[start:]).replace("\r", "")

    def painted(self, start=0):
        """paint.log 의 start 번째 줄부터 이 claude 에 칠한 상태들(셸이 돌아 바뀐 것은 바뀐 뒤 이름)."""
        found = [PAINTED.search(ln) for ln in self.paint_log()[start:]]
        return [m.group(2) for m in found if m and int(m.group(1)) == self.pc.pid]

    def wait(self, predicate, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.2)
        return False

    def wait_text(self, needle, timeout, start=0):
        squash = needle.replace(" ", "")
        return self.wait(lambda: squash in self.text(start).replace(" ", ""), timeout)

    def type_line(self, line):
        self.pc.send(line)
        time.sleep(0.4)
        self.pc.send("\r")

    def step(self, name, expect_seq, line=None, after=None, timeout=90, settle=4):
        mark = len(self.paint_log())
        sent_at = self.now()
        if line is not None:
            self.type_line(line)
        if after:
            after()

        def has_seq():
            it = iter(self.painted(mark))
            return all(any(s == want for s in it) for want in expect_seq)

        ok = self.wait(has_seq, timeout)
        time.sleep(settle)
        seen = self.painted(mark)
        self.results.append({"name": name, "ok": ok, "expect": expect_seq, "seen": seen, "sent_at": sent_at, "done_at": self.now()})
        print(f"[{self.now():7.2f}] {name}: {'OK' if ok else 'FAIL'} expect={expect_seq} seen={seen}", flush=True)
        return ok

    def paint_log(self):
        if not paint.LOG_PATH.exists():
            return []
        data = paint.LOG_PATH.read_bytes()[self.log_mark :].decode("utf-8", errors="replace")
        return [ln for ln in data.splitlines() if ln.strip()]

    def finish(self):
        (self.out / "live_raw.txt").write_text(self.pc.output(), encoding="utf-8")
        (self.out / "live_screen.txt").write_text(self.text(), encoding="utf-8")
        report = {"claude_pid": self.pc.pid, "results": self.results, "paint_log": self.paint_log()}
        (self.out / "live_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        self.pc.close()
        return report


def open_session(lv):
    if lv.wait_text("I trust this folder", 40):
        time.sleep(1)
        lv.pc.send("\x1b[B")
        time.sleep(0.5)
        lv.pc.send("\r")
    mark = len(lv.pc.output())
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        screen = lv.text(mark).replace(" ", "")
        if "AllowexternalCLAUDE.mdfileimports?" in screen:
            time.sleep(1)
            lv.pc.send("\r")
            mark = len(lv.pc.output())
        elif "ClaudeCodev" in screen:
            time.sleep(3)
            return True
        time.sleep(0.2)
    print("프롬프트가 뜨지 않음", flush=True)
    return False


def main(out_dir):
    lv = Live(out_dir)
    try:
        open_session(lv)

        lv.step("④⑥ 일반 답", ["working", "done"], "Reply with exactly the single word: finished")
        lv.step("③ 질문으로 끝남", ["working", "question"], "Reply with exactly this sentence and nothing else: Shall I continue?")
        lv.step(
            "① 질문 창",
            ["working", "question"],
            "Do not answer in text. Your only action must be one AskUserQuestion tool call asking which color I prefer, with the two options Red and Blue.",
            settle=2,
        )
        lv.step("① 질문 창 취소", ["done"], after=lambda: lv.pc.send("\x1b"), timeout=60)
        lv.step("② 권한 요청", ["working", "question"], "Use the Bash tool to run exactly: mkdir perm_probe_dir", settle=2)
        lv.step("② 권한 요청 취소", ["done"], after=lambda: lv.pc.send("\x1b"), timeout=60)
        lv.step(
            "⑤ 백그라운드 셸",
            ["working", "working"],
            "Use the Bash tool with run_in_background set to true to run exactly: sleep 25 . Then reply with exactly the single word: started",
            timeout=90,
            settle=1,
        )
        lv.step("⑤ 셸 끝난 뒤 완료", ["done"], timeout=120, settle=3)
        lv.type_line("/exit")
        time.sleep(8)
        lv.results.append({"name": "⑦ 종료 뒤 복원", "ok": any("reset->reset ok" in ln for ln in lv.paint_log())})
    finally:
        report = lv.finish()
    print(json.dumps(report["paint_log"], ensure_ascii=False, indent=1))
    return 0 if all(r["ok"] for r in report["results"]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()))
