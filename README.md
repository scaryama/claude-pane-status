# claude-pane-status

A Claude Code plugin that colors each Windows Terminal pane's background by the state of the Claude Code session running in it.

| State | When | Default color |
|---|---|---|
| Question pending | A question or permission dialog is open, or the last reply ends with `?` | `#2f1820` light red |
| Working | Claude is working, or the turn has ended but a background shell is still running | `#161c2e` light blue |
| Done | The turn has ended (including Esc) | `#15241b` light green |
| - | The session ends or `/clear` | Original color |

## Requirements

- Windows Terminal on Windows
- Python 3.10 or later on PATH as `python` (standard library only)
- A Claude Code version that supports plugin modules (tested on 2.1.337)

## How it works

- `hooks/register.ts`: the plugin module. It listens to `session.state` (busy, waiting, idle) and `turn.complete` (the last reply), and calls `paint.py` when the state changes.
- `paint.py`: finds the `claude.exe` that launched it among its ancestors, attaches to that console (`AttachConsole`), and writes the background color sequence (OSC 11, or OSC 111 to restore). If the state is `done` but the session registry (`~/.claude/sessions/<pid>.json`) says `shell`, it paints working instead. Results are logged to `state/paint.log`.

## Install

```
claude plugin install pane-status --marketplace scaryama/claude-pane-status
```

It applies to sessions started afterwards. In a session that is already open, run `/reload-plugins` once.

- Update: `claude plugin update pane-status@claude-pane-status`
- Uninstall: `claude plugin uninstall pane-status@claude-pane-status`

To change the colors or modify the code, install from a clone instead. Claude Code then reads that folder directly, so after an edit you only need `/reload-plugins`.

```
git clone https://github.com/scaryama/claude-pane-status
claude plugin marketplace add <path to the clone>
claude plugin install pane-status@claude-pane-status
```

## Colors

In a clone install, copy `config.example.json` to `config.json` and edit the `#rrggbb` values. They take effect from the next paint.

## Tests

```
claude plugin test .
python -m unittest discover -s tests
python tests/live_claude.py <output folder>
```

`live_claude.py` starts a real claude with this plugin in a hidden pseudo console and runs a few short turns on haiku (this costs model calls).
