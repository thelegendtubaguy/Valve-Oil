// The pairing question with the six digits both printers show. Only the asked printer can accept.
import { useState } from 'react'
import { Dialog, ErrorNotice, Spinner } from '../ui'
import { attempt, toast } from '../toast'
import { PendingToggleRow } from '../settings/common'
import { errorText, useBusy } from '../../lib/browser'
import { acceptPairing, answerPairing, isPairing, setShare, usePeers } from '../../state/peers'
import { digitsText, SHARE_KINDS, wholeGroup, type Peers, type ShareKind } from '../../state/peers-model'
import { listAnd } from '../../state/box-model'
import { t } from '../../i18n'
import { kindNames, printerDetails } from './names'

type Pairing = NonNullable<Peers['pairing']>

export const pairingTitle = ({ side, printer }: Pairing) => t(side === 'asked' ? 'printers.pairing.title' : 'printers.pairing.asking', { name: printer.name })

/** Sends the operator's answer, and holds why the last one was refused, for the question to say. */
export function usePairingAnswer() {
  const [error, setError] = useState('')
  const [busy, whileBusy] = useBusy()
  const send = (answer: () => Promise<void>) =>
    void whileBusy(async () => {
      setError('')
      try {
        await answer()
      } catch (e) {
        // The question goes away once no printer asks any more.
        if (isPairing()) setError(errorText(e))
        else toast(errorText(e), 'error')
      }
    })
  return { error, setError, busy, send }
}
type Answering = { pairing: Pairing; answering: ReturnType<typeof usePairingAnswer> }

export function PairingDialog({ pairing, onClose }: { pairing: Pairing; onClose: () => void }) {
  const answering = usePairingAnswer()
  return (
    <Dialog open unprompted onClose={onClose} title={pairingTitle(pairing)} footer={<PairingButtons pairing={pairing} answering={answering} />}>
      <PairingQuestion pairing={pairing} answering={answering} />
    </Dialog>
  )
}

export function PairingQuestion({ pairing, answering: { error, setError } }: Answering) {
  const peers = usePeers()
  if (!peers) return null
  const { side, printer, digits, share } = pairing
  const group = wholeGroup(peers, pairing)
  const many = group.length > 2
  return (
    <div className="grid grid-cols-1 gap-3">
      <ErrorNotice error={error} onClose={() => setError('')} />
      <div className="num text-center text-ink-3">{printerDetails(printer)}</div>
      {digits ? (
        <>
          <div className="num text-center text-[38px] leading-none font-bold tracking-[0.06em] text-accent-ink">{digitsText(digits)}</div>
          <div className="text-center text-ink-2">{t(side === 'asked' ? 'printers.pairing.compare_asked' : 'printers.pairing.compare_asking', { name: printer.name })}</div>
        </>
      ) : (
        <div className="flex items-center justify-center gap-2.5 text-ink-2" role="status">
          <Spinner size={14} /> {t('printers.pairing.waiting', { name: printer.name })}
        </div>
      )}
      <div>
        {many && <>{t('printers.pairing.all', { names: listAnd(group) })} </>}
        {t(many ? 'printers.pairing.control_all' : 'printers.pairing.control')}
      </div>
      {share.length > 0 && <div className="text-ink-2">{t('printers.pairing.shared', { kinds: kindNames(share), place: `${t('app.nav.settings')} → ${t('settings.sections.printers.label')}` })}</div>}
    </div>
  )
}

export function PairingButtons({ pairing, answering: { busy, send } }: Answering) {
  if (pairing.side === 'asking')
    return (
      <button className="btn" disabled={busy} onClick={() => send(() => answerPairing('cancel'))}>
        {t('common.cancel')}
      </button>
    )
  return (
    <>
      <button className="btn" disabled={busy} onClick={() => send(() => answerPairing('decline'))}>
        {t('printers.decline')}
      </button>
      {pairing.digits && (
        <button className="btn btn-primary" disabled={busy} onClick={() => send(() => acceptPairing(pairing.digits))}>
          {t('printers.accept')}
        </button>
      )}
    </>
  )
}

/** What this printer shares. One that can't be shared here, such as spools kept on a Spoolman server, has no switch. */
export function ShareSwitches({ peers }: { peers: Peers }) {
  const [saving, setSaving] = useState<{ kind: ShareKind; on: boolean } | null>(null)
  const change = async (kind: ShareKind, on: boolean) => {
    setSaving({ kind, on })
    await attempt(() => setShare(kind, on))
    setSaving(null)
  }
  return SHARE_KINDS.flatMap((kind) => {
    const on = peers.share[kind]
    const mine = saving?.kind === kind
    return on == null ? [] : [<PendingToggleRow key={kind} title={t(`printers.share.${kind}`)} checked={mine ? saving.on : on} pending={mine} disabled={saving != null} onChange={(v) => void change(kind, v)} />]
  })
}
