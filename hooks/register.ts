import type { EngineInterface, Register, Timer } from 'claude-code'

type Paint = 'question' | 'working' | 'done' | 'reset'
type Status = 'busy' | 'waiting' | 'idle'

const SETTLE_MS = 150
const SHELL_RECHECK_MS = 5000
const TRAILING_MARKUP = /[\s*_`]+$/

const pane = {
  status: 'idle' as Status,
  lastReply: undefined as boolean | undefined,
  requested: undefined as Paint | undefined,
  shellRunning: false,
  inflight: undefined as Promise<void> | undefined,
  settle: undefined as Timer | undefined,
  recheck: undefined as Timer | undefined,
}

export function isQuestion(text: string) {
  return /[?？]$/.test(text.replace(TRAILING_MARKUP, ''))
}

function wanted(): Paint | undefined {
  if (pane.status === 'waiting') return 'question'
  if (pane.status === 'busy') return 'working'
  if (pane.lastReply === undefined) {
    return pane.requested === undefined || pane.requested === 'reset' ? undefined : 'reset'
  }
  return pane.lastReply ? 'question' : 'done'
}

async function paint($: EngineInterface, state: Paint) {
  let ran
  try {
    ran = await $.process.run(['python', `${$.plugin.root}/paint.py`, state], { timeoutMs: 10000 })
  } catch (err) {
    $.ui.log(`pane-status: ${state} 칠하기 실패: ${err}`)
    return false
  }
  if (ran.exitCode !== 0) {
    $.ui.log(`pane-status: ${state} 칠하기 실패: ${ran.stderr.trim() || ran.exitCode}`)
    return false
  }
  pane.requested = state
  pane.shellRunning = state === 'done' && ran.stdout.trim() === 'working'
  return true
}

async function repaint($: EngineInterface, recheckShell: boolean) {
  for (let i = 0; i < 4; i++) {
    const want = wanted()
    if (want === undefined) break
    const again = recheckShell && i === 0 && want === 'done' && pane.shellRunning
    if (want === pane.requested && !again) break
    if (!(await paint($, want))) break
  }
  pane.recheck?.cancel()
  pane.recheck = pane.shellRunning ? $.clock.after(SHELL_RECHECK_MS, () => void sync($, true)) : undefined
}

function sync($: EngineInterface, recheckShell = false) {
  pane.inflight ??= repaint($, recheckShell).finally(() => {
    pane.inflight = undefined
  })
  return pane.inflight
}

function kick($: EngineInterface) {
  pane.settle?.cancel()
  pane.settle = $.clock.after(SETTLE_MS, () => void sync($))
}

export const register: Register = on => {
  pane.status = 'idle'
  pane.lastReply = undefined
  pane.requested = undefined
  pane.shellRunning = false
  pane.inflight = undefined

  on('session.state', ($, e, next) => {
    pane.status = e.status
    kick($)
    return next(e)
  })

  on('turn.complete', ($, e, next) => {
    if (e.agentId === undefined) {
      pane.lastReply = e.reason === 'answer' && isQuestion(e.answer)
      kick($)
    }
    return next(e)
  })

  on('session.end', async ($, e, next) => {
    pane.settle?.cancel()
    pane.recheck?.cancel()
    pane.status = 'idle'
    pane.lastReply = undefined
    await pane.inflight
    if (pane.requested !== undefined && pane.requested !== 'reset') {
      pane.requested = 'reset'
      await paint($, 'reset')
    }
    return next(e)
  })
}
