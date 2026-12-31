import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeStorage } from '../state/test-moonraker'

const P5 = '22222222-2222-4222-8222-222222222222'
const OWN = 'http://max4.test:8080/valve-oil/'
const THROUGH = `http://max4.test:8080/printer/${P5}/valve-oil/`

let kept: Record<string, string>
/** Loads the modules on a page at `url`, with `entries` in its storage. */
async function at(url: string, entries: Record<string, string> = {}) {
  vi.resetModules()
  kept = { ...entries }
  // Object.keys(localStorage) lists the browser's keys, as the settings' reset does.
  const storage = Object.create({
    getItem: (key: string) => kept[key] ?? null,
    setItem: (key: string, value: string) => {
      kept[key] = value
      storage[key] = value
    },
    removeItem: (key: string) => {
      delete kept[key]
      delete storage[key]
    },
  }) as Record<string, string>
  Object.assign(storage, kept)
  vi.stubGlobal('location', new URL(url))
  vi.stubGlobal('localStorage', storage)
  vi.stubGlobal('sessionStorage', fakeStorage())
  return import('./page')
}
beforeEach(() => vi.stubEnv('DEV', false))
afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe.each([
  ['at its own address', OWN, 'http://max4.test:8080', 'ws://max4.test:8080'],
  ['through a paired printer', THROUGH, `http://max4.test:8080/printer/${P5}`, `ws://max4.test:8080/printer/${P5}`],
  ['through one over HTTPS', THROUGH.replace('http:', 'https:'), `https://max4.test:8080/printer/${P5}`, `wss://max4.test:8080/printer/${P5}`],
])('a printer %s', (_name, url, http, ws) => {
  it('has Moonraker, its services, files, and cameras there', async () => {
    const page = await at(url)
    const { MoonrakerClient, resolveMoonrakerOrigin } = await import('../moonraker/client')
    const { socketUrl } = await import('./socket-url')
    const client = new MoonrakerClient(resolveMoonrakerOrigin())
    expect(client.wsUrl).toBe(`${ws}/websocket`)
    expect(client.httpBase).toBe(http)
    expect(client.fileUrl('gcodes', 'a b/part.gcode')).toBe(`${http}/server/files/gcodes/a%20b/part.gcode`)
    // The SSH console and the printer screen.
    expect(socketUrl('/vo-ssh-console/ws', client.httpBase, 'a b')).toBe(`${ws}/vo-ssh-console/ws?token=a%20b`)
    expect(socketUrl('/vo-remote-screen/ws', client.httpBase, '')).toBe(`${ws}/vo-remote-screen/ws`)
    expect(page.resolveAddress('/webcam/?action=stream', client.httpBase)).toBe(`${http}/webcam/?action=stream`)
    expect(page.resolveAddress('http://192.168.1.9/cam', client.httpBase)).toBe('http://192.168.1.9/cam')
  })
})

it("keeps what's saved at a printer's own address where it was", async () => {
  const { readLocal, saveLocal } = await at(OWN, { 'vo-home-layout': 'mine', 'vo-theme': 'dark' })
  expect(readLocal('vo-home-layout')).toBe('mine')
  saveLocal('vo-files-view', 'grid')
  expect(kept).toEqual({ 'vo-home-layout': 'mine', 'vo-theme': 'dark', 'vo-files-view': 'grid' })
})

it("keeps another printer's apart from the first one's, except what is the browser's", async () => {
  const { local, readLocal, saveLocal } = await at(THROUGH, { 'vo-home-layout': 'first', 'vo-theme': 'dark', [`${P5}:vo-files-view`]: 'grid' })
  expect(readLocal('vo-home-layout')).toBeNull()
  expect(readLocal('vo-files-view')).toBe('grid')
  expect(readLocal('vo-theme')).toBe('dark')
  saveLocal('vo-home-layout', 'second')
  saveLocal('vo-language', 'fr')
  expect(kept).toEqual({ 'vo-home-layout': 'first', 'vo-theme': 'dark', 'vo-language': 'fr', [`${P5}:vo-files-view`]: 'grid', [`${P5}:vo-home-layout`]: 'second' })
  expect(local.keys().sort()).toEqual(['vo-files-view', 'vo-home-layout', 'vo-language', 'vo-theme'])
  local.removeItem('vo-home-layout')
  expect(kept['vo-home-layout']).toBe('first')
})
