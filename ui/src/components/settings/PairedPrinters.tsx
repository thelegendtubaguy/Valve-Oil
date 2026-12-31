// Settings → Paired printers: the printers paired with this one, those found on the network, and what this one shares.
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link2, Plus, Share2 } from 'lucide-react'
import { CancelButton, confirm, Dialog, Empty, ErrorNotice, Field, Notice, SectionLabel } from '../ui'
import { attempt } from '../toast'
import { PairingButtons, PairingQuestion, pairingTitle, ShareSwitches, usePairingAnswer } from '../printers/Pairing'
import { endedText, usePairingPutAway } from '../printers/PairingHost'
import { printerState } from '../printers/PrinterMenu'
import { kindNames, printerDetails } from '../printers/names'
import { ReviewLink, SameItems } from '../printers/Strips'
import { errorText, useBusy } from '../../lib/browser'
import { answerPairing, checkPeers, pair, unpair, usePeers, usePeersAway } from '../../state/peers'
import { questionCount, SHARE_KINDS, type PairedPrinter, type Peers } from '../../state/peers-model'
import { RetryCard, Row, SettingsCard } from './common'
import { t } from '../../i18n'

const ICON = <Link2 size={14} />

export function PairedPrinterSettings() {
  const peers = usePeers()
  const away = usePeersAway()
  if (!peers) return <RetryCard title={t('settings.sections.printers.label')} icon={ICON} error={away == null ? '' : t('printers.no_answer')} onRetry={() => void checkPeers()} />
  return <Printers peers={peers} />
}

function Printers({ peers }: { peers: Peers }) {
  const [adding, setAdding] = useState(false)
  const [reviewing, setReviewing] = useState(false)
  const [busy, whileBusy] = useBusy()
  const question = usePairingPutAway()
  const answering = usePairingAnswer()
  const { printers, found, notShared } = peers
  const start = (id: string) => void whileBusy(() => attempt(() => pair({ id })))
  const leave = async (id: string, name: string | null) => {
    const ok = await confirm({ title: name == null ? t('printers.settings.unpair_self') : t('printers.settings.unpair_title', { name }), body: t('printers.settings.unpair_body'), confirm: t('printers.unpair'), danger: true })
    if (ok) await whileBusy(() => attempt(() => unpair(id)))
  }
  // Leaving the group is the same as unpairing the only other printer in it.
  const ownNeed = updateText(printers.filter((p) => p.updateNeeded?.printer === peers.id))
  const own = printers.length > 1 || ownNeed

  return (
    <>
      {peers.ended && !peers.pairing && (
        <Notice tone="warn" onClose={() => void attempt(() => answerPairing('cancel'))}>
          {endedText(peers.ended)}
        </Notice>
      )}
      {questionCount(peers) > 0 && (
        <Notice tone="tip" action={<ReviewLink onClick={() => setReviewing(true)} />}>
          {t('printers.same.strip')}
        </Notice>
      )}
      {question && (
        <SettingsCard title={pairingTitle(question)} icon={ICON}>
          <div>
            <PairingQuestion pairing={question} answering={answering} />
            <div className="mt-3 flex justify-end gap-2">
              <PairingButtons pairing={question} answering={answering} />
            </div>
          </div>
        </SettingsCard>
      )}
      <SettingsCard
        title={t('settings.sections.printers.label')}
        icon={ICON}
        aside={
          !peers.pairing && (
            <button className="btn btn-sm" onClick={() => setAdding(true)}>
              <Plus size={13} /> {t('printers.settings.add')}
            </button>
          )
        }
      >
        {own && <PrinterRow name={peers.name} details={t('printers.this_printer')} need={ownNeed} action={printers.length > 1 && <UnpairButton disabled={busy} onClick={() => void leave(peers.id, null)} />} />}
        {printers.map((p) => (
          <PrinterRow
            key={p.id}
            name={p.name}
            details={[printerState(p), printerDetails(p)].filter(Boolean).join(' · ')}
            need={updateText(p.updateNeeded?.printer === p.id ? [p] : [])}
            action={<UnpairButton disabled={busy} onClick={() => void leave(p.id, p.name)} />}
          />
        ))}
        {!printers.length && !found.length && <Empty>{t('printers.settings.none')}</Empty>}
        {found.length > 0 && (
          <div className="py-3 first:pt-0 last:pb-0">
            {printers.length > 0 && <SectionLabel>{t('printers.settings.found')}</SectionLabel>}
            <div className="grid grid-cols-1 divide-y divide-line">
              {found.map((p) => (
                <PrinterRow
                  key={p.id}
                  name={p.name}
                  details={printerDetails(p)}
                  action={
                    !peers.pairing && (
                      <button className="btn btn-sm" disabled={busy} onClick={() => start(p.id)}>
                        {t('printers.pair')}
                      </button>
                    )
                  }
                />
              ))}
            </div>
          </div>
        )}
      </SettingsCard>
      {/* From when there's a printer to share with, so they can be set before pairing. */}
      {(printers.length > 0 || found.length > 0 || peers.pairing) && (
        <SettingsCard title={t('printers.pairing.share')} icon={<Share2 size={14} />}>
          <div>
            <ShareSwitches peers={peers} />
          </div>
          {notShared.map((item) => (
            <div key={`${item.kind} ${item.name}`} className="py-3 last:pb-0">
              <Notice tone="warn">
                {t('printers.settings.not_shared', { name: item.name })} {item.reason === 'full' ? t('printers.settings.full') : item.reason}
              </Notice>
            </div>
          ))}
        </SettingsCard>
      )}
      {adding && <AddDialog onClose={() => setAdding(false)} />}
      {reviewing && <SameItems onClose={() => setReviewing(false)} />}
    </>
  )
}

