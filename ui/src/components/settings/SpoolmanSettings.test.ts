// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { act, button, click, render, typeInto } from '../../test/dom'

type Status = { keeps: string; server: string | null; connected: boolean; printer_busy: boolean }
const service = vi.hoisted(() => ({ status: null as unknown as Status, refuse: null as string | null, saved: [] as unknown[] }))
vi.mock('../../state/printer', async () => ({ ...(await import('../../state/test-moonraker')).printerMock, serviceOrigin: () => '' }))
vi.stubGlobal('fetch', async (_url: string, init: { method?: string; body?: string }) => {
  const answer = (status: number, value: unknown) => new Response(JSON.stringify(value), { status })
  if (init.method !== 'POST') return answer(200, service.status)
  const body = JSON.parse(init.body!)
  service.saved.push(body)
  if (service.refuse) return answer(502, { error: service.refuse })
  const { server } = body
  service.status = { ...service.status, keeps: server === null ? 'off' : server === 'printer' ? 'printer' : 'spoolman', server: server === 'printer' ? null : server }
  return answer(200, service.status)
})
const { SpoolmanSettings } = await import('./SpoolmanSettings')

const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))
const open = async (status: Partial<Status> = {}) => {
  service.status = { keeps: 'printer', server: null, connected: false, printer_busy: false, ...status }
  const { container } = render(createElement(SpoolmanSettings, { addonBusy: false }))
  await settle()
  return container
}
const chosen = (el: Element) => ['On the printer', 'Spoolman server', 'Off'].filter((label) => button(el, label)!.getAttribute('aria-pressed') === 'true')
const address = (el: Element) => el.querySelector<HTMLInputElement>('input')

beforeEach(() => void Object.assign(service, { refuse: null, saved: [] }))

it('offers the three places, with an address only for a server, and nothing to save until another is chosen', async () => {
  const el = await open()
  expect(chosen(el)).toEqual(['On the printer'])
  expect(address(el)).toBeNull()
  expect(button(el, 'Save')).toBeUndefined()

  await click(button(el, 'Spoolman server')!)
  expect(button(el, 'Save and connect')!.disabled).toBe(true)
  typeInto(address(el)!, ' http://nas:7912 ')
  await click(button(el, 'Save and connect')!)
  await settle()
  expect(service.saved).toEqual([{ server: 'http://nas:7912', previous: 'printer' }])
  expect(chosen(el)).toEqual(['Spoolman server'])
})

it.each([
  [{ keeps: 'spoolman', server: 'http://nas:7912', connected: true }, 'Off', { server: null, previous: 'http://nas:7912' }],
  [{ keeps: 'off' }, 'On the printer', { server: 'printer', previous: null }],
])('sends the choice and the one it replaces', async (status, label, sent) => {
  const el = await open(status)
  await click(button(el, label)!)
  expect(address(el)).toBeNull()
  await click(button(el, 'Save')!)
  await settle()
  expect(service.saved).toEqual([sent])
  expect(chosen(el)).toEqual([label])
  expect(button(el, 'Save')).toBeUndefined()
})

it('keeps the address and says why when a save is refused', async () => {
  const el = await open()
  await click(button(el, 'Spoolman server')!)
  typeInto(address(el)!, 'http://nas:7912')
  service.refuse = "The printer couldn't reach Spoolman at that address."
  await click(button(el, 'Save and connect')!)
  await settle()
  expect(el.textContent).toContain("The printer couldn't reach Spoolman at that address.")
  expect(address(el)!.value).toBe('http://nas:7912')
})
