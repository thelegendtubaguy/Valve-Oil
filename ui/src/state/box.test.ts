import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoxSent } from './box'

vi.mock('../moonraker/client', () => ({
  resolveMoonrakerOrigin: () => 'http://printer.test',
  MoonrakerClient: class {
    httpBase = 'http://printer.test'
    call() {
      return new Promise(() => {})
    }
    on() {}
    onState() {}
    connect() {}
  },
}))

it('keeps the derived Box while only things it does not show change', async () => {
  const { printer } = await import('./printer')
  const { sharedBox, filamentLists } = await import('./box')
  const lists = filamentLists.get()
  printer.set((s) => ({
    ...s,
    klippy: 'ready',
    commands: ['VO_CUT_FILAMENT'],
    status: { save_variables: { variables: { box_count: 1, enable_box: 1 } }, 'aht20_f heater_box1': { temperature: 30, humidity: 20 }, extruder: { temperature: 200 } },
  }))
  const first = sharedBox(printer.get(), lists)
  expect(first.canCut).toBe(true)
  // Temperatures, host statistics, the nozzle: the same Box object, so no Box card draws again.
  printer.set((s) => ({ ...s, temps: { extruder: { temperatures: [1] } }, host: { cpu: 5, cpuTemp: null, memory: null, uptime: 1, moonrakerCpu: null }, status: { ...s.status, extruder: { temperature: 201 } } }))
  expect(sharedBox(printer.get(), lists)).toBe(first)
  // The Box's own reading changes it.
  printer.set((s) => ({ ...s, status: { ...s.status, 'aht20_f heater_box1': { temperature: 31, humidity: 20 } } }))
  const next = sharedBox(printer.get(), lists)
  expect(next).not.toBe(first)
  expect(next.climates[0].temperature).toBe(31)
})

describe('a Box button waits for the printer', () => {
  afterEach(() => vi.useRealTimers())

  const LOAD: BoxSent = { action: 'load', slot: 2 }
  const flow = (fields: Record<string, unknown> | null) => ({ vo_box_motion: { task: { current_queue: [], current_step: null, is_paused: false, active_slot: null, ...fields } } })

  /** The stores with Klipper ready, and each command run, to finish or refuse by hand. */
  async function setup(task: Record<string, unknown> | null = null) {
    const { printer } = await import('./printer')
    const { boxSent, sendBox } = await import('./box')
    const report = (fields: Partial<ReturnType<typeof printer.get>>) => printer.set((s) => ({ ...s, ...fields }))
    report({ conn: 'open', klippy: 'ready', status: flow(task) })
    const runs: { sent: BoxSent; finish: () => void; refuse: () => void; done: Promise<unknown> }[] = []
    const press = (sent: BoxSent) => {
      let settle!: [() => void, () => void]
      const done = sendBox(sent, () => {
        const answer = new Promise<void>((resolve, reject) => (settle = [resolve, () => reject(new Error('refused'))]))
        runs.push({ sent, finish: () => settle[0](), refuse: () => settle[1](), done: Promise.resolve() })
        return answer
      })
      const run = runs.at(-1)
      if (run?.sent === sent) run.done = done.catch(() => {})
    }
    return { boxSent, report, runs, press }
  }

  it('sends one load however often it is pressed, and waits as long as it takes', async () => {
    vi.useFakeTimers()
    const { boxSent, report, runs, press } = await setup()
    press(LOAD)
    expect(boxSent.get()).toBe(LOAD)
    press({ action: 'load', slot: 2 })
    press({ action: 'eject', slot: 1 })
    expect(runs).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(600_000)
    // Another slot's flow, from another page, runs first. The load still waits behind it.
    report({ status: flow({ current_step: 'BOX_LOAD', active_slot: 0 }) })
    report({ status: flow(null) })
    expect(boxSent.get()).toBe(LOAD)
    // Its own flow takes over, and the wait doesn't come back once that has ended.
    report({ status: flow({ current_step: 'BOX_HEAT', active_slot: 2 }) })
    expect(boxSent.get()).toBeNull()
    report({ status: flow(null) })
    expect(boxSent.get()).toBeNull()
    runs[0].finish()
  })

  it('stops waiting once the command is refused, or finishes without a flow', async () => {
    const { boxSent, runs, press } = await setup()
    press(LOAD)
    runs[0].refuse()
    await runs[0].done
    expect(boxSent.get()).toBeNull()
    press({ action: 'cut' })
    expect(boxSent.get()).toEqual({ action: 'cut' })
    runs[1].finish()
    await runs[1].done
    expect(boxSent.get()).toBeNull()
  })

  it('stops waiting when Moonraker or Klipper is lost', async () => {
    const { boxSent, report, runs, press } = await setup()
    for (const lost of [{ conn: 'closed' as const }, { klippy: 'shutdown' as const }, { klippy: 'unknown' as const }]) {
      press(LOAD)
      expect(boxSent.get()).toBe(LOAD)
      report(lost)
      expect(boxSent.get()).toBeNull()
      report({ conn: 'open', klippy: 'ready' })
    }
    // The lost load's late answer leaves a newer press waiting.
    const eject: BoxSent = { action: 'eject', slot: 2 }
    press(eject)
    runs[0].refuse()
    await runs[0].done
    expect(boxSent.get()).toBe(eject)
    runs[3].finish()
    await runs[3].done
  })

  it('stops a flow while a retry waits', async () => {
    const failed = { current_step: 'BOX_LOAD', is_paused: true, active_slot: 2 }
    const { boxSent, report, runs, press } = await setup(failed)
    press({ action: 'retry' })
    press({ action: 'retry' })
    expect(runs).toHaveLength(1)
    const stop: BoxSent = { action: 'stop' }
    press(stop)
    press({ action: 'stop' })
    expect(runs).toHaveLength(2)
    runs[0].finish()
    await runs[0].done
    expect(boxSent.get()).toBe(stop)
    report({ status: flow(null) })
    expect(boxSent.get()).toBeNull()
    // A retry's wait ends as the step runs again.
    report({ status: flow(failed) })
    press({ action: 'retry' })
    expect(boxSent.get()).toEqual({ action: 'retry' })
    report({ status: flow({ ...failed, is_paused: false }) })
    expect(boxSent.get()).toBeNull()
  })
})
