import { useEffect, useRef, useState } from 'react'

// Quick clicks on a stepper's − and +, taken together. The printer reports a new value about a second after it gets
// one, so a click that stepped from the reported value sent the same value again and was lost. Each click steps from
// the value the last one asked for, the stepper shows it at once, and it goes to the printer once the clicks stop.

/** How long after the last click the value is sent. */
export const STEP_BURST_MS = 400
/** How long a sent value is shown while the printer hasn't reported it, before the stepper shows the printer's again. */
export const STEP_HOLD_MS = 3000

export type StepBurst = {
  /** The value the next click steps from: the one asked for, or the printer's. */
  base: (reported: number) => number
  /** A click asked for `next`. */
  click: (next: number) => void
  /** The printer reported `value`; once it's the one sent, the stepper shows the printer's again. */
  seen: (value: number) => void
  /** Sends a value still waiting, as when the stepper goes away. */
  flush: () => void
  /** Forgets a value not yet sent, as when a typed value replaces it. */
  cancel: () => void
}

export function stepBurst({ send, show, same = (a, b) => a === b, waitMs = STEP_BURST_MS, holdMs = STEP_HOLD_MS }: { send: (v: number) => void; show: (v: number | null) => void; same?: (a: number, b: number) => boolean; waitMs?: number; holdMs?: number }): StepBurst {
  let pending: number | null = null
  let reported: number | null = null
  let wait: ReturnType<typeof setTimeout> | null = null
  let hold: ReturnType<typeof setTimeout> | null = null
  const stop = () => {
    if (wait) clearTimeout(wait)
    if (hold) clearTimeout(hold)
    wait = hold = null
  }
  const release = () => {
    stop()
    pending = null
    show(null)
  }
  const flush = () => {
    if (!wait || pending == null) return
    clearTimeout(wait)
    wait = null
    // Clicked back to where the printer is, so there's nothing to send.
    if (reported != null && same(pending, reported)) return release()
    send(pending)
    hold = setTimeout(release, holdMs)
  }
  return {
    base: (value) => {
      reported = value
      return pending ?? value
    },
    click: (next) => {
      stop()
      pending = next
      show(next)
      wait = setTimeout(flush, waitMs)
    },
    seen: (value) => {
      reported = value
      if (pending != null && !wait && same(value, pending)) release()
    },
    flush,
    cancel: () => {
      if (wait) release()
    },
  }
}

/** A stepper's burst, kept for its life, with the value it shows while one waits. */
export function useStepBurst(value: number, onChange: (v: number) => void, same?: (a: number, b: number) => boolean) {
  const [pending, setPending] = useState<number | null>(null)
  const latest = useRef(onChange)
  latest.current = onChange
  const [burst] = useState(() => stepBurst({ send: (v) => latest.current(v), show: setPending, same }))
  useEffect(() => burst.seen(value), [burst, value])
  // Clicks made just before the stepper goes, as when its dialog closes, still reach the printer.
  useEffect(() => () => burst.flush(), [burst])
  return { burst, shown: pending ?? value }
}

/**
 * Whether a slider shows the printer's new value in place of the one being set. Not during a drag or arrow keys, as when
 * a print changes the part fan while someone drags its slider, so the thumb stays under the finger and the release sends
 * the value it was dragged to.
 */
export const printerValueReplacesDraft = (dragging: boolean, keysPending: boolean) => !dragging && !keysPending
