import { afterEach, expect, it, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { createElement } from 'react'
import { LoadBoundary, startLoadRecovery } from './load-recovery'

function page(installed: string) {
  const events = new EventTarget()
  const reload = vi.fn()
  const session = new Map<string, string>()
  vi.stubGlobal('__APP_VERSION__', '26.12.06.1')
  vi.stubGlobal('window', events)
  vi.stubGlobal('location', { reload })
  vi.stubGlobal('sessionStorage', { getItem: (k: string) => session.get(k) ?? null, setItem: (k: string, v: string) => session.set(k, v) })
  const fetch = vi.fn(async () => new Response(JSON.stringify({ version: installed })))
  vi.stubGlobal('fetch', fetch)
  startLoadRecovery()
  const failLoad = async () => {
    events.dispatchEvent(new Event('vite:preloadError', { cancelable: true }))
    await vi.waitFor(() => expect(fetch).toHaveBeenCalled())
    await new Promise((resolve) => setTimeout(resolve, 0))
  }
  return { reload, fetch, failLoad }
}

afterEach(() => vi.unstubAllGlobals())

it('reloads onto a build installed under the tab when a screen fails to load', async () => {
  const { reload, failLoad } = page('26.12.10.1')
  await failLoad()
  expect(reload).toHaveBeenCalledTimes(1)
  // Once per new build, so a build that can't load either doesn't reload the tab in a loop.
  await failLoad()
  expect(reload).toHaveBeenCalledTimes(1)
})

it('leaves the tab as it is when the build is the one it runs', async () => {
  const { reload, fetch, failLoad } = page('26.12.06.1')
  await failLoad()
  expect(fetch).toHaveBeenCalledWith('./version.json', { cache: 'no-store' })
  expect(reload).not.toHaveBeenCalled()
})

it('shows a screen that failed with a button to reload, and nothing for a quiet one', () => {
  expect(LoadBoundary.getDerivedStateFromError()).toEqual({ failed: true })
  const failed = (quiet?: boolean) => {
    const boundary = new LoadBoundary({ children: 'screen', quiet })
    boundary.state = { failed: true }
    return boundary.render()
  }
  const shown = renderToStaticMarkup(createElement('div', null, failed()))
  expect(shown).toContain('role="alert"')
  expect(shown).toContain('Reload')
  expect(failed(true)).toBeNull()
  expect(new LoadBoundary({ children: 'screen' }).render()).toBe('screen')
})
