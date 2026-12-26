// @vitest-environment happy-dom
import { createElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { button, click, render } from './test/dom'

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost' })
const { printer } = await import('./state/printer')
const { KlippyStrip } = await import('./App')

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
    expect(el.querySelector('.truncate')).toBeNull()
    expect(el.querySelector('.whitespace-pre-line')).not.toBeNull()
    expect(button(el, 'Show all')).toBeUndefined()
    expect(strip(FAULT[0]).querySelector('.truncate')).toBeNull()
  })

  it('cuts a longer one to its first line until Show all', async () => {
    const el = strip([...FAULT, 'A third line'].join('\n'))
    expect(el.querySelector('.truncate')!.textContent).toBe(FAULT[0])
    expect(el.textContent).not.toContain(FAULT[1])
    await click(button(el, 'Show all')!)
    expect(el.textContent).toContain('A third line')
    expect(el.querySelector('.truncate')).toBeNull()
  })
})
