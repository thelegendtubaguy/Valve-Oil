// Whether anyone can see a part of the page, with the tab shown and the element on screen. Live streams, animations
// and background reads stop when nobody can, so a tab left open in the background doesn't keep the printer busy. Also a
// debounced value for searches that filter long lists.
import { useEffect, useState, useSyncExternalStore, type RefObject } from 'react'

function subscribeVisibility(fn: () => void) {
  document.addEventListener('visibilitychange', fn)
  return () => document.removeEventListener('visibilitychange', fn)
}

/** False while the browser tab is hidden (another tab, minimized, a locked phone). */
export function usePageVisible() {
  return useSyncExternalStore(
    subscribeVisibility,
    () => !document.hidden,
    () => true,
  )
}

/**
 * Whether the element is on screen, or within `margin` of it, so what it shows is ready as it scrolls in. True until
 * the browser first says, and where it can't say.
 */
export function useOnScreen(ref: RefObject<Element | null>, margin = '100px') {
  const [on, setOn] = useState(true)
  useEffect(() => {
    const el = ref.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver((entries) => setOn(entries[entries.length - 1].isIntersecting), { rootMargin: margin })
    io.observe(el)
    return () => io.disconnect()
  }, [ref, margin])
  return on
}

/**
 * Stops an image's download. Taking an `<img>` out of the page doesn't, as Chrome keeps a camera's MJPEG stream open
 * until the image is garbage collected. Removing `src` ends it at once without an error event.
 */
export function stopImage(el: HTMLImageElement | null) {
  el?.removeAttribute('src')
}

/** The browser tab is hidden or minimized. */
export const pageHidden = () => typeof document !== 'undefined' && document.hidden

/** Calls `fn` each time the page comes back into view; returns the way to stop. */
export function onPageShown(fn: () => void): () => void {
  if (typeof document === 'undefined') return () => {}
  const listener = () => {
    if (!document.hidden) fn()
  }
  document.addEventListener('visibilitychange', listener)
  return () => document.removeEventListener('visibilitychange', listener)
}

/** `value`, once it has stayed the same for `ms`; an empty value goes through at once. */
export function useDebounced<T>(value: T, ms = 150): T {
  const [settled, setSettled] = useState(value)
  const now = !value
  useEffect(() => {
    if (now) return setSettled(value)
    const timer = setTimeout(() => setSettled(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms, now])
  return now ? value : settled
}
