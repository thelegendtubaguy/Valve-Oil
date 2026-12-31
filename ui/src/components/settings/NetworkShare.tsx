// Settings → Network's share card: the one share Files offers. Saving has the printer open it first, so what's saved worked.
import { useEffect, useState, type FormEvent } from 'react'
import { FolderSync } from 'lucide-react'
import { confirm, ErrorNotice, Segmented, Spinner } from '../ui'
import { attempt, toast } from '../toast'
import { errorText } from '../../lib/browser'
import { readShare, removeShare, saveShare, useShare } from '../../state/share'
import { keepsPassword, SHARE_KINDS, shareBody, type ShareForm, type ShareKind, type ShareSettings } from '../../state/share-model'
import { InputRow, RetryCard, Row, SettingsCard } from './common'
import { t } from '../../i18n'

// Each protocol's name, the same in every language.
const NAMES: Record<ShareKind, string> = { smb: 'SMB', nfs: 'NFS', ftp: 'FTP' }
const FOLDERS: Record<ShareKind, string> = { smb: 'prints', nfs: '/volume1/prints', ftp: '/prints' }

const formOf = (share: ShareSettings | null): ShareForm => ({ kind: share?.kind ?? 'smb', server: share?.server ?? '', folder: share?.folder ?? '', user: share?.user ?? '', password: '' })

export function NetworkShareSettings() {
  const state = useShare()
  const [error, setError] = useState('')
  const load = () => void (setError(''), readShare().catch((e) => setError(errorText(e))))
  useEffect(load, [])
  if (!state) return <RetryCard title={t('settings.sections.share.label')} icon={<FolderSync size={14} />} error={error} onRetry={load} />
  // The form starts over with what's saved.
  return <ShareFormCard key={JSON.stringify(state.share)} saved={state.share} />
}

function ShareFormCard({ saved }: { saved: ShareSettings | null }) {
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(() => formOf(saved))
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const set = (changes: Partial<ShareForm>) => setForm((f) => ({ ...f, ...changes }))
  const signsIn = form.kind !== 'nfs'
  const ready = form.server.trim() !== '' && (form.kind === 'ftp' || form.folder.trim() !== '')

  const close = () => {
    setForm(formOf(saved))
    setError('')
    setOpen(false)
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!ready || working) return
    setWorking(true)
    setError('')
    try {
      await saveShare(shareBody(form, saved))
      toast(t('settings.share.saved'))
      close()
    } catch (e) {
      setError(errorText(e))
    }
    setWorking(false)
  }
  const remove = async () => {
    const ok = await confirm({ title: t('settings.share.remove_title'), body: t('settings.share.remove_body'), confirm: t('common.remove'), danger: true })
    if (ok) await attempt(removeShare)
  }

  if (!open)
    return (
      <SettingsCard title={t('settings.sections.share.label')} icon={<FolderSync size={14} />}>
        <Row title={saved ? `${NAMES[saved.kind]} · ${saved.server}` : t('settings.share.about')} sub={saved ? saved.folder : undefined} beside>
          <button type="button" className="btn btn-sm" onClick={() => setOpen(true)}>
            {saved ? t('common.edit') : t('settings.share.set_up')}
          </button>
        </Row>
      </SettingsCard>
    )
  return (
    <SettingsCard title={t('settings.sections.share.label')} icon={<FolderSync size={14} />}>
      <form className="grid grid-cols-1 divide-y divide-line" onSubmit={submit} noValidate>
        <Row title={t('settings.share.kind')}>
          <Segmented value={form.kind} onChange={(kind) => set({ kind })} label={t('settings.share.kind')} options={SHARE_KINDS.map((kind) => ({ value: kind, label: NAMES[kind] }))} />
        </Row>
        {/* i18n-ignore: an example address */}
        <InputRow title={t('settings.share.server')} value={form.server} onChange={(e) => set({ server: e.target.value })} placeholder="192.168.1.20" spellCheck={false} autoCapitalize="off" autoComplete="off" />
        <InputRow title={t('files.browser.folder')} value={form.folder} onChange={(e) => set({ folder: e.target.value })} placeholder={FOLDERS[form.kind]} spellCheck={false} autoCapitalize="off" autoComplete="off" />
        {signsIn && <InputRow title={t('settings.share.user')} value={form.user} onChange={(e) => set({ user: e.target.value })} spellCheck={false} autoCapitalize="off" autoComplete="off" />}
        {signsIn && <InputRow title={t('settings.share.password')} type="password" value={form.password} onChange={(e) => set({ password: e.target.value })} placeholder={keepsPassword(form, saved) ? '••••••••' : undefined} autoComplete="new-password" />}
        <div className="grid grid-cols-1 gap-2.5 py-3 last:pb-0">
          <ErrorNotice error={error} onClose={() => setError('')} />
          <div className="flex justify-end gap-2">
            {saved && (
              <button type="button" className="btn btn-ghost" onClick={remove} disabled={working}>
                {t('common.remove')}
              </button>
            )}
            <button type="button" className="btn" onClick={close} disabled={working}>
              {t('common.cancel')}
            </button>
            <button type="submit" className="btn btn-primary" disabled={working || !ready}>
              {working && <Spinner size={13} />} {t('common.save')}
            </button>
          </div>
        </div>
      </form>
    </SettingsCard>
  )
}
