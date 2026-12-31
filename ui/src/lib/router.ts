import { useSyncExternalStore } from 'react'
import { homeLeave, setHomeNavigationCancel } from './home-interaction'

// Hash routes: #/<route>[/<sub>/<path>...]. Each segment is URI-encoded, so file paths with spaces survive.
export type Route = 'home' | 'printers' | 'files' | 'filaments' | 'control' | 'console' | 'tune' | 'history' | 'system' | 'settings'
const ROUTES: Route[] = ['home', 'printers', 'files', 'filaments', 'control', 'console', 'tune', 'history', 'system', 'settings']

function segments(hash = accepted): string[] {
  const path = split(hash)
  // The Updates page became a tab of System.
  return path[0] === 'updates' ? ['system', ...path] : path
}

function split(hash: string): string[] {
  return hash
    .replace(/^#\/?/, '')
    .split('/')
    .filter(Boolean)
    .map((s) => {
      try {
        return decodeURIComponent(s)
      } catch {
        return s
      }
    })
}

function current(hash = accepted): Route {
  const r = segments(hash)[0] as Route
  // The Box page became Home's Box card; its Filaments tab is the filament library.
  if ((r as string) === 'box') return segments(hash)[1] === 'filaments' ? 'filaments' : 'home'
  return ROUTES.includes(r) ? r : 'home'
}

// useSyncExternalStore needs a stable snapshot: the joined hash is compared, and the array is rebuilt only when it
// changes.
let lastHash = ''
let lastSub: string[] = []
function currentSub(): string[] {
  if (accepted !== lastHash) {
    lastHash = accepted
    lastSub = segments().slice(1)
  }
  return lastSub
}

const listeners = new Set<() => void>()
let accepted = typeof location === 'undefined' ? '' : location.hash
let acceptedIndex = 0
const historyKey = '__voRouteIndex'
function entryIndex() {
  const state = history.state && typeof history.state === 'object' ? history.state as Record<string, unknown> : {}
  const stored = state[historyKey]
  const fresh = typeof stored !== 'number' || stored === acceptedIndex && location.hash !== accepted
  const index = fresh ? acceptedIndex + 1 : stored as number
  if (fresh) history.replaceState({ ...state, [historyKey]: index }, '')
  return index
}
// A screen with unsaved changes (the macro editor) decides whether a route change goes ahead: it returns true to let it,
// or false and later calls proceed() to go or stay() to put the address back.
type LeaveGuard = (proceed: () => void, stay: () => void) => boolean
let leaveGuard: LeaveGuard | null = null
export function setLeaveGuard(guard: LeaveGuard | null) {
  leaveGuard = guard
}

function changed() {
  const target = location.hash
  const index = entryIndex()
  const originIndex = acceptedIndex
  const go = () => {
    accepted = target
    acceptedIndex = index
    listeners.forEach((fn) => fn())
  }
  const back = () => history.go(originIndex - index)
  if (target !== accepted && leaveGuard && !leaveGuard(go, back)) return
  if (target !== accepted && current(target) !== 'home') {
    if (!homeLeave(() => { setHomeNavigationCancel(null); go() })) setHomeNavigationCancel(back)
    return
  }
  go()
}
function subscribe(fn: () => void) {
  if (!listeners.size) { accepted = location.hash; acceptedIndex = entryIndex(); window.addEventListener('hashchange', changed) }
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
    if (!listeners.size) window.removeEventListener('hashchange', changed)
  }
}

export function useRoute(): Route {
  return useSyncExternalStore(subscribe, current, current)
}

/** The segments after the route: ['config', 'printer.cfg'] for #/files/config/printer.cfg. */
export function useSubPath(): string[] {
  return useSyncExternalStore(subscribe, currentSub, currentSub)
}

/** Whether System's Updates tab is shown, which works while Moonraker and Klipper restart. */
export function useOnUpdates(): boolean {
  const route = useRoute()
  const sub = useSubPath()
  return route === 'system' && sub[0] === 'updates'
}

export const href = (r: Route, ...sub: string[]) => `#/${[r, ...sub.filter((s) => s !== '').map(encodeURIComponent)].join('/')}`

export function navigate(r: Route, ...sub: string[]) {
  location.hash = href(r, ...sub)
}
