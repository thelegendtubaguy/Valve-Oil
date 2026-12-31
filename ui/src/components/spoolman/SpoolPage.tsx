// A spool of the printer's library, opened from its slot or from the Spools page: its weights and deleting it, and for a
// slot starting a new one and choosing another. Nothing here asks for a weight.
import { useRef, useState } from 'react'
import { Disc3, Plus, Trash2 } from 'lucide-react'
import { CancelButton, Dialog, Field, Loading, Notice, confirmDelete } from '../ui'
import { attempt, toast } from '../toast'
import { Spool as SlotIcon } from '../Spool'
import { useBusy } from '../../lib/browser'
import { usePrinterNames } from '../../state/peers'
import { useKlippyReady } from '../../state/printer'
import { qidiBoxSlotLabel, type QidiBoxSlot } from '../../state/box'
import { brandedName, slotTitle } from '../box/filament-choices'
import { t } from '../../i18n'
import { ClearMeasured } from '../tune/ClearMeasured'
import { MeasuredChips } from '../tune/MeasuredChips'
import { useMeasuredHere } from '../tune/use-measured'
import { ChooseSpool } from './SpoolList'
import { Left } from './Left'
import { SpoolIcon } from './SpoolIcon'
import { newSpoolCommand, spoolCount, spoolName, spoolUsed, weightFields, type WeightEntry } from './library'
import { changeSlotSpool, deleteSpool, saveWeights, useOpenSpool, useSlotSpool, useSpoolSlots } from './library-store'
import { loadedOn, spoolNumber, type Spool } from './spoolman'

type Opened = { slot: QidiBoxSlot; spool?: undefined } | { slot?: undefined; spool: Spool }

