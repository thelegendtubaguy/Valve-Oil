import { useState } from 'react'
import { ArrowLeft, RotateCw } from 'lucide-react'
import { Empty, PageHeader } from '../components/ui'
import { href } from '../lib/router'
import { displayName, fmtSize } from '../lib/format'
import { useFileMeta, useGcodesFile } from '../state/files'
import { usePrinter } from '../state/printer'
import { text } from '../lib/json'
import { isActive } from '../state/job'
import { parentOf } from '../components/files/fs'
import { askAboveBytes, loadGcode, useAutoLoad, usePreviewFile, usePreviewPlate } from '../components/gcode-preview/loader'
import { usePreviewSettings } from '../components/gcode-preview/settings'
import { GcodeViewer } from '../components/gcode-preview/GcodeViewer'
import { LoadState } from '../components/gcode-preview/LoadState'
import { t } from '../i18n'
import '../components/gcode-preview/preview.css'

/** The G-code viewer for one file, at #/files/preview/<path>. */
export function GcodePreview({ path }: { path: string }) {
  const printingFile = usePrinter((s) => (isActive(s.status.print_stats?.state) ? text(s.status.print_stats?.filename) : null))
  const printing = useGcodesFile(printingFile) === path
  // undefined while loading, null when Moonraker doesn't know the file.
  const meta = useFileMeta(path)

  const file = usePreviewFile(path)
  // A file big enough to strain this device's memory waits for a tap, as Home's live preview does above 25 MB.
  const [askedFor, setAskedFor] = useState<string | null>(null)
  const asked = askedFor === path
  const limit = askAboveBytes()
  const big = (meta?.size ?? 0) > limit
  useAutoLoad(path, meta?.size, meta?.modified, !big || asked, asked ? undefined : limit, usePreviewPlate(path, meta))
  const [settings, set] = usePreviewSettings()
  const data = file?.phase === 'ready' ? file.data : null

  // Back to the file's folder.
  const dir = parentOf(path)
  const title = (
    <span className="flex min-w-0 items-center gap-2">
      <a href={dir ? href('files', 'gcodes', ...dir.split('/')) : href('files')} className="iconbtn" aria-label={t('preview.screen.back')} title={t('app.nav.files')}>
        <ArrowLeft size={18} />
      </a>
      <span className="gp-title" title={path}>
        {displayName(path)}
      </span>
    </span>
  )

  let body
  if (meta === null) body = <Empty>{t('preview.screen.no_file', { path })}</Empty>
  else if (data && data.moves.length === 0) body = <Empty>{t('preview.no_moves')}</Empty>
  else if (data) body = <GcodeViewer path={path} meta={meta} data={data} settings={settings} set={set} />
  else
    body = (
      <div className="gp-layout">
        <div className="gp-view">
          <div className="gp-overlay">
            {big && !asked && !file ? (
              <div className="grid justify-items-center gap-3 rounded-xl bg-surface p-4 text-center" style={{ boxShadow: 'var(--shadow-overlay)' }}>
                <span className="text-ink-2">{t('preview.live.file_size', { size: fmtSize(meta!.size!) })}</span>
                <button className="btn btn-sm btn-primary" onClick={() => setAskedFor(path)}>
                  {t('preview.load.load')}
                </button>
              </div>
            ) : (
              <LoadState file={file} size={meta?.size} modified={meta?.modified} />
            )}
          </div>
        </div>
      </div>
    )

  return (
    <div className="gp-page">
      <PageHeader title={title}>
        {printing && <span className="pill tone-accent max-[359px]:hidden">{t('common.printing')}</span>}
        {meta?.size != null && <span className="chip num hidden sm:inline-flex">{fmtSize(meta.size)}</span>}
        {meta?.slicer && <span className="chip hidden sm:inline-flex">{meta.slicer}</span>}
        {data && meta?.size != null && meta.modified != null && (
          <button className="btn btn-sm btn-ghost max-sm:h-8 max-sm:w-8 max-sm:p-0" onClick={() => loadGcode(path, meta.size!, meta.modified!)} aria-label={t('preview.screen.reload')} title={t('preview.screen.reload_title')}>
            <RotateCw size={14} />
            <span className="hidden sm:inline">{t('preview.screen.reload')}</span>
          </button>
        )}
      </PageHeader>
      {body}
    </div>
  )
}
