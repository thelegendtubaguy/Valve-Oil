import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => { vi.doUnmock('react'); vi.unstubAllGlobals(); vi.resetModules() })

/** A page at `hash` with the router loaded afresh, and `visit`, which goes to another hash as the browser does. */
async function page(hash: string) {
  vi.resetModules()
  vi.doMock('react', () => ({ useSyncExternalStore: (subscribe: (notify: () => void) => () => void, snapshot: () => unknown) => {
    subscribe(() => {}); return snapshot()
  } }))
  const location = { hash, href: `http://local/${hash}` }
  let onHash = () => {}
  vi.stubGlobal('location', location)
  vi.stubGlobal('window', { addEventListener: (_: string, handler: () => void) => { onHash = handler }, removeEventListener: vi.fn() })
  const history = { state: null as Record<string, number> | null,
    replaceState: vi.fn((state: Record<string, number>) => { history.state = state }), go: vi.fn() }
  vi.stubGlobal('history', history)
  const visit = (hash: string, state: Record<string, number> | null = null) => {
    location.hash = hash; location.href = `http://local/${hash}`; history.state = state; onHash()
    return history.state!
  }
  return { router: await import('./router'), history, visit }
}

it.each(['#/home', '#/filaments'])('guards Home mounted at %s across multi-entry Back', async (entry) => {
  const { router, history, visit } = await page('#/home')
  const interaction = await import('./home-interaction')
  expect(router.useRoute()).toBe('home')
  const home = history.state!
  const files = visit('#/files')
  expect(router.useRoute()).toBe('files')
  // Without a Box the app displays Home at the Filaments URL.
  visit('#/console'); visit(entry)
  const origin = router.useRoute()
  let proceed = () => {}
  interaction.setHomeInteraction(true, (callback) => { proceed = callback; return false })
  visit('#/files', files)
  expect(router.useRoute()).toBe(origin)
  expect(history.go).not.toHaveBeenCalled()
  interaction.cancelHomeNavigation()
  expect(history.go).toHaveBeenCalledExactlyOnceWith(2)
  visit(entry, { __voRouteIndex: home.__voRouteIndex + 3 })
  expect(router.useRoute()).toBe(origin)
  expect(history.go).toHaveBeenCalledTimes(1)
  visit('#/files', files)
  proceed()
  expect(router.useRoute()).toBe('files')
  interaction.setHomeInteraction(false, null)
})

it("keeps the macro editor's route until its leave guard lets the change go, or puts the address back", async () => {
  const { router, history, visit } = await page('#/control/macros/edit/LUBE')
  expect(router.useRoute()).toBe('control')
  let decide: { proceed: () => void; stay: () => void } | null = null
  router.setLeaveGuard((proceed, stay) => { decide = { proceed, stay }; return false })
  // Home too: the guard isn't Home's, which only asks when leaving Home.
  visit('#/home')
  expect(router.useRoute()).toBe('control')
  decide!.stay()
  expect(history.go).toHaveBeenCalledExactlyOnceWith(-1)
  visit('#/files')
  decide!.proceed()
  expect(router.useRoute()).toBe('files')
  router.setLeaveGuard(null)
})

it('opens System → Updates at the address the Updates page had', async () => {
  const { router } = await page('#/updates')
  expect(router.useRoute()).toBe('system')
  expect(router.useSubPath()).toEqual(['updates'])
  expect(router.useOnUpdates()).toBe(true)
})
