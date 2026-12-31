import { useState, type ReactNode } from 'react'
import { CircleCheck, CircleX, Download, ExternalLink, LoaderCircle, Package, Paperclip } from 'lucide-react'
import { Dialog, Notice } from '../ui'
import { CardRow } from './CardRow'
import { downloadSupportBundle, openSupportIssue, useValveOil } from '../../state/valve-oil'
import { t } from '../../i18n'
import { tr } from '../../i18n/rich'

function Step({ n, icon, children }: { n: number; icon?: ReactNode; children: ReactNode }) {
  return (
    <li className="flex items-start gap-3">
      <span className="grid h-6 w-6 flex-none place-items-center rounded-full bg-[var(--hover)] text-[12.5px] font-semibold">{icon ?? n}</span>
      <div className="min-w-0 flex-1 pt-0.5">{children}</div>
    </li>
  )
}

/** Downloads the support bundle on its own. */
export function DownloadBundleButton() {
  const pending = useValveOil().supportPending
  return (
    <button className="btn btn-sm max-w-full whitespace-normal" disabled={pending} onClick={() => void downloadSupportBundle()}>
      {pending ? <LoaderCircle size={13} className="spin flex-none" /> : <Package size={13} className="flex-none" />}
      {t('updates.report.download')}
    </button>
  )
}

/**
 * Open an issue: a dialog that has the support bundle downloaded before the issue opens, and says to attach it. Reports
 * kept coming in without it when the issue opened first and the download landed behind it.
 */
export function OpenIssueButton({ disabled, className = 'btn btn-sm' }: { disabled?: boolean; className?: string }) {
  const s = useValveOil()
  const [open, setOpen] = useState(false)
  // The bundle was asked for in this dialog, which Open the issue waits for. A failed download doesn't hold the issue
  // back, since the bundle may be what's broken.
  const [asked, setAsked] = useState(false)

  const download = () => {
    setAsked(true)
    void downloadSupportBundle()
  }

  const name = s.supportBundleName
  const saved = asked && !s.supportPending && !s.supportError && name !== ''
  return (
    <>
      <button className={className} disabled={disabled} onClick={() => (setAsked(false), setOpen(true))}>
        <ExternalLink size={13} />
        {t('updates.card.open_issue')}
      </button>

      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={t('updates.report.title')}
        footer={
          <button
            className="btn btn-primary"
            disabled={!asked || s.supportPending}
            onClick={() => {
              openSupportIssue()
              setOpen(false)
            }}
          >
            <ExternalLink size={14} />
            {t('updates.report.open')}
          </button>
        }
      >
        <div className="grid grid-cols-1 gap-4">
          <Notice tone="warn" icon={<Paperclip size={16} />}>
            <span className="font-medium">{t('updates.report.needed')}</span>
          </Notice>
          <ol className="m-0 grid list-none gap-3.5 p-0">
            <Step
              n={1}
              icon={asked && s.supportPending ? <LoaderCircle size={14} className="spin" /> : asked && s.supportError ? <CircleX size={15} className="text-bad" /> : saved ? <CircleCheck size={15} className="text-good" /> : undefined}
            >
              <div className="grid grid-cols-1 justify-items-start gap-2">
                <span>
                  {asked && s.supportPending
                    ? t('updates.report.downloading')
                    : asked && s.supportError
                      ? t('updates.card.support_error', { error: s.supportError })
                      : saved
                        ? tr('updates.report.saved', { name: <code className="[overflow-wrap:anywhere]">{name}</code> })
                        : t('updates.report.download_step')}
                </span>
                {!saved && (
                  <button className="btn btn-sm" disabled={s.supportPending} onClick={download}>
                    <Download size={13} />
                    {asked && s.supportError ? t('common.try_again') : t('updates.report.download')}
                  </button>
                )}
              </div>
            </Step>
            <Step n={2}>{t('updates.report.open_step')}</Step>
            <Step n={3}>
              <span className="font-semibold">{tr('updates.report.attach', {}, { b: (c) => <b>{c}</b> })}</span>
              <span className="mt-0.5 block text-[12.5px] text-ink-3">{t('updates.report.reminder')}</span>
            </Step>
          </ol>
        </div>
      </Dialog>
    </>
  )
}

/** Report a problem, on System → Updates after an update that failed: the support bundle on its own, or an issue with it attached. */
export function ReportRow() {
  return (
    <CardRow
      title={t('updates.report.title')}
      action={
        <div className="flex flex-wrap justify-end gap-2">
          <DownloadBundleButton />
          <OpenIssueButton />
        </div>
      }
      note={<SupportError />}
    />
  )
}

/** Why the support bundle didn't download, when it was asked for outside the dialog. */
function SupportError() {
  const error = useValveOil().supportError
  return error ? <span className="text-warn">{t('updates.card.support_error', { error })}</span> : null
}
