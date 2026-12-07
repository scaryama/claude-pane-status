import type { On } from 'claude-code'
import { describe, expect, mock, test } from 'claude-code/testing'
import { isQuestion } from '../hooks/register'

type Painter = { asked: string[]; shellOnce: boolean }

function painter(on: On, shellOnce = false): Painter {
  const p: Painter = { asked: [], shellOnce }
  on('session.state', (_, e) => ({ status: e.status }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('session.end', (_, e) => ({ sessionId: e.sessionId }))
  on('process.run', (_, e) => {
    const state = e.argv[e.argv.length - 1] ?? ''
    p.asked.push(state)
    const shown = state === 'done' && p.shellOnce ? ((p.shellOnce = false), 'working') : state
    return {
      value: { exitCode: 0, stdout: `${shown}\n`, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
    }
  })
  return p
}

function turnEnd(answer: string, reason: 'answer' | 'aborted' = 'answer') {
  return { answer, reason, durationMs: 10, isAborted: reason === 'aborted', turnId: 't1' } as const
}

describe('isQuestion', () => {
  test('끝의 물음표만 질문으로 본다', async () => {
    expect(isQuestion('push 할까요?')).toBe(true)
    expect(isQuestion('**push 할까요?**  \n')).toBe(true)
    expect(isQuestion('어느 쪽이 좋습니까？')).toBe(true)
    expect(isQuestion('왜? 이렇게 고쳤습니다.')).toBe(false)
    expect(isQuestion('')).toBe(false)
  })
})

describe('상태별 색', () => {
  test('① 질문 창·② 권한 요청이 뜨면 질문 대기', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'waiting', waitingFor: 'input needed' })
    await clock.advance(200)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.session.state({ status: 'waiting', waitingFor: 'permission prompt' })
    await clock.advance(200)
    expect(p.asked).toEqual(['question', 'working', 'question'])
  })

  test('③ 답이 ? 로 끝나면 질문 대기, ⑥ 아니면 완료', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.turn.complete(turnEnd('이대로 push 할까요?'))
    await $.session.state({ status: 'idle' })
    await clock.advance(200)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.turn.complete(turnEnd('끝났습니다.'))
    await $.session.state({ status: 'idle' })
    await clock.advance(200)
    expect(p.asked).toEqual(['working', 'question', 'working', 'done'])
  })

  test('⑥ Esc 로 중단해도 완료', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.turn.complete(turnEnd('어떻게 할까요?', 'aborted'))
    await $.session.state({ status: 'idle' })
    await clock.advance(200)
    expect(p.asked).toEqual(['working', 'done'])
  })

  test('턴 끝과 idle 이 거의 같이 와도 한 번만 칠한다', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.session.state({ status: 'idle' })
    await clock.advance(50)
    await $.turn.complete(turnEnd('확인해 주시겠습니까?'))
    await clock.advance(200)
    expect(p.asked).toEqual(['working', 'question'])
  })

  test('⑤ 백그라운드 셸이 돌면 다시 확인해 완료로 바꾼다', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on, true)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.turn.complete(turnEnd('빌드를 백그라운드로 돌렸습니다.'))
    await $.session.state({ status: 'idle' })
    await clock.advance(200)
    expect(p.asked).toEqual(['working', 'done'])
    await clock.advance(5000)
    expect(p.asked).toEqual(['working', 'done', 'done'])
    await clock.advance(10000)
    expect(p.asked).toEqual(['working', 'done', 'done'])
  })

  test('새 세션은 아무것도 칠하지 않는다', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'idle' })
    await clock.advance(200)
    expect(p.asked).toEqual([])
  })
})

describe('⑦ 세션 종료', () => {
  const end = { reason: 'prompt_input_exit', sessionId: 's1', resume: { id: 's1' } } as const

  test('칠한 창은 원래 색으로 되돌린다', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.session.end(end)
    expect(p.asked).toEqual(['working', 'reset'])
  })

  test('종료 뒤에 오는 상태 변화는 칠하지 않는다', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.session.end(end)
    await $.session.state({ status: 'idle' })
    await clock.advance(200)
    expect(p.asked).toEqual(['working', 'reset'])
  })

  test('/clear 뒤 새 대화도 다시 칠한다', async ($, on) => {
    const clock = mock.clock(on)
    const p = painter(on)
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.session.end({ ...end, reason: 'clear' })
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    expect(p.asked).toEqual(['working', 'reset', 'working'])
  })

  test('칠하는 중에 끝나면 그 칠하기가 끝난 뒤 한 번만 되돌린다', async ($, on) => {
    const clock = mock.clock(on)
    const finished: string[] = []
    let release = () => {}
    const gate = new Promise<void>(resolve => (release = resolve))
    on('session.state', (_, e) => ({ status: e.status }))
    on('turn.complete', (_, e) => ({ text: e.answer }))
    on('session.end', (_, e) => ({ sessionId: e.sessionId }))
    on('process.run', async (_, e) => {
      const state = e.argv[e.argv.length - 1] ?? ''
      if (state === 'done') await gate
      finished.push(state)
      return {
        value: { exitCode: 0, stdout: `${state}
`, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
      }
    })
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.turn.complete(turnEnd('끝났습니다.'))
    await $.session.state({ status: 'idle' })
    await clock.advance(200)
    const ending = $.session.end(end)
    release()
    await ending
    expect(finished).toEqual(['working', 'done', 'reset'])
  })

  test('python 을 못 띄워도 다음 상태는 계속 칠하려 한다', async ($, on) => {
    const clock = mock.clock(on)
    const tried: string[] = []
    on('session.state', (_, e) => ({ status: e.status }))
    on('session.end', (_, e) => ({ sessionId: e.sessionId }))
    on('process.run', (_, e) => {
      tried.push(e.argv[e.argv.length - 1] ?? '')
      throw new Error('spawn python ENOENT')
    })
    await $.session.state({ status: 'busy' })
    await clock.advance(200)
    await $.session.state({ status: 'waiting', waitingFor: 'permission prompt' })
    await clock.advance(200)
    await $.session.end(end)
    expect(tried).toEqual(['working', 'question'])
  })

  test('칠한 적 없으면 아무것도 안 한다', async ($, on) => {
    mock.clock(on)
    const p = painter(on)
    await $.session.end(end)
    expect(p.asked).toEqual([])
  })
})
