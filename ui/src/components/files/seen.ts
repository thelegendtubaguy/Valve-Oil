import { useCallback, useState } from 'react'

// One observer for every row, rather than one each, as a folder can have thousands.
const seen = new Map<Element, () => void>()
let observer: IntersectionObserver | null = null

function observe(el: Element, onSeen: () => void) {
  if (typeof IntersectionObserver === 'undefined') return onSeen()
  observer ??= new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue
        const fn = seen.get(e.target)
        seen.delete(e.target)
        observer?.unobserve(e.target)
        fn?.()
      }
    },
    { rootMargin: '200px' },
  )
  seen.set(el, onSeen)
  observer.observe(el)
}

function unobserve(el: Element) {
  if (seen.delete(el)) observer?.unobserve(el)
}

/**
 * Whether an element has come within 200 px of the screen yet; stays true once it has. Rows ask Moonraker for a
 * file's metadata only then, so a long list doesn't ask for every file at once.
 */
export function useSeen<T extends Element>(): [(el: T | null) => void, boolean] {
  const [on, setOn] = useState(false)
  const ref = useCallback((el: T | null) => {
    if (!el) return
    observe(el, () => setOn(true))
    return () => unobserve(el)
  }, [])
  return [ref, on]
}
