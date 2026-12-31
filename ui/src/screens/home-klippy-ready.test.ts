// Home's job card, the macros, and the print's prompts wait for Klipper to be ready on this connection, while the card
// keeps showing the printer's last state.
import '../test/static-page'
import { createElement, type FunctionComponent } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

// The file's metadata reads, which have no server snapshot to render with: the file is there, without metadata.
vi.mock('../state/files', async (original) => ({ ...(await original<typeof import('../state/files')>()), useGcodesFile: (name: string | null) => name, useFileMeta: () => undefined, useFilesMeta: () => ({}) }))

import { printer, type KlippyState } from '../state/printer'
import { t } from '../i18n'
import { JobCard } from './Home'
import { MacroButton } from '../components/control/Macros'
import { PauseReason } from '../components/printing/PauseReason'

function page(klippy: KlippyState, state = 'printing') {
  printer.set((s) => ({
    ...s,
    conn: 'open',
    klippy,
    objects: ['toolhead', 'extruder', 'print_stats'],
    status: { print_stats: { state, filename: 'part.gcode' }, gcode_move: { speed_factor: 1, extrude_factor: 1, homing_origin: [0, 0, 0, 0] } },
  }))
}

const render = (card: FunctionComponent) => renderToStaticMarkup(createElement(card))
/** The opening tag of the button whose attributes or text include `text`. */
const button = (html: string, text: string) => {
  const at = html.indexOf(text)
  expect(at, text).toBeGreaterThan(-1)
  const start = html.lastIndexOf('<button', at)
  return html.slice(start, html.indexOf('>', start) + 1)
}
const disabled = (html: string, text: string) => /\sdisabled=""/.test(button(html, text))

const macro = { name: 'CLEAN_NOZZLE', alias: '', visible: true, disabledWhilePrinting: false, color: '', categoryId: '' }
const CASES: [string, string, FunctionComponent, string][] = [
  ['job card: Pause', 'printing', JobCard, ` ${t('common.pause')}</button>`],
  ['job card: Resume', 'paused', JobCard, ` ${t('home.job.resume')}</button>`],
  ['job card: Tune', 'printing', JobCard, ` ${t('home.tune.title')}</button>`],
  ['job card: Cancel', 'printing', JobCard, t('home.job.cancel_hold').split('<')[0]],
  ['job card: Done', 'complete', JobCard, `>${t('common.done')}</button>`],
  ['macro', 'standby', () => createElement(MacroButton, { macro }), '>CLEAN_<wbr/>NOZZLE<'],
  ['pause reason: Resume', 'paused', () => createElement(PauseReason, { pause: { reason: 'runout', step: '' } as never, resuming: false, onResume: () => {} }), ` ${t('home.job.resume')}</button>`],
]

describe("Home's commands while Klipper has not answered on this connection", () => {
  it.each(CASES)('%s is enabled once Klipper is ready', (_, state, card, text) => {
    page('ready', state)
    expect(disabled(render(card), text)).toBe(false)
  })

  it.each(CASES)('%s waits while Klipper has not answered', (_, state, card, text) => {
    page('unknown', state)
    expect(disabled(render(card), text)).toBe(true)
  })

  it.each(CASES)('%s waits while Klipper is shut down', (_, state, card, text) => {
    page('shutdown', state)
    expect(disabled(render(card), text)).toBe(true)
  })
})
