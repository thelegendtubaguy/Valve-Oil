import { createContext, useContext, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { Lock, LockOpen } from 'lucide-react'
import { useMedia, useStored } from '../../lib/browser'
import { t } from '../../i18n'

export const CARD_LOCK_KEY = 'vo-card-lock'
export const COARSE_POINTER = '(pointer: coarse)'
export const HOLD_UNLOCK_MS = 2000
export const MOVE_CANCEL_PX = 10

export function shouldLockCards(enabled: boolean, coarsePointer: boolean) {
  return enabled && coarsePointer
}

export function movedBeyondThreshold(start: { x: number; y: number }, current: { x: number; y: number }, threshold = MOVE_CANCEL_PX) {
  return Math.hypot(current.x - start.x, current.y - start.y) > threshold
}

/** Browser-local Card Lock preference, default off. */
export function useCardLockSetting() {
  const [raw, setRaw] = useStored<'0' | '1'>(CARD_LOCK_KEY, '0')
  return [raw === '1', (on: boolean) => setRaw(on ? '1' : '0')] as const
}

const CardLockContext = createContext(false)

/** Enables touch card locking for Home cards inside this subtree when enabled on a coarse-pointer device. */
export function CardLockProvider({ children }: { children: ReactNode }) {
  const [enabled] = useCardLockSetting()
  const coarse = useMedia(COARSE_POINTER)
  return <CardLockContext.Provider value={shouldLockCards(enabled, coarse)}>{children}</CardLockContext.Provider>
}

// Same release-click swallow pattern as HoldButton so lifting a finger right after unlock never clicks controls underneath.
function swallowReleaseClick() {
  const swallow = (e: Event) => {
    e.stopPropagation()
    e.preventDefault()
  }
  const done = () => {
    window.removeEventListener('pointerup', done, true)
    window.removeEventListener('pointercancel', done, true)
    setTimeout(() => window.removeEventListener('click', swallow, true), 0)
  }
  window.addEventListener('click', swallow, true)
  window.addEventListener('pointerup', done, true)
  window.addEventListener('pointercancel', done, true)
}

/**
 * Wraps a Home card with a scroll-safe 3-second hold-to-unlock veil when Card Lock is active on a touchscreen.
 * Renders no wrapper element when inactive, and automatically re-locks when unmounted or toggled off.
 */
export function CardLock({ children }: { children: ReactNode }) {
  const active = useContext(CardLockContext)
  const [unlocked, setUnlocked] = useState(false)
  const [holding, setHolding] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const origin = useRef<{ x: number; y: number; id: number } | null>(null)

  const stop = () => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
    origin.current = null
    setHolding(false)
  }

  useEffect(() => {
    if (!active) {
      stop()
      setUnlocked(false)
    }
    return stop
  }, [active])

  if (!active) return <>{children}</>

  const start = (pointer: boolean, pos?: { x: number; y: number; id: number }) => {
    if (timer.current) return
    origin.current = pos ?? null
    setHolding(true)
    timer.current = setTimeout(() => {
      timer.current = null
      origin.current = null
      setHolding(false)
      if (pointer) swallowReleaseClick()
      setUnlocked(true)
    }, HOLD_UNLOCK_MS)
  }

  const onPointerDown = (e: PointerEvent<HTMLButtonElement>) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return
    start(true, { x: e.clientX, y: e.clientY, id: e.pointerId })
  }

  const onPointerMove = (e: PointerEvent<HTMLButtonElement>) => {
    if (!origin.current || origin.current.id !== e.pointerId) return
    if (movedBeyondThreshold(origin.current, { x: e.clientX, y: e.clientY })) stop()
  }

  const onPointerLeave = (e: PointerEvent<HTMLButtonElement>) => {
    if (e.pointerType === 'mouse') stop()
  }

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) {
      e.preventDefault()
      start(false)
    }
  }

  const onKeyUp = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === ' ' || e.key === 'Enter') stop()
  }

  return (
    <div className={`card-lock-wrap ${unlocked ? 'unlocked' : 'locked'}`}>
      {children}
      {!unlocked ? (
        <button
          type="button"
          className={`card-lock-shield ${holding ? 'holding' : ''}`}
          style={{ ['--hold-ms' as string]: `${HOLD_UNLOCK_MS}ms` }}
          aria-label={t('home.lock.hold_to_unlock')}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={stop}
          onPointerCancel={stop}
          onPointerLeave={onPointerLeave}
          onContextMenu={(e) => e.preventDefault()}
          onKeyDown={onKeyDown}
          onKeyUp={onKeyUp}
        >
          <span className="card-lock-fill" aria-hidden="true" />
          <span className="card-lock-badge">
            <Lock size={22} />
            <span>{t('home.lock.hold_to_unlock')}</span>
          </span>
        </button>
      ) : (
        <button
          type="button"
          className="card-lock-relock"
          title={t('home.lock.relock')}
          aria-label={t('home.lock.relock')}
          onClick={() => setUnlocked(false)}
        >
          <LockOpen size={14} />
        </button>
      )}
    </div>
  )
}
