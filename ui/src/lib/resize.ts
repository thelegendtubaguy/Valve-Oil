import { useEffect, useRef, useState, type DependencyList } from 'react'

/**
 * Calls `onSize` with the element and its content box whenever the element changes size. `now` also calls it at once,
 * with no box, rather than waiting for the first report; `deps` observe again, for an element that comes and goes.
 */
export function useResize<T extends Element>(onSize: (el: T, box: DOMRectReadOnly | null) => void, deps: DependencyList = [], now = false) {
  const ref = useRef<T>(null)
  const latest = useRef(onSize)
  latest.current = onSize
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(([e]) => latest.current(el, e.contentRect))
    ro.observe(el)
    if (now) latest.current(el, null)
    return () => ro.disconnect()
    // The caller's deps say when to observe again. onSize is read through latest, and now applies to each observing.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  return ref
}

/** An element's width, following resizes; 600 until measured. `now` measures it at once rather than at the first resize report. */
export function useWidth<T extends HTMLElement>(now = true) {
  const [width, setWidth] = useState(600)
  const ref = useResize<T>((el) => setWidth(el.clientWidth || 600), [now], now)
  return [ref, width] as const
}