export function SpoolPage({ slot, spool: picked, onClose }: Opened & { onClose: () => void }) {
  const held = useSlotSpool(slot?.index ?? null)
  const deleting = useRef(false)
  // Deleted elsewhere, it goes back to the list as on the VO screen, also with a weight typed, which nothing can take now.
  const opened = useOpenSpool(picked ?? null, () => {
    if (!deleting.current) toast(t('spoolman.library.deleted'), 'error')
    onClose()
  })
  const slots = useSpoolSlots()
  // A new spool and another one go through Klipper, and the rest only through Moonraker.
  const ready = useKlippyReady()
  // What's typed, and the spool it's for, which stays on the page until it's saved even if the slot loses the spool.
  const [entry, setEntry] = useState<({ spool: Spool } & WeightEntry) | null>(null)
  const [choosing, setChoosing] = useState(false)
  const [busy, whileBusy] = useBusy()
  const nameOf = usePrinterNames()
  const here = useMeasuredHere()
  const now = slot ? held?.spool : opened
  const spool = !entry || now?.id === entry.spool.id ? now : entry.spool
  const fields = spool && weightFields(spool, entry ?? {})
  const filament = spool?.filament.external_id ?? slot?.filamentId

  const type = (typed: WeightEntry) => spool && setEntry((e) => ({ ...e, spool, ...typed }))
  const run = (action: () => Promise<void>) => whileBusy(() => attempt(() => action().then(() => true)))
  const save = async () => {
    const body = fields?.body
    if (!spool || !body || busy) return
    if (await run(() => saveWeights(spool.id, body))) onClose()
  }
  const startNew = async (at: number) => {
    if (await run(() => changeSlotSpool(at, newSpoolCommand(at)))) setEntry(null)
  }
  const remove = async () => {
    if (!spool || !(await confirmDelete(t('spoolman.library.delete_title', { number: spoolNumber(spool, nameOf) }), spoolName(spool)))) return
    deleting.current = true
    if (await run(() => deleteSpool(spool.id))) onClose()
    deleting.current = false
  }

  const name = slot && (slot.name ?? slot.type)
  // The slot's own page says which slot it is in its title.
  const at = slot || !spool ? undefined : slots.get(spool.id)
  const there = picked && loadedOn(picked, nameOf)
  return (
    <Dialog
      open
      onClose={onClose}
      title={slot ? slotTitle(slot) : t('spoolman.library.spool')}
      footer={
        spool && (
          <>
            <button className="btn btn-danger mr-auto" disabled={busy} onClick={remove}>
              <Trash2 size={15} /> {t('common.delete')}
            </button>
            <CancelButton onClick={onClose} />
            <button className="btn btn-primary" disabled={busy || !fields?.body} onClick={save}>
              {t('common.save')}
            </button>
          </>
        )
      }
    >
      {!held && !spool ? (
        <Notice tone="warn">{t('spoolman.library.unavailable')}</Notice>
      ) : spool === undefined ? (
        <Loading />
      ) : (
        <div className="grid gap-4">
          <div className="flex min-w-0 items-center gap-3">
            {spool ? <SpoolIcon spool={spool} size={56} /> : slot && <SlotIcon slot={slot} size={56} label={false} />}
            <div className="min-w-0">
              <div className="flex min-w-0 items-center gap-2">
                <span className="min-w-0 text-[17px] font-bold [overflow-wrap:anywhere]">{spool ? spoolName(spool) : slot && name ? brandedName(slot.vendor, name) : t('box.unknown_filament')}</span>
                {at != null && <span className="pill pill-xs border border-line">{qidiBoxSlotLabel(at)}</span>}
                {there && <span className="pill pill-xs border border-line">{there}</span>}
              </div>
              {spool && <div className="text-ink-3">{[spoolNumber(spool, nameOf), spool.filament.material].filter(Boolean).join(' · ')}</div>}
              <div className="num text-ink-2"><Left spool={spool}>{spoolCount(spool)}</Left>{spool?.remaining_weight != null && ` · ${spoolUsed(spool)}`}</div>
              <div className="mt-1 flex flex-wrap items-center gap-1 empty:hidden">
                <MeasuredChips here={here} filament={filament} missing edit />
                <ClearMeasured here={here} filament={filament} />
              </div>
            </div>
          </div>
          {spool && fields && (
            <form className="grid grid-cols-2 items-start gap-3" onSubmit={(e) => (e.preventDefault(), void save())}>
              <Grams label={t('spoolman.library.starting_weight')} value={fields.start} hint={fields.hints.start} range={{ min: 1, max: fields.mostStart }} bad={fields.startBad} onChange={(start) => type({ start })} />
              <Grams label={t('spoolman.library.left_label')} value={fields.left} hint={fields.hints.left} range={{ min: 0, max: fields.most }} bad={fields.leftBad} onChange={(left) => type({ left })} />
              {/* Enter saves from either field. */}
              <button type="submit" hidden />
            </form>
          )}
          {slot && ready && held && (
            <div className="flex flex-wrap gap-2">
              <button className="btn" disabled={busy} onClick={() => void startNew(slot.index)}>
                <Plus size={15} /> {t('spoolman.new_spool')}
              </button>
              <button className="btn" disabled={busy} onClick={() => setChoosing(true)}>
                <Disc3 size={15} /> {t('spoolman.library.choose')}
              </button>
            </div>
          )}
        </div>
      )}
      {slot && choosing && (
        <ChooseSpool
          slot={slot.index}
          onClose={() => setChoosing(false)}
          onGiven={() => {
            setEntry(null)
            setChoosing(false)
          }}
        />
      )}
    </Dialog>
  )
}

function Grams({ label, value, hint, range, bad, onChange }: { label: string; value: string; hint: string; range: { min: number; max: number }; bad: boolean; onChange: (text: string) => void }) {
  return (
    <Field label={label}>
      <span className="relative">
        <input className="field num pr-8! placeholder:text-ink-3" inputMode="numeric" maxLength={6} autoComplete="off" aria-invalid={bad} value={value} placeholder={hint} onChange={(e) => onChange(e.target.value)} onFocus={(e) => e.target.select()} />
        <span className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-ink-3">g</span>
      </span>
      {bad && <span className="text-[12px] text-bad">{t('spoolman.weight.range', range)}</span>}
    </Field>
  )
}
