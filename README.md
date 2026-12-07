# claude-pane-status

Windows Terminal 분할 창마다 그 창의 Claude Code 세션 상태를 배경색으로 칠하는 mod.

| 상태 | 언제 | 기본 색 |
|---|---|---|
| 질문 대기 | 질문 창·권한 요청이 떠 있음, 또는 답이 `?` 로 끝남 | `#2f1820` 옅은 빨강 |
| 작업 중 | Claude 가 일하는 중, 또는 턴은 끝났지만 백그라운드 셸이 도는 중 | `#161c2e` 옅은 파랑 |
| 완료 | 턴이 끝남(Esc 중단 포함) | `#15241b` 옅은 초록 |
| - | 세션 종료·/clear | 원래 색 |

## 구성

- `hooks/register.ts`: mod. `session.state`(busy·waiting·idle)와 `turn.complete`(마지막 답)를 듣고 상태가 바뀌면 `paint.py` 를 부른다.
- `paint.py`: 자기를 띄운 `claude.exe` 를 조상에서 찾아 그 콘솔에 붙고(`AttachConsole`) 배경색 제어 문자(OSC 11, 복원은 OSC 111)를 쓴다. `done` 인데 레지스트리(`~/.claude/sessions/<pid>.json`)가 `shell` 이면 작업 중으로 칠한다. 결과는 `state/paint.log` 에 남는다.
- 표준 라이브러리만 쓰는 Python 3.10 이상이 `python` 으로 PATH 에 있어야 한다.

## 설치

```
claude plugin marketplace add D:\shm\python\claude-pane-status
claude plugin install pane-status@claude-pane-status
```

새로 여는 세션부터 적용된다. 이미 켜 둔 세션은 `/reload-plugins` 를 한 번 입력한다. 폴더를 고친 뒤에도 `/reload-plugins` 로 다시 읽는다.

지우기: `claude plugin uninstall pane-status@claude-pane-status`

## 색 바꾸기

`config.example.json` 을 `config.json` 으로 복사해 `#rrggbb` 로 고친다. 다음 칠하기부터 바로 쓰인다.

## 시험

```
claude plugin test .
python -m unittest discover -s tests
python tests/live_claude.py <결과 폴더>
```

`live_claude.py` 는 실제 claude 를 이 mod 와 함께 숨은 가상 콘솔에서 띄워 haiku 로 짧은 턴 몇 번을 돌린다(모델 호출 비용이 든다).
