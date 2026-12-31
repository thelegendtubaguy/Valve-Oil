// @vitest-environment happy-dom
// The printer menu, the offer to pair, the pairing question, Settings → Paired printers, and the alerts.
import { createElement, Fragment } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, button, click, render, typeInto } from '../../test/dom'
import { fake, resetFake } from '../../state/test-moonraker'
import { M4, max4, max4With, ORIGIN, P5, plus5, plus5With, S5, smart5, startPage, THROUGH_P5 } from '../../state/test-peers'

vi.mock('../../state/printer', async () => {
  const { printerMock } = await import('../../state/test-moonraker')
  const { printerBase } = await import('../../lib/page')
  return { ...printerMock, client: Object.assign(printerMock.client, { httpBase: 'http://max4.test' }), serviceOrigin: printerBase }
})

beforeEach(() => {
  resetFake()
  fake.answer = () => 'token'
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
const NEW = { id: P5, name: 'Plus 5', model: 'plus5', address: '192.168.1.51' }
const pairing = (side: 'asked' | 'asking', more = {}) => ({ side, printer: NEW, group: [], digits: '604218', share: ['filaments', 'spools', 'presets', 'notifications', 'alerts', 'downloads'], ...more })

/** Everything about other printers, on a page at `hash` of the Max 4 whose vo-peers answers `state`. */
async function open(state: Record<string, unknown>, { hash = '#/', base = ORIGIN, first = state } = {}) {
  const page = await startPage(`${base}/valve-oil/${hash}`, { [ORIGIN]: first, [base]: state })
  // Loaded here, as the page loads them when they're first shown.
  await Promise.all([import('./Pairing'), import('./SameItemsDialog')])
  const { PrinterMenu, OtherPrinters } = await import('./PrinterMenu')
  const { OfferStrip, SameItemsStrip } = await import('./Strips')
  const { PairingHost } = await import('./PairingHost')
  const { PrinterAlerts } = await import('./Alerts')
  const { PairedPrinterSettings } = await import('../settings/PairedPrinters')
  const { Toasts } = await import('../toast')
  const { AskHost } = await import('../ui')
  const Menu = () => {
    const { printers, shown } = page.peers.useMenu()
    return printers.length ? createElement(PrinterMenu, { name: 'Shown', printers, shown }) : null
  }
  const parts = [Menu, OfferStrip, SameItemsStrip, PairingHost, PrinterAlerts, ...(hash.includes('printers') ? [PairedPrinterSettings] : []), OtherPrinters, Toasts, AskHost]
  render(createElement(Fragment, null, ...parts.map((part, i) => createElement(part, { key: i }))))
  page.peers.startPeers()
  await settle()
  await settle()
  return Object.assign(page, { text: () => document.body.textContent ?? '', dialog: () => document.querySelector('[role="dialog"]') })
}
const press = async (text: string, within: ParentNode = document) => {
  const el = button(within, text)
  if (!el) throw new Error(`No ${text} in ${within.textContent}`)
  await click(el)
  await settle()
}
const toggle = (label: string) => document.querySelector<HTMLButtonElement>(`[role="switch"][aria-label="${label}"]`)
const paths = (sent: { method: string; url: string }[]) => sent.map((s) => `${s.method} ${s.url.split('/vo-peers/api/v1')[1]}`)

it('shows nothing while no other printer is paired or found', async () => {
  const page = await open(max4With())
  expect(page.text()).toBe('')
})

it('lists the paired printers in the menu with what they do, and goes to the one picked', async () => {
  const page = await open(max4With(plus5, smart5, { ...plus5, id: 'q2', name: 'Plus 5', address: '192.168.1.53', state: 'klipper', progress: null }), { hash: '#/tune' })
  await click(document.querySelector<HTMLElement>('[aria-haspopup="menu"]')!)
  const items = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
  // Two of one name have their addresses.
  expect(items.map((i) => i.textContent)).toEqual(['Max 4', 'Plus 5192.168.1.51Printing · 42%', 'ShedNot answering', 'Plus 5192.168.1.53Klipper stopped'])
  expect(items.map((i) => i.getAttribute('aria-current'))).toEqual(['true', null, null, null])
  await click(items[1])
  await settle()
  expect(page.went).toEqual([`${THROUGH_P5}/valve-oil/#/tune`])
})

it('offers to pair with a printer that was found, until it is turned down', async () => {
  const page = await open({ ...max4With(), found: [{ ...NEW, offer: true }] })
  expect(page.text()).toContain('Plus 5 is on your network')
  expect(page.text()).toContain('192.168.1.51')
  page.answer = ({ url }) => (url.endsWith('/dismiss') ? [200, { ...max4With(), found: [{ ...NEW, offer: false }] }] : undefined)
  await press('Not now')
  expect(paths(page.sent)).toEqual([`POST /found/${P5}/dismiss`])
  expect(page.text()).toBe('')
})

it('asks on the printer that was asked, naming the whole group, and only there takes the answer', async () => {
  const page = await open(max4With({ ...smart5, name: 'Shed' }))
  act(() => page.change(ORIGIN, { pairing: pairing('asked', { group: ['Q2'] }) }))
  await settle()
  const dialog = page.dialog()!
  expect(dialog.textContent).toContain('Pair with Plus 5?')
  expect(dialog.textContent).toContain('604 218')
  expect(dialog.textContent).toContain('These printers will all be paired: Max 4, Shed, Plus 5, and Q2.')
  expect(dialog.textContent).toContain('Whoever can open one of these printers can control all of them.')
  // It opened by itself, so no button of it looks picked.
  expect(document.activeElement).toBe(dialog)
  // What they'll share is what both have on, whatever this printer's own switches say. Those are in Settings.
  expect(toggle('Spools')).toBeNull()
  expect(dialog.textContent).toContain("They'll share filaments, spools, temperature presets, notification services, alerts, and update downloads. Change this in Settings → Paired printers.")
  act(() => page.change(ORIGIN, { printers: [], pairing: pairing('asked', { share: ['filaments', 'alerts'] }) }))
  expect(dialog.textContent).toContain("They'll share filaments and alerts.")
  act(() => page.change(ORIGIN, { pairing: pairing('asked', { share: [] }) }))
  expect(dialog.textContent).not.toContain('share')
  expect(dialog.textContent).toContain('Whoever can open one of these printers can control the other.')
  page.answer = () => [200, max4With(plus5)]
  await press('Accept', dialog)
  expect(paths(page.sent)).toEqual(['POST /pair/accept'])
  expect(page.sent[0].body).toEqual({ digits: '604218' })
  expect(page.dialog()).toBeNull()
  expect(page.text()).toContain('Paired with Plus 5')
})

it('accepts only the digits that were shown, and says when another printer is asking by then', async () => {
  const page = await open({ ...max4With(), pairing: pairing('asked') })
  // The Shed asks while the answer is on its way, which this page hears of only after Accept.
  page.answer = () => {
    page.states[ORIGIN] = { ...max4With(), pairing: { ...pairing('asked', { digits: '113355' }), printer: { ...NEW, id: S5, name: 'Shed' } } }
    return [409, { message: 'Shed is asking to pair now. Compare the digits again.' }]
  }
  await press('Accept', page.dialog()!)
  expect(page.sent[0].body).toEqual({ digits: '604218' })
  expect(page.dialog()!.textContent).toContain('Shed is asking to pair now. Compare the digits again.')
  expect(page.dialog()!.textContent).toContain('113 355')
  page.answer = () => [409, { message: 'No printer is asking to pair any more.' }]
  page.states[ORIGIN] = max4With()
  await press('Accept', page.dialog()!)
  expect(page.sent[1].body).toEqual({ digits: '113355' })
  expect(page.dialog()).toBeNull()
  expect(page.text()).toContain('No printer is asking to pair any more.')
})

it('shows the digits on the printer that asked, with only Cancel, and why pairing ended', async () => {
  const page = await open({ ...max4With(), pairing: pairing('asking', { digits: null }) })
  expect(page.dialog()!.textContent).toContain('Waiting for Plus 5…')
  act(() => page.change(ORIGIN, { pairing: pairing('asking') }))
  expect(page.dialog()!.textContent).toContain('Accept on Plus 5 if it shows the same number.')
  expect(button(document, 'Cancel')).toBeDefined()
  expect(button(document, 'Accept')).toBeUndefined()
  act(() => page.change(ORIGIN, { pairing: null, ended: { reason: 'declined', printer: 'Plus 5' } }))
  await settle()
  expect(page.dialog()).toBeNull()
  expect(page.text()).toContain('Plus 5 declined.')
})

it('keeps a question that was closed in Settings, and says there why pairing ended until that is closed', async () => {
  const page = await open({ ...max4With(), pairing: pairing('asked') }, { hash: '#/settings/printers' })
  await click(document.querySelector<HTMLElement>('[role="dialog"] [aria-label="Close"]')!)
  expect(page.dialog()).toBeNull()
  expect(page.text()).toContain('604 218')
  expect(button(document, 'Accept')).toBeDefined()
  act(() => page.change(ORIGIN, { pairing: null, ended: { reason: 'timeout', printer: 'Plus 5' } }))
  await settle()
  expect(page.text()).toContain('Nobody answered on Plus 5 in time.')
  page.answer = () => [200, max4With()]
  await click(document.querySelector<HTMLElement>('[aria-label="Dismiss"]')!)
  await settle()
  expect(paths(page.sent)).toEqual(['POST /pair/cancel'])
  expect(page.text()).not.toContain('Nobody answered')
})

it('adds a printer by its address, and says why one cannot be', async () => {
  const page = await open(max4With(), { hash: '#/settings/printers' })
  expect(page.text()).toContain('No other Valve Oil printers found.')
  // There is nothing to share with until a printer is found.
  expect(toggle('Filaments')).toBeNull()
  act(() => page.change(ORIGIN, { found: [{ ...NEW, offer: true }] }))
  expect(toggle('Filaments')).not.toBeNull()
  act(() => page.change(ORIGIN, { found: [] }))
  await press('Add by address')
  page.answer = () => [502, { message: 'No Valve Oil printer answered at 192.168.1.9.' }]
  typeInto(document.querySelector<HTMLInputElement>('[role="dialog"] input')!, ' 192.168.1.9 ')
  await press('Pair', page.dialog()!)
  expect(page.sent[0].body).toEqual({ address: '192.168.1.9' })
  expect(page.dialog()!.textContent).toContain('No Valve Oil printer answered at 192.168.1.9.')
  page.answer = () => [200, { ...max4With(), pairing: pairing('asking') }]
  await press('Pair', page.dialog()!)
  expect(page.dialog()!.textContent).toContain('Pairing with Plus 5')
})

it('pairs with one that was found, and unpairs one or the printer itself', async () => {
  const page = await open({ ...max4With(plus5, smart5), found: [{ ...NEW, id: 'q2', name: 'Q2', offer: false }] }, { hash: '#/settings/printers' })
  await press('Pair')
  expect(page.sent[0].body).toEqual({ id: 'q2' })
  const unpairs = [...document.querySelectorAll('button')].filter((b) => b.textContent === 'Unpair')
  // The printer itself comes first, and leaves a group of three.
  expect(unpairs).toHaveLength(3)
  await click(unpairs[1])
  expect(page.dialog()!.textContent).toContain('Unpair Plus 5?')
  page.answer = () => [200, max4With(smart5)]
  await press('Unpair', page.dialog()!)
  expect(paths(page.sent).at(-1)).toBe(`DELETE /printers/${P5}`)
  // Of two printers only the other one can be unpaired, which is the same.
  expect([...document.querySelectorAll('button')].filter((b) => b.textContent === 'Unpair')).toHaveLength(1)
  act(() => page.change(ORIGIN, { printers: [plus5, smart5] }))
  await press('Unpair')
  expect(page.dialog()!.textContent).toContain('Unpair this printer?')
  await press('Unpair', page.dialog()!)
  expect(paths(page.sent).at(-1)).toBe(`DELETE /printers/${M4}`)
})

it('switches what is shared, and says what a printer cannot share', async () => {
  const older = { ...plus5, update_needed: { kinds: ['spools', 'presets'], printer: P5 } }
  const page = await open({ ...max4With(older), share: { filaments: true, alerts: true }, not_shared: [{ kind: 'notifications', name: 'Chat', reason: 'full' }] }, { hash: '#/settings/printers' })
  expect(page.text()).toContain('Needs an update to share spools and temperature presets.')
  expect(page.text()).toContain("Chat isn't shared. A printer holds at most 10 notification services.")
  // Spools are kept on a Spoolman server.
  expect(toggle('Spools')).toBeNull()
  page.answer = () => [500, { message: "The switches couldn't be saved." }]
  await click(toggle('Alerts')!)
  await settle()
  expect(page.sent[0]).toMatchObject({ method: 'PATCH', body: { alerts: false } })
  expect(toggle('Alerts')!.getAttribute('aria-checked')).toBe('true')
  expect(page.text()).toContain("The switches couldn't be saved.")
  // An earlier release has no print queue to share.
  expect(toggle('Print queue')).toBeNull()
  act(() => page.change(ORIGIN, { share: { queue: true } }))
  await click(toggle('Print queue')!)
  expect(page.sent.at(-1)).toMatchObject({ method: 'PATCH', body: { queue: false } })
})

const filament = (max: number) => ({ name: 'Shop PETG', entry: { filament_vendor: 'Shop', type: 'PETG', nozzle_temperature: [230, max] } })

it('joins all identical items in one press', async () => {
  const same = Array.from({ length: 20 }, (_, i) => ({ id: `q${i}`, mine: filament(260), theirs: filament(260), same: true, printer: P5 }))
  const page = await open({ ...max4With(plus5), questions: { filaments: 20 } })
  page.answer = ({ method }) => (method === 'GET' ? [200, { questions: same }] : [200, max4With(plus5)])
  await press('Review')
  await press('Join 20')
  expect(page.sent.at(-1)!.body).toEqual({ answers: same.map(({ id }) => ({ id, join: 'mine' })) })
  expect(page.dialog()).toBeNull()
  expect(page.text()).not.toContain('look the same')
})

it('shows both sets of values where they differ, and asks for another name to keep both', async () => {
  const lists: Record<string, unknown[]> = {
    filaments: [
      { id: 'shop', mine: filament(250), theirs: filament(265), same: false, printer: P5 },
      { id: 'shipped:QFB99', mine: filament(250), theirs: filament(270), same: false, printer: P5 },
    ],
    presets: [{ id: 'petg', mine: { name: 'PETG', values: { extruder: { value: 245, type: 'heater', active: true } } }, theirs: { name: 'PETG', values: { extruder: { value: 250, type: 'heater', active: true } } }, same: false, printer: P5 }],
  }
  const page = await open({ ...max4With(plus5), questions: { filaments: 2, presets: 1 } })
  page.answer = ({ method, url }) => (method === 'GET' ? [200, { questions: lists[url.split('/').at(-1)!] }] : undefined)
  await press('Review')
  const [shop, shipped, petg] = [...document.querySelectorAll('[role="dialog"] [role="group"]')].map((g) => g.parentElement!.parentElement!)
  expect(shop.textContent).toContain('Nozzle max250 °C265 °C')
  expect(petg.textContent).toContain('Nozzle245 °C250 °C')
  // Nothing is picked for the operator, and there can't be two edits of one of Valve Oil's filaments.
  expect(button(document, 'Save')!.disabled).toBe(true)
  expect(button(shipped, 'Keep both')).toBeUndefined()
  await press('Keep both', shop)
  const name = shop.querySelector('input')!
  typeInto(name, 'shop petg ')
  expect(shop.textContent).toContain('Another name is needed.')
  expect(button(document, 'Save')!.disabled).toBe(true)
  typeInto(name, 'Shop PETG hot')
  await press('Plus 5', shipped)
  await press('Keep both', petg)
  await press('Save')
  expect(page.sent.filter((s) => s.method === 'POST').map((s) => s.body)).toEqual([
    { answers: [{ id: 'shop', keep: true, name: 'Shop PETG hot' }, { id: 'shipped:QFB99', join: 'theirs' }] },
    { answers: [{ id: 'petg', keep: true }] },
  ])
})

it('offers only to keep both where two items can never be one', async () => {
  // This printer's own filament has the name of the other one's edit.
  const q = { id: 'shipped:QFB99:e@4', mine: filament(250), theirs: filament(250), same: true, join: false, printer: P5 }
  const page = await open({ ...max4With(plus5), questions: { filaments: 1 } })
  page.answer = ({ method }) => (method === 'GET' ? [200, { questions: [q] }] : undefined)
  await press('Review')
  const group = document.querySelector('[role="dialog"] [role="group"]')!
  expect([...group.querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Keep both'])
  expect(page.dialog()!.querySelector<HTMLButtonElement>('.btn-primary')!.disabled).toBe(true)
  await press('Keep both')
  await press('Save')
  expect(page.sent.at(-1)!.body).toEqual({ answers: [{ id: q.id, keep: true, name: 'Shop PETG Plus 5' }] })
})

it('reads the items again and says so when one changed before the answer', async () => {
  const q = (id: string, theirs: number) => ({ id, mine: filament(250), theirs: filament(theirs), same: false, printer: P5 })
  let list = [q('a@1', 265), q('b@1', 270)]
  const page = await open({ ...max4With(plus5), questions: { filaments: 2 } })
  page.answer = ({ method }) => (method === 'GET' ? [200, { questions: list }] : [409, { message: 'These items have changed since. Check them again.' }])
  await press('Review')
  const groups = () => [...document.querySelectorAll<HTMLElement>('[role="dialog"] [role="group"]')]
  for (const group of groups()) await press('Plus 5', group)
  list = [q('a@2', 280), q('b@1', 270)]
  await press('Join 2')
  expect(page.dialog()!.textContent).toContain('These items have changed since. Check them again.')
  expect(page.dialog()!.textContent).toContain('250 °C280 °C')
  // The one that changed waits for another choice, and the other keeps its own.
  page.answer = ({ method }) => (method === 'GET' ? [200, { questions: list }] : undefined)
  await press('Join 1')
  expect(page.sent.at(-1)!.body).toEqual({ answers: [{ id: 'b@1', join: 'theirs' }] })
})

it('says what happened on another printer and opens it', async () => {
  const page = await open(plus5With(max4, smart5), { base: THROUGH_P5, first: max4With(plus5, smart5), hash: '#/tune' })
  const alert = (event: string, printer: string, name: string) => page.say(THROUGH_P5, { type: 'alert', alert: { id: event, printer, name, event, message: `why ${event}`, active: true } })
  act(() => {
    alert('finished', M4, 'Max 4')
    alert('failed', S5, 'Shed')
    alert('paused', S5, 'Shed')
    alert('klipper', S5, 'Shed')
  })
  // The latest, and how many more there are, which open in place.
  const shown = () => [...page.text().matchAll(/why ([a-z]+)/g)].map((m) => m[1])
  expect(shown()).toEqual(['klipper'])
  await press('3 more')
  expect(shown()).toEqual(['klipper', 'paused', 'failed', 'finished'])
  await press('Show less')
  expect(shown()).toEqual(['klipper'])
  await press('3 more')
  await press('Print failed on Shedwhy failed')
  // Its Home, where its alerts close.
  expect(page.went).toEqual([`${ORIGIN}/printer/${S5}/valve-oil/`])
  await press('Print finished on Max 4why finished')
  expect(page.went[1]).toBe(`${ORIGIN}/`)
})

it("leads to the printer's own address when its uninstall takes the way through another printer with it", async () => {
  const page = await startPage(`${THROUGH_P5}/valve-oil/#/updates`, { [ORIGIN]: max4With(plus5), [THROUGH_P5]: plus5With(max4) })
  const { UninstallScreen } = await import('../updates/Uninstall')
  const { uninstall } = await import('../../state/uninstall')
  uninstall.set((s) => ({ ...s, jobId: 'job-1', startedAt: Date.now(), phase: 'running' }))
  render(createElement(UninstallScreen))
  page.peers.startPeers()
  await settle()
  const text = () => document.body.textContent!
  expect(text()).toContain('Uninstalling Valve Oil')
  // Its services are gone, for good or until they restart.
  page.states[THROUGH_P5] = 502
  await settle(4000)
  expect(text()).toContain('Uninstalling Valve Oil')
  act(() => page.change(ORIGIN, { printers: [{ ...plus5, online: false, state: null }] }))
  expect(text()).toContain("Plus 5 isn't answering")
  expect(text()).toContain("Don't turn the printer off. The uninstall goes on by itself, but it can't be followed from here any more.")
  expect(document.querySelector('a')!.getAttribute('href')).toBe('http://192.168.1.51/')
  expect(text()).not.toContain('Uninstalling Valve Oil')
  // One that stopped, with the services back, says so after all.
  act(() => page.change(ORIGIN, { printers: [plus5] }))
  expect(text()).toContain('Uninstalling Valve Oil')
})
