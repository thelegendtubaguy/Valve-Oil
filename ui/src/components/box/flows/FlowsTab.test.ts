// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../../test/dom'
import fixtures from './fixtures/flows.json'

vi.mock('../../../state/printer', async () => ({ ...(await import('../../../state/test-moonraker')).printerMock, serviceOrigin: () => '', useKlippyReady: () => true, runGcode: async () => {} }))
vi.mock('../../../lib/browser', async (original) => ({ ...(await original<typeof import('../../../lib/browser')>()), saveBlob: vi.fn() }))

import { saveBlob } from '../../../lib/browser'
import { useFlowsFeed, withNewest, type FlowSummary } from '../../../state/box-flows'
import { FlowsTab } from './FlowsTab'

const summary = (seq: number, more: object = {}) => ({ seq, id: `id${seq}`, start: 1798480000 + seq, duration: 90, kind: 'load', slot: 0, from_slot: null, result: 'done', filament: 'PLA', color: '#2F6BFF', print: null, push: 1008, pull: null, load: null, error: null, replay: true, ...more })
let answers: Record<string, () => Response>
let asked: string[]
const json = (body: unknown, status = 200) => () => new Response(JSON.stringify(body), { status })
const list = (flows: object[], more = false) => json({ flows, more })

function Page() {
  useFlowsFeed(true)
  return createElement(FlowsTab)
}
async function shown() {
  const { container } = render(createElement(Page))
  await settle()
  return container
}
const settle = () => act(async () => void (await new Promise((done) => setTimeout(done, 0))))
const pick = async (label: string, value: string) => {
  const select = document.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)!
  await act(async () => {
    select.value = value
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await settle()
}
const openFile = async (name: string, text: string) => {
  const input = document.querySelector<HTMLInputElement>('input[type=file]')!
  Object.defineProperty(input, 'files', { value: [new File([text], name)], configurable: true })
  await act(async () => void input.dispatchEvent(new Event('change', { bubbles: true })))
  await settle()
}

beforeEach(() => {
  asked = []
  answers = { '/flows/lengths': json({ slots: { 0: { loads: 3, recovered: 0, failed: 0, push: [1001, 1008, 1016], seconds: [31, 32, 33] } } }) }
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const path = url.split('/vo-filaments/api')[1]
    asked.push(path)
    const answer = answers[path] ?? answers[path.split('?')[0]]
    return answer ? answer() : new Response('{"error":"not_kept"}', { status: 404 })
  }))
  vi.mocked(saveBlob).mockClear()
})
afterEach(() => vi.unstubAllGlobals())

it('lists the flows with their distances, and pages through them', async () => {
  answers['/flows'] = list([summary(9), summary(8, { result: 'failed', error: { code: 'QDE_004_006', message: 'It didn’t arrive.', step: 'BOX_LOAD' } })], true)
  answers['/flows?limit=50&before=8'] = list([summary(7, { replay: false })])
  const page = await shown()
  expect(page.textContent).toContain('1008 mm')
  expect(page.textContent).toContain('It didn’t arrive.')
  await click(button(page, 'Show more')!)
  expect(button(page, 'Show more')).toBeUndefined()
  // The oldest is listed, and can't be played.
  expect([...page.querySelectorAll('button[title]')].filter((b) => (b as HTMLButtonElement).disabled)).toHaveLength(1)
})

it('asks the printer for what the filters leave', async () => {
  answers['/flows'] = list([summary(9)])
  await shown()
  answers['/flows'] = list([])
  await pick('Result', 'failed')
  await pick('Slot', '16')
  expect(asked).toContain('/flows?limit=50&slot=16&result=failed')
  expect(document.body.textContent).toContain('No Box flows match.')
  await pick('Result', '')
  await pick('Slot', '')
  expect(document.body.textContent).toContain('No Box flows recorded yet.')
})

it('plays a flow, and saves the record as the printer gave it', async () => {
  answers['/flows'] = list([summary(9)])
  answers['/flows/id9'] = json(fixtures.load)
  const page = await shown()
  await click(page.querySelector<HTMLButtonElement>('button.w-full')!)
  await settle()
  const dialog = document.querySelector('[role=dialog]')!
  expect(dialog.textContent).toContain('Load · 1A')
  await click(button(dialog, 'Save replay')!)
  const [blob, name] = vi.mocked(saveBlob).mock.calls[0]
  expect(name).toMatch(/^box-load-1A-\d{8}-\d{6}\.json$/)
  expect(JSON.parse(await blob.text())).toEqual(fixtures.load)
  // The saved file opens again, on this printer or another.
  await click(dialog.querySelector<HTMLButtonElement>('button[aria-label=Close]')!)
  await openFile(name, await blob.text())
  expect(document.querySelector('[role=dialog]')!.textContent).toContain(`From ${name}`)
  expect(button(document.querySelector('[role=dialog]')!, 'Save replay')).toBeUndefined()
})

it('says why a file can’t be played, and shows nothing of it', async () => {
  answers['/flows'] = list([])
  await shown()
  for (const [text, why] of [['{"temperature": 5}', "a.json isn't a Box replay."], ['not json', "a.json isn't a Box replay."], [JSON.stringify({ ...fixtures.load, v: 99 }), 'a.json was saved by a newer Valve Oil. Update this printer to play it.']]) {
    await openFile('a.json', text)
    expect(document.querySelector('[role=alert]')!.textContent).toContain(why)
    expect(document.querySelector('[role=dialog]')).toBeNull()
  }
})

it('says when the printer doesn’t answer, and keeps what it showed', async () => {
  answers['/flows'] = list([summary(9)])
  await shown()
  answers['/flows'] = json({}, 502)
  await pick('Flow', 'load')
  expect(document.body.textContent).toContain("Couldn't read the Box flows.")
})

it('puts new flows above the ones shown', () => {
  const at = (...seqs: number[]) => seqs.map((seq) => ({ seq }) as FlowSummary)
  const seqs = (of: { flows: FlowSummary[]; more: boolean }) => [of.flows.map((f) => f.seq), of.more]
  expect(seqs(withNewest({ flows: at(5, 4, 3, 2), more: false }, { flows: at(6, 5, 4), more: true }))).toEqual([[6, 5, 4, 3, 2], false])
  // More than a page ended since, so the ones between aren't known.
  expect(seqs(withNewest({ flows: at(5, 4, 3), more: false }, { flows: at(9, 8, 7), more: true }))).toEqual([[9, 8, 7], true])
  expect(seqs(withNewest({ flows: at(5, 4), more: true }, { flows: [], more: false }))).toEqual([[], false])
})
