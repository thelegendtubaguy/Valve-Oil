// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, render } from '../test/dom'
import { parseVoStatus } from '../qidi/vo-status'

vi.stubGlobal('location', new URL('http://127.0.0.1:7125/valve-oil/#/updates'))
vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
const { valveOil } = await import('../state/valve-oil')
const { UpdatesTab } = await import('./Updates')

const LABEL = 'Installing the latest Valve Oil release'
const RECONNECTING = 'Waiting for the printer to answer.'
const free = { allowed: true, blocked_by: [] }
const install = {
  state: 'running', origin: 'update_now', steps: ['Check the printer', 'System changes', 'Finish'], index: 2, detail: null,
  from_version: '26.12.27.1', to_version: '26.12.28.1', started_at: '2026-12-29T17:59:46Z', finished_at: null, log: 'valve-oil-install-20261229-115934.log',
}
const run = { id: 'run-1', kind: 'update_now', state: 'running', step: 'install', step_label: LABEL, started_at: '2026-12-29T17:59:02Z', finished_at: null, message: '', resumed: false }
const job = { id: 'job-1', kind: 'update_now', state: 'running', started_at: '2026-12-29T17:58:58Z', finished_at: null, log: ['Downloading'], message: '', run_id: 'run-1' }
const base = {
  schema: 1,
  release: { installed: '26.12.27.1', channel: 'release', commit: null },
  printer: { id: 'plus5', name: 'QIDI Plus 5', firmware: '01.01.02.02' },
  auto_update: { enabled: false, experimental: false, check_hours: 6 },
  check: { at: '2026-12-29T17:00:00Z', result: 'ok', message: '', running: false },
  check_now: { ...free, last: null },
  pending: [{ kind: 'release', version: '26.12.28.1', current: '26.12.27.1', board: null, blocked_by: [] }],
  boards: [], busy: false, printer_busy: false, update_now: free, uninstall: free,
}

function open(changes: object, away = false) {
  const status = parseVoStatus({ ...base, ...changes })
  if (!status) throw new Error('status did not parse')
  const el = render(createElement(UpdatesTab, { tabs: () => null })).container
  act(() => valveOil.set((s) => ({ ...s, status, fresh: true, expectUpdate: status.busy, reconnectingSince: away ? Date.now() : null, now: Date.now() })))
  const count = (text: string) => el.textContent!.split(text).length - 1
  return { el, count }
}

beforeEach(() => {
  vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: true, addEventListener: () => {}, removeEventListener: () => {} } as unknown as MediaQueryList)
})

describe('a running update', () => {
  it.each([
    ["as the installer's steps", { busy: true, run, job, progress: install }, 'Updating Valve Oil from 26.12.27.1 to 26.12.28.1'],
    ["as its own step before the installer's", { busy: true, run, job }, LABEL],
    ['over an install that stopped before it', { busy: true, run, job, progress: { ...install, state: 'failed', finished_at: new Date().toISOString() } }, LABEL],
    ['started over SSH, which has no run', { busy: true, progress: { ...install, origin: 'ssh' } }, 'Started over SSH'],
    ['that has not said what it does', { busy: true }, 'Starting the update'],
  ])('shows once, %s', (_, changes, shown) => {
    const { el, count } = open(changes, true)
    expect(count(shown)).toBe(1)
    expect(el.querySelectorAll('.bar')).toHaveLength(1)
    expect(count("Don't turn the printer off")).toBe(1)
    expect(count(RECONNECTING)).toBe(1)
    expect(count("The install didn't finish")).toBe(0)
    expect(count('Waiting to install')).toBe(0)
    for (const name of ['Update now', 'Check now', 'Uninstall']) expect(button(el, name), name).toBeUndefined()
    // The settings stay.
    expect(count('Automatic updates')).toBe(1)
  })
})

it('offers what is waiting, and shows how the last update ended, once none runs', () => {
  const { el, count } = open({ run: { ...run, state: 'failed', finished_at: '2026-12-29T18:01:05Z', message: 'The download failed.' } })
  expect(count('Waiting to install')).toBeGreaterThan(0)
  expect(count('The update failed')).toBe(1)
  expect(el.querySelectorAll('.bar')).toHaveLength(0)
  for (const name of ['Update now', 'Check now', 'Uninstall']) expect(button(el, name), name).toBeDefined()
})
