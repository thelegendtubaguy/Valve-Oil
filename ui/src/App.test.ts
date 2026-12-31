// @vitest-environment happy-dom
import { createElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from './test/dom'

vi.stubGlobal('location', { search: '', hash: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost' })
const { printer } = await import('./state/printer')
const { KlippyStrip, Warnings } = await import('./App')

const strip = (klippyMessage: string) => {
  printer.set((s) => ({ ...s, conn: 'open', klippy: 'shutdown', klippyMessage }))
  return render(createElement(KlippyStrip)).container
}
// closed_loop.py's longest message.
const FAULT = [
  "The Y motor's driver reported a position error out of tolerance and turned the motor off.",
  "Turn the printer off, check that motor's cable and that the toolhead moves freely, then turn the printer on again.",
]

describe("the strip's message while Klipper is stopped", () => {
  it('shows a message of one or two lines whole and wrapped', () => {
    const el = strip(FAULT.join('\n'))
    expect(el.textContent).toContain(FAULT.join('\n'))
    expect(el.querySelector('[class*="truncate"]')).toBeNull()
    expect(el.querySelector('.whitespace-pre-line')).not.toBeNull()
    expect(button(el, 'Show all')).toBeUndefined()
    expect(strip(FAULT[0]).querySelector('[class*="truncate"]')).toBeNull()
  })

  it('cuts a longer one to its first line until Show all', async () => {
    const el = strip([...FAULT, 'A third line'].join('\n'))
    expect(el.querySelector('[class*="truncate"]')!.textContent).toBe(FAULT[0])
    expect(el.textContent).not.toContain(FAULT[1])
    await click(button(el, 'Show all')!)
    expect(el.textContent).toContain('A third line')
    expect(el.querySelector('[class*="truncate"]')).toBeNull()
  })
})

describe('the printer warnings on a phone', () => {
  const warnings = [
    { id: 'shaper', level: 'warning', title: 'No input shaper calibration is saved.', message: 'Measure vibrations.' },
    { id: 'box_firmware_unsupported_box1', level: 'error', title: "Box 1 can't get the firmware yet.", message: 'Open an issue at https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml and attach the log.', url: 'https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml&title=Box' },
  ]
  const show = (matches: boolean) => {
    vi.spyOn(window, 'matchMedia').mockReturnValue({ matches, addEventListener: () => {}, removeEventListener: () => {} } as unknown as MediaQueryList)
    printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { ...s.status, vo_printer_warnings: { warnings } } }))
    return render(createElement(Warnings)).container
  }

  it('shows the most serious one until the rest are opened', async () => {
    const el = show(true)
    expect(el.textContent).toContain('Box 1')
    expect(el.textContent).not.toContain('input shaper')
    await click(button(el, 'Show 1 more')!)
    expect(el.textContent!.indexOf('Box 1')).toBeLessThan(el.textContent!.indexOf('input shaper'))
    await click(button(el, 'Show less')!)
    expect(el.textContent).not.toContain('input shaper')
  })

  it("shows them all, in the printer's order, where there is room", () => {
    const el = show(false)
    expect(el.textContent!.indexOf('input shaper')).toBeLessThan(el.textContent!.indexOf('Box 1'))
    expect(el.querySelector('button')).toBeNull()
  })

  it("links a board's issue rather than writing out its address", () => {
    const el = show(false)
    expect(el.textContent).toContain('Open an issue at GitHub and attach the log.')
    expect([...el.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toContain(warnings[1].url)
  })
})

describe('the warning that Valve Oil needs to be installed again', () => {
  const reinstall = (release: string) => ({ id: 'valve_oil_release_waiting', level: 'warning', title: 'Valve Oil needs to be installed again.', message: 'Automatic updates are off.', reinstall: release })
  const newer = { id: 'valve_oil_release_waiting', level: 'warning', title: 'Valve Oil 26.12.28.1 is waiting.', message: 'Automatic updates are off.' }
  const shaper = { id: 'shaper', level: 'warning', title: 'No input shaper calibration is saved.', message: '' }
  const report = (...warnings: unknown[]) => act(() => printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { ...s.status, vo_printer_warnings: { warnings } } })))
  const dismiss = (el: HTMLElement) => el.querySelector<HTMLElement>('[aria-label="Dismiss"]')
  const open = (small = false) => {
    vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: small, addEventListener: () => {}, removeEventListener: () => {} } as unknown as MediaQueryList)
    return render(createElement(Warnings)).container
  }

  it.each([['a wide screen', false], ['a phone', true]])('is the only one that can be dismissed, on %s', async (_, small) => {
    report()
    const el = open(small)
    report(reinstall('26.12.27.1'), shaper)
    await click(dismiss(el)!)
    expect(el.textContent).not.toContain('installed again')
    expect(el.textContent).toContain('input shaper')
    expect(dismiss(el)).toBeNull()
  })

  it('stays dismissed while Klipper restarts and when its message changes', async () => {
    report()
    const el = open()
    report(reinstall('26.12.27.1'))
    await click(dismiss(el)!)
    act(() => printer.set((s) => ({ ...s, klippy: 'startup', status: {} })))
    report({ ...reinstall('26.12.27.1'), message: 'Automatic updates are on.' })
    expect(el.textContent).toBe('')
  })

  it.each([
    ['for another release', [reinstall('26.12.28.1')]],
    ['as a newer release', [newer]],
  ])('shows again %s', async (_, next) => {
    report()
    const el = open()
    report(reinstall('26.12.27.1'))
    await click(dismiss(el)!)
    report(...next)
    expect(el.textContent).toContain(next[0].title)
  })

  it('shows again when it returns after the printer stopped reporting it', async () => {
    report()
    const el = open()
    report(reinstall('26.12.27.1'))
    await click(dismiss(el)!)
    report()
    report(reinstall('26.12.27.1'))
    expect(el.textContent).toContain('installed again')
  })
})

it('leaves out what is waiting while an update installs it, and keeps other warnings', () => {
  vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: false, addEventListener: () => {}, removeEventListener: () => {} } as unknown as MediaQueryList)
  const warning = (id: string) => ({ id, level: 'warning', title: `${id}.`, message: '' })
  const waiting = ['valve_oil_release_waiting', 'valve_oil_firmware_waiting', 'valve_oil_board_waiting'].map(warning)
  const report = (...warnings: unknown[]) => act(() => printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { ...s.status, vo_printer_warnings: { warnings } } })))
  const el = render(createElement(Warnings)).container
  report(...waiting, warning('shaper'))
  for (const w of waiting) expect(el.textContent).toContain(w.title)
  report(warning('valve_oil_update_running'), ...waiting, warning('shaper'))
  expect(el.textContent!.trim()).toBe('shaper.')
})
