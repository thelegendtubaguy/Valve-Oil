// Settings → Network's password card: changes the printer user's (qidi's) password through Valve Oil's status service (POST
// api/password), which checks the current password first. Valve Oil's own work needs no password, so the operator can
// move off QIDI's public default. The passwords stay in this form until it's sent, and are cleared after.
import { useContext, useState, type FormEvent } from 'react'
import { KeyRound } from 'lucide-react'
import { ErrorNotice, Notice, Spinner } from '../ui'
import { statusRequest } from '../../state/valve-oil'
import { errorText } from '../../lib/browser'
import { VoStatusRequestError } from '../../qidi/vo-status'
import { passwordProblem, PASSWORD_MAX, PASSWORD_MIN } from './password-rules'
import { InputRow, Row, SettingsCard, SettingsRowTarget, settingAnchor } from './common'
import { t, type MessageKey } from '../../i18n'
import { PASSWORD_ROWS, type SettingSearchRow } from './search-rows'

export function PasswordSettings() {
  const target = useContext(SettingsRowTarget)
  const [asked, setAsked] = useState(false)
  const open = asked || (Object.values(PASSWORD_ROWS) as SettingSearchRow[]).some(([id]) => id === target)
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const [changed, setChanged] = useState(false)
  const [tried, setTried] = useState(false)

  const problem = passwordProblem(next, confirm)
  // Each rule is said once there's something to say it about: the new password typed, or the form sent.
  const shown = problem && (tried || (problem === 'mismatch' ? confirm !== '' : next !== '')) ? problem : null

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setTried(true)
    setChanged(false)
    setError('')
    if (!current || problem) return
    setWorking(true)
    try {
      await statusRequest('/password', 'POST', undefined, { current, new: next })
      setCurrent('')
      setNext('')
      setConfirm('')
      setTried(false)
      setChanged(true)
    } catch (e) {
      if (e instanceof VoStatusRequestError && e.status === 403) setError(t('settings.password.wrong_current'))
      else if (e instanceof VoStatusRequestError && e.status === 404) setError(t('settings.password.needs_newer'))
      else setError(t('settings.password.failed', { error: errorText(e) }))
    } finally {
      setWorking(false)
    }
  }

  if (!open)
    return (
      <SettingsCard title={t('settings.password.title')} icon={<KeyRound size={14} />}>
        <Row title={t('settings.sections.password.sub')} beside>
          <button type="button" className="btn btn-sm" onClick={() => setAsked(true)}>
            {t('settings.password.change')}
          </button>
        </Row>
      </SettingsCard>
    )
  return (
    <SettingsCard title={t('settings.password.title')} icon={<KeyRound size={14} />} footer={t('settings.password.footer')}>
      <form className="grid grid-cols-1 divide-y divide-line" onSubmit={submit} noValidate>
        <InputRow title={t(PASSWORD_ROWS.current[0])} rowId={settingAnchor(PASSWORD_ROWS.current[0])} type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} aria-invalid={tried && !current} />
        <InputRow title={t(PASSWORD_ROWS.next[0])} rowId={settingAnchor(PASSWORD_ROWS.next[0])} sub={t('settings.password.rules', { min: PASSWORD_MIN })} type="password" autoComplete="new-password" maxLength={PASSWORD_MAX * 2} value={next} onChange={(e) => setNext(e.target.value)} aria-invalid={shown != null && shown !== 'mismatch'} />
        <InputRow title={t(PASSWORD_ROWS.confirm[0])} rowId={settingAnchor(PASSWORD_ROWS.confirm[0])} type="password" autoComplete="new-password" maxLength={PASSWORD_MAX * 2} value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-invalid={shown === 'mismatch'} />
        <div className="grid grid-cols-1 gap-2.5 py-3 last:pb-0">
          {tried && !current && <Notice tone="warn">{t('settings.password.enter_current')}</Notice>}
          {shown && <Notice tone="warn">{t(`settings.password.problem.${shown}` as MessageKey, { min: PASSWORD_MIN, max: PASSWORD_MAX })}</Notice>}
          <ErrorNotice error={error} onClose={() => setError('')} />
          {changed && (
            <Notice tone="good" onClose={() => setChanged(false)}>
              {t('settings.password.changed')}
            </Notice>
          )}
          <div className="flex justify-end">
            <button type="submit" className="btn btn-primary" disabled={working}>
              {working && <Spinner size={13} />} {t('settings.password.change')}
            </button>
          </div>
        </div>
      </form>
    </SettingsCard>
  )
}
