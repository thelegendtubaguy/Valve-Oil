// The strips about other printers, under the top bar: the offer to pair with one that was found, and items that look the
// same on two.
import { lazy, Suspense, useEffect, useState } from 'react'
import { Layers, Printer } from 'lucide-react'
import { Notice, Strip } from '../ui'
import { attempt } from '../toast'
import { useBusy } from '../../lib/browser'
import { LoadBoundary } from '../../lib/load-recovery'
import { useRoute, useSubPath } from '../../lib/router'
import { createStore, useStore } from '../../lib/store'
import { dismissFound, pair, usePeers } from '../../state/peers'
import { questionCount } from '../../state/peers-model'
import { t } from '../../i18n'
import { printerDetails } from './names'

const SameItemsDialog = lazy(() => import('./SameItemsDialog').then((m) => ({ default: m.SameItemsDialog })))

/** Settings → Paired printers says the same in its own cards. */
export function useOnPrintersPage() {
  const [sub] = useSubPath()
  return useRoute() === 'settings' && sub === 'printers'
}

export function OfferStrip() {
  const peers = usePeers()
  const [busy, whileBusy] = useBusy()
  const here = useOnPrintersPage()
  const found = peers?.found.find((p) => p.offer)
  if (!found || peers?.pairing || here) return null
  return (
    <Strip>
      <Notice tone="tip" icon={<Printer size={16} />}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <div className="min-w-0 flex-[1_1_18rem]">
            <b>{t('printers.offer.title', { name: found.name })}</b> <span className="num text-ink-3">{printerDetails(found)}</span>
            <div className="text-ink-2">{t('printers.offer.body')}</div>
          </div>
          <div className="flex flex-none gap-1.5">
            <button className="btn btn-sm btn-ghost" disabled={busy} onClick={() => void whileBusy(() => attempt(() => dismissFound(found.id)))}>
              {t('printers.not_now')}
            </button>
            <button className="btn btn-sm btn-primary" disabled={busy} onClick={() => void whileBusy(() => attempt(() => pair({ id: found.id })))}>
              {t('printers.pair')}
            </button>
          </div>
        </div>
      </Notice>
    </Strip>
  )
}

// How many questions there were when the strip was closed on this page. A new one brings it back.
const closedAt = createStore(0)

export function SameItemsStrip() {
  const count = questionCount(usePeers())
  const closed = useStore(closedAt, (n) => n)
  const [open, setOpen] = useState(false)
  const here = useOnPrintersPage()
  useEffect(() => {
    if (count < closed) closedAt.set(count)
  }, [count, closed])
  return (
    <>
      {count > closed && !here && (
        <Strip>
          <Notice tone="tip" icon={<Layers size={16} />} action={<ReviewLink onClick={() => setOpen(true)} />} onClose={() => closedAt.set(count)}>
            {t('printers.same.strip')}
          </Notice>
        </Strip>
      )}
      {open && <SameItems onClose={() => setOpen(false)} />}
    </>
  )
}

export function ReviewLink({ onClick }: { onClick: () => void }) {
  return (
    <button className="flex-none border-0 bg-transparent p-0 font-semibold text-accent-ink" onClick={onClick}>
      {t('printers.same.review')}
    </button>
  )
}

/** The list of them, loaded the first time it opens. */
export function SameItems({ onClose }: { onClose: () => void }) {
  return (
    <LoadBoundary quiet>
      <Suspense fallback={null}>
        <SameItemsDialog onClose={onClose} />
      </Suspense>
    </LoadBoundary>
  )
}
