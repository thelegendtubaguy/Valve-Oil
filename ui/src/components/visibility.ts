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

/** Stops a video's download, which goes on after the `<video>` leaves the page, as an image's does. */
export function stopVideo(el: HTMLVideoElement | null) {
  el?.removeAttribute('src')
  el?.load()
}

/** A ref for an `<img>` showing a stream, which ends the stream when the image leaves the page. */
export const stopOnRemove = (el: HTMLImageElement | null) => () => stopImage(el)
/** The same for a `<video>`. */
export const stopVideoOnRemove = (el: HTMLVideoElement | null) => () => stopVideo(el)

/**
 * Counts the times `live` has turned on, for a stream's address, so a stream that comes back starts on a new
 * connection rather than the browser showing a frame it kept. It changes in the same render as `live`, so the image
 * asks for its stream once.
 */
export function useReconnectKey(live: boolean) {
  const [seen, setSeen] = useState({ live, key: 0 })
  if (seen.live === live) return seen.key
  const next = { live, key: live ? seen.key + 1 : seen.key }
  setSeen(next)
  return next.key
}

function subscribeFocus(fn: () => void) {
  window.addEventListener('focus', fn)
  window.addEventListener('blur', fn)
  return () => {
    window.removeEventListener('focus', fn)
    window.removeEventListener('blur', fn)
  }
}

/** Whether the page has the keyboard's focus, as a camera's "FPS target when not in focus" means it. */
export function useWindowFocused() {
  return useSyncExternalStore(
    subscribeFocus,
    () => document.hasFocus(),
    () => true,
  )
}

/** The browser tab is hidden or minimized. */
export const pageHidden = () => typeof document !== 'undefined' && document.hidden

/** Calls `fn` each time the page comes back into view; returns the way to stop. */
export function onPageShown(fn: () => void): () => void {
  if (typeof document === 'undefined') return () => {}
  return subscribeVisibility(() => {
    if (!document.hidden) fn()
  })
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
