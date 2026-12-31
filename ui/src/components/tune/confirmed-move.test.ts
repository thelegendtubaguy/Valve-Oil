// A tool's command after its confirm reads the printer as it is when the operator confirms, not when the dialog opened.
import { afterEach, expect, it, vi } from 'vitest'
import { answering, stubPage } from '../../state/test-page'

async function load() {
  stubPage(answering(new Error('offline')))
  const { printer } = await import('../../state/printer')
  const { confirmedMove } = await import('./common')
  const set = (print: string, homed: string, klippy = 'ready') =>
    printer.set((s) => ({ ...s, conn: 'open', klippy, status: { print_stats: { state: print }, idle_timeout: { state: 'Idle' }, toolhead: { homed_axes: homed } } }) as typeof s)
  /** What's sent for `command` when the printer goes from `before` to `after` while the confirm is open. */
  const sent = (command: string, before: Parameters<typeof set>, after: Parameters<typeof set>, ok = true, home = true) => {
    set(...before)
    let answer!: (ok: boolean) => void
    const script = confirmedMove(new Promise<boolean>((resolve) => (answer = resolve)), command, home)
    set(...after)
    answer(ok)
    return script
  }
  return sent
}

afterEach(() => vi.unstubAllGlobals())

it('sends nothing when a print starts while the confirm is open', async () => {
  const sent = await load()
  expect(await sent('VO_PHASE_CORRECTION_CALIBRATE', ['standby', ''], ['printing', 'xyz'])).toBeNull()
})

it('sends nothing when a paused print or a lost Klipper is there when the operator confirms', async () => {
  const sent = await load()
  expect(await sent('AXES_SHAPER_CALIBRATION', ['standby', ''], ['paused', 'xyz'])).toBeNull()
  expect(await sent('AXES_SHAPER_CALIBRATION', ['standby', ''], ['standby', '', 'shutdown'])).toBeNull()
})

it('homes first only when the printer is unhomed as the operator confirms', async () => {
  const sent = await load()
  expect(await sent('VO_PHASE_CORRECTION_VERIFY', ['standby', 'xyz'], ['standby', ''])).toBe('G28\nVO_PHASE_CORRECTION_VERIFY')
  expect(await sent('VO_PHASE_CORRECTION_VERIFY', ['standby', ''], ['standby', 'xyz'])).toBe('VO_PHASE_CORRECTION_VERIFY')
})

it('sends nothing when the operator cancels', async () => {
  const sent = await load()
  expect(await sent('VO_PHASE_CORRECTION_VERIFY', ['standby', 'xyz'], ['standby', 'xyz'], false)).toBeNull()
})

it('leaves homing to a command that homes what it needs itself', async () => {
  const sent = await load()
  expect(await sent('VO_PRESSURE_CURVE_CALIBRATE TEMP=220', ['standby', ''], ['standby', ''], true, false)).toBe('VO_PRESSURE_CURVE_CALIBRATE TEMP=220')
  expect(await sent('VO_PRESSURE_CURVE_CALIBRATE TEMP=220', ['standby', ''], ['printing', ''], true, false)).toBeNull()
})
