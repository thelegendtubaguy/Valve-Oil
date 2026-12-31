import { record } from './json'
import { session } from './page'

// Reloads open tabs once after a new build is installed: the build writes version.json, which the
// web server serves uncached; check it every 5 minutes while the tab is shown, and whenever it is shown again.
const INTERVAL = 5 * 60 * 1000

export async function check() {
  try {
    const r = await fetch('./version.json', { cache: 'no-store' })
    if (!r.ok) return
    const version = record(await r.json()).version
    if (typeof version === 'string' && version && version !== __APP_VERSION__) {
      const key = `vo-reloaded-${version}`
      if (session.getItem(key)) return
      session.setItem(key, '1')
      location.reload()
    }
  } catch {}
}

export function startUpdateCheck() {
  if (import.meta.env.DEV) return
  setInterval(() => document.hidden || check(), INTERVAL)
  document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && check())
}
