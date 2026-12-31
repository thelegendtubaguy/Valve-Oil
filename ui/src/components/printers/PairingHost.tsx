// The question about pairing with another printer, wherever the operator is on either one's page, and how it ended.
import { lazy, Suspense, useEffect, useRef } from 'react'
import { toast } from '../toast'
import { LoadBoundary } from '../../lib/load-recovery'
import { createStore, useStore } from '../../lib/store'
import { usePeers } from '../../state/peers'
import type { Peers } from '../../state/peers-model'
import { t, type MessageKey } from '../../i18n'
import { useOnPrintersPage } from './Strips'

const PairingDialog = lazy(() => import('./Pairing').then((m) => ({ default: m.PairingDialog })))

const key = (pairing: Peers['pairing']) => pairing && `${pairing.side} ${pairing.printer.id}`

/** The question that was closed without an answer. Settings → Paired printers shows it from then on. */
const put = createStore<string | null>(null)
export const usePairingPutAway = () => {
  const pairing = usePeers()?.pairing ?? null
  return useStore(put, (k) => k) === key(pairing) ? pairing : null
}

/** Why pairing ended without the two being paired. */
export function endedText({ reason, printer }: NonNullable<Peers['ended']>): string {
  return t(`printers.ended.${reason ?? 'other'}` as MessageKey, { name: printer })
}

export function PairingHost() {
  const peers = usePeers()
  const here = useOnPrintersPage()
  const pairing = peers?.pairing ?? null
  const away = usePairingPutAway()
  const asked = useRef<string | null>(null)

  useEffect(() => {
    if (!peers) return
    const id = peers.pairing?.printer.id ?? null
    const before = asked.current
    asked.current = id
    if (id || !before) return
    put.set(null)
    const paired = peers.printers.find((p) => p.id === before)
    if (paired) toast(t('printers.pairing.paired', { name: paired.name }))
    // Settings says it until it's closed there.
    else if (peers.ended && !here) toast(endedText(peers.ended), 'error')
  }, [peers, here])

  if (!pairing || away) return null
  return (
    <LoadBoundary quiet>
      <Suspense fallback={null}>
        <PairingDialog pairing={pairing} onClose={() => put.set(key(pairing))} />
      </Suspense>
    </LoadBoundary>
  )
}
