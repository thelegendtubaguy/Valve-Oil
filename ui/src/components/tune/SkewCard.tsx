import { useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { CancelButton, Card, confirm, Dialog, Field } from '../ui'
import { useObject } from '../../state/printer'
import { send } from '../control/common'
import { t } from '../../i18n'
import { HelpTip } from './HelpTip'
import { chooseSkew, fmtDegrees, LONGEST_NAME, PLANES, readSkewLine, removeSkew, saveSkew, skewPrintNote, type SkewProfile, type SkewStatus } from './skew'

/** One choice of the list, Off or a profile. */
function Choice({ on, name, profile }: { on: boolean; name: string; profile?: SkewProfile }) {
  const remove = async () => {
    if (await confirm({ title: t('common.remove_named', { name }), body: on ? t('tune.skew.remove_chosen') : t('tune.skew.remove_body'), confirm: t('common.remove'), danger: true })) send(removeSkew(name))
  }
  return (
    <div className={`flex min-h-[52px] items-center gap-1 rounded-xl pr-2 ${on ? 'bg-accent-tint shadow-[inset_0_0_0_1.5px_var(--accent)]' : 'well'}`}>
      <button type="button" className="flex min-w-0 flex-1 items-center gap-3 self-stretch border-0 bg-transparent px-3 py-2 text-left" aria-pressed={on} onClick={() => !on && send(chooseSkew(profile ? name : ''))}>
        <span className={`grid h-[18px] w-[18px] flex-none place-items-center rounded-full border-2 ${on ? 'border-accent' : 'border-line-strong'}`}>{on && <i className="h-2 w-2 rounded-full bg-accent" />}</span>
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-0.5">
          <span className={`min-w-0 flex-1 truncate text-[14px] font-semibold ${on ? 'text-accent-ink' : ''}`}>{name}</span>
          {profile && (
            <span className="num flex gap-4 text-[13px] font-semibold max-sm:basis-full">
              {PLANES.map((plane) => <span key={plane}><span className="text-ink-3">{plane.toUpperCase()}</span> {fmtDegrees(profile[plane])}</span>)}
            </span>
          )}
        </span>
      </button>
      {profile?.removable ? (
        <button className="iconbtn" title={t('common.remove_named', { name })} aria-label={t('common.remove_named', { name })} onClick={remove}><Trash2 size={15} /></button>
      ) : (
        <span className="w-[34px] flex-none" />
      )}
    </div>
  )
}

function AddProfile({ onClose }: { onClose: () => void }) {
  const [line, setLine] = useState('')
  const [name, setName] = useState('')
  const [saving, setSaving] = useState(false)
  const read = line.trim() ? readSkewLine(line) : null
  const result = read && 'skew' in read ? read : null
  // Klipper's saved variables can't hold a "%".
  const badName = name.includes('%')
  const save = async () => {
    if (!result) return
    setSaving(true)
    // A refused profile leaves the dialog open with what was pasted.
    if ((await send(saveSkew(name, result.lengths))) !== undefined) onClose()
    else setSaving(false)
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('tune.skew.add_title')}
      footer={
        <>
          <CancelButton onClick={onClose} />
          <button className="btn btn-primary" disabled={!result || !name.trim() || badName || saving} onClick={save}>{t('tune.skew.save')}</button>
        </>
      }
    >
      <div className="grid gap-4">
        <Field label={t('tune.skew.line')}>
          <textarea className="field code min-h-[76px]" rows={3} spellCheck={false} autoCapitalize="off" autoCorrect="off" autoFocus value={line} onChange={(e) => setLine(e.target.value)} />
        </Field>
        {read && 'error' in read && <div role="alert" className="text-[13px] font-semibold text-bad">{read.error}</div>}
        {result && (
          <div className="grid grid-cols-3 gap-2">
            {PLANES.map((plane) => <div key={plane} className="tile"><span className="section-label">{plane.toUpperCase()}</span><span className="v num">{fmtDegrees(result.skew[plane])}</span></div>)}
          </div>
        )}
        <Field label={t('common.name')}>
          <input className="field" maxLength={LONGEST_NAME} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        {badName && <div role="alert" className="text-[13px] font-semibold text-bad">{t('tune.skew.bad_name')}</div>}
      </div>
    </Dialog>
  )
}

/** The skew profiles, saved from a skew test's calculator, and the one prints use (Valve Oil's vo_skew). */
export function SkewCard() {
  const status = useObject('vo_skew') as SkewStatus
  const [adding, setAdding] = useState(false)
  const { profiles = [], profile = '' } = status
  const note = skewPrintNote(status)?.map((sentence) => <span key={sentence}>{sentence}</span>)
  return (
    <div className="max-w-[720px]">
      <Card
        title={t('tune.help.skew.title')}
        help={<HelpTip topic="skew" />}
        aside={profiles.length > 0 && <button className="btn btn-sm btn-primary" onClick={() => setAdding(true)}><Plus size={14} /> {t('tune.skew.add')}</button>}
      >
        {profiles.length ? (
          <>
            <div className="grid gap-2">
              <Choice on={!profile} name={t('common.off')} />
              {profiles.map((p) => <Choice key={p.name} on={p.name === profile} name={p.name} profile={p} />)}
            </div>
            <div className="mt-3 flex flex-wrap gap-x-1 text-[12.5px] text-ink-3">{note ?? t('tune.skew.needs_start')}</div>
          </>
        ) : (
          <div className="grid justify-items-center gap-3 rounded-lg border border-dashed border-line-strong p-6 text-center">
            <span className="max-w-[420px] text-ink-2">{t('tune.skew.empty')}</span>
            <button className="btn btn-primary" onClick={() => setAdding(true)}><Plus size={16} /> {t('tune.skew.add')}</button>
            {note && <span className="flex flex-wrap justify-center gap-x-1 text-[12.5px] text-ink-3">{note}</span>}
          </div>
        )}
      </Card>
      {adding && <AddProfile onClose={() => setAdding(false)} />}
    </div>
  )
}
