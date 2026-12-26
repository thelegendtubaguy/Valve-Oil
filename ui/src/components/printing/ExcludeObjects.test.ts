// @vitest-environment happy-dom
// A file can give an object's centre without its outline (issue #935). Its dot on the map works as an outline does.
import { createElement, Fragment } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'

const sent = vi.hoisted(() => [] as string[])
vi.mock('../control/common', async (original) => ({ ...(await original<typeof import('../control/common')>()), send: (g: string) => void sent.push(g) }))

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost' })
const { printer } = await import('../../state/printer')
const { AskHost } = await import('../ui')
const { ExcludeObjectsDialog } = await import('./ExcludeObjects')

/** The dialog's map, and each object's shape on it by its name. */
function map() {
  const svg = document.querySelector('svg[role="img"]')!
  const shape = (name: string) => [...svg.querySelectorAll('g')].find((g) => g.querySelector('title')?.textContent === name)!
  return { svg, shape }
}
const pick = (el: Element) => act(async () => void el.dispatchEvent(new MouseEvent('click', { bubbles: true })))

describe('an object without an outline on the exclude map', () => {
  beforeEach(() => {
    sent.splice(0)
    printer.set((s) => ({
      ...s,
      status: {
        ...s.status,
        print_stats: { filename: 'dowels.gcode', state: 'printing', total_duration: 600 },
        exclude_object: { objects: [{ name: 'DOWEL_0', center: [100, 100] }, { name: 'DOWEL_1', center: [120, 100] }], excluded_objects: ['DOWEL_1'], current_object: null },
      },
    }))
    render(createElement(Fragment, null, createElement(ExcludeObjectsDialog, { onClose: () => {} }), createElement(AskHost)))
  })

  it('is excluded by clicking its dot, once confirmed', async () => {
    await pick(map().shape('DOWEL 0').querySelector('circle')!)
    expect(sent).toEqual([])
    expect(document.body.textContent).toContain('Exclude DOWEL 0?')
    await click(button(document.body, 'Exclude')!)
    expect(sent).toEqual(['EXCLUDE_OBJECT NAME=DOWEL_0'])
  })

  it('is crossed out and not clickable once excluded', async () => {
    const out = map().shape('DOWEL 1')
    expect(out.querySelectorAll('line')).toHaveLength(2)
    await pick(out.querySelector('circle')!)
    expect(document.body.textContent).not.toContain('Exclude DOWEL 1?')
  })
})
