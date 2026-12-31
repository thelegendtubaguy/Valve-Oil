// Small browser helpers shared across screens: downloads, ids, errors, saved values, media queries, and popups.
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { readLocal, saveLocal } from './page'
export { readLocal, saveLocal } from './page'

/** An error's message, or the thrown value as text. */
export const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** A random v4 UUID. crypto.randomUUID needs a secure context, and the printer is usually reached over plain http. */
export function uuid() {
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 0x0f) | 0x40
  b[8] = (b[8] & 0x3f) | 0x80
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}

/** Saves what's at a URL (a file on the printer, a data URL) under a name. */
export function saveUrl(url: string, name: string) {
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.rel = 'noopener'
  document.body.append(a)
  a.click()
  a.remove()
}

/** Saves a blob as a file. The URL is revoked later, as revoking right after the click can cancel the download. */
export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  saveUrl(url, name)
  setTimeout(() => URL.revokeObjectURL(url), 30000)
}

/** State kept in this browser under `key`, read again when the key changes. */
export function useStored<T extends string>(key: string, initial: T) {
  const read = () => (readLocal(key) as T | null) ?? initial
  const [value, setValue] = useState(read)
  const [shownKey, setShownKey] = useState(key)
  if (shownKey !== key) {
    setShownKey(key)
    setValue(read())
  }
  const set = (v: T) => {
    setValue(v)
    saveLocal(key, v)
  }
  return [value, set] as const
}

/** Whether an action is running, and a wrapper that says so from the call until the action ends, however it ends. */
export function useBusy() {
  const [busy, setBusy] = useState(false)
  const whileBusy = useCallback(async <T,>(run: () => Promise<T>) => {
    setBusy(true)
    try {
      return await run()
    } finally {
      setBusy(false)
    }
  }, [])
  return [busy, whileBusy] as const
}

/** Renders again every `ms` while `on`, for what's worked out from the clock at each render, such as a countdown. */
export function useTicking(on: boolean, ms: number) {
  const [, tick] = useState(0)
  useEffect(() => {
    if (!on) return
    const t = setInterval(() => tick((n) => n + 1), ms)
    return () => clearInterval(t)
  }, [on, ms])
}

/** Whether a CSS media query matches, following changes. */
export function useMedia(query: string) {
  const [match, setMatch] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const m = window.matchMedia(query)
    const on = () => setMatch(m.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [query])
  return match
}

/** Whether the page is 768px or wider, where screens leave their phone layout. */
export const useWide = () => useMedia('(min-width: 768px)')

/** A popup's open state, closed by a press outside `ref` or by Escape. */
export function usePopup<T extends HTMLElement = HTMLDivElement>() {
  const [open, setOpen] = useState(false)
  const ref = useRef<T>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: Event) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('pointerdown', close)
    window.addEventListener('keydown', esc)
    return () => (window.removeEventListener('pointerdown', close), window.removeEventListener('keydown', esc))
  }, [open])
  return { open, setOpen, ref }
}

/**
 * Marks a sideways scroller with `data-more-left` and `data-more-right` while there is more on that side, which fades
 * that edge (styles.css).
 */
export function useScrollEdges(ref: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const mark = () => {
      el.toggleAttribute('data-more-left', el.scrollLeft > 1)
      el.toggleAttribute('data-more-right', el.scrollLeft + el.clientWidth < el.scrollWidth - 1)
    }
    const observer = new ResizeObserver(mark)
    observer.observe(el)
    for (const child of el.children) observer.observe(child)
    el.addEventListener('scroll', mark, { passive: true })
    return () => (observer.disconnect(), el.removeEventListener('scroll', mark))
  }, [ref])
}