/** What an older printer can't share yet, by what it's called in the switches. */
function updateText(older: PairedPrinter[]): string | null {
  const kinds = SHARE_KINDS.filter((kind) => older.some((p) => p.updateNeeded?.kinds.includes(kind)))
  return kinds.length ? t('printers.settings.update_needed', { kinds: kindNames(kinds) }) : null
}

function PrinterRow({ name, details, need, action }: { name: string; details: string; need?: string | null; action: ReactNode }) {
  return (
    <Row
      title={<span className="[overflow-wrap:anywhere]">{name}</span>}
      sub={
        <>
          <span className="num">{details}</span>
          {need && <span className="block text-warn">{need}</span>}
        </>
      }
      beside
    >
      {action || undefined}
    </Row>
  )
}

function UnpairButton({ disabled, onClick }: { disabled: boolean; onClick: () => void }) {
  return (
    <button className="btn btn-sm" disabled={disabled} onClick={onClick}>
      {t('printers.unpair')}
    </button>
  )
}

/** Pairs with a printer that the network's announcements don't reach. */
function AddDialog({ onClose }: { onClose: () => void }) {
  const [address, setAddress] = useState('')
  const [error, setError] = useState('')
  const [busy, whileBusy] = useBusy()
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (busy || !address.trim()) return
    setError('')
    try {
      await whileBusy(() => pair({ address: address.trim() }))
      onClose()
    } catch (e) {
      setError(errorText(e))
    }
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('printers.settings.add')}
      footer={
        <>
          <CancelButton onClick={onClose} />
          <button type="submit" form="vo-add-printer" className="btn btn-primary" disabled={busy || !address.trim()}>
            {t('printers.pair')}
          </button>
        </>
      }
    >
      <form id="vo-add-printer" className="grid grid-cols-1 gap-3" onSubmit={(e) => void submit(e)} noValidate>
        <ErrorNotice error={error} onClose={() => setError('')} />
        <Field label={t('printers.settings.address')} className="grid-cols-1 gap-1.5">
          {/* i18n-ignore: an example address */}
          <input className="field" autoFocus value={address} onChange={(e) => setAddress(e.target.value)} placeholder="192.168.1.20" inputMode="url" spellCheck={false} autoCapitalize="off" autoComplete="off" />
        </Field>
      </form>
    </Dialog>
  )
}
