import type { ReactNode } from 'react'
import { Swatches } from '../ui'
import { fmtAgo, fmtWeight } from '../../lib/format'
import { t } from '../../i18n'
import { Left } from './Left'
import { fmtLength, type Spool } from './spoolman'

/** What Spoolman knows of a spool: what's left, its filament, where it is, and when it was used. */
export function SpoolDetails({ spool }: { spool: Spool }) {
  const f = spool.filament
  const color = f.colors?.length ? f.colors : null
  return (
    <>
      {spool.progress != null && (
        <div className="bar mt-3 h-1.5!" role="progressbar" aria-label={t('spoolman.row.remaining')} aria-valuenow={Math.round(spool.progress)} aria-valuemin={0} aria-valuemax={100}>
          <i style={{ width: `${Math.min(100, Math.max(0, spool.progress))}%` }} />
        </div>
      )}
      {/* Two columns only when the card itself is wide, since Home's side columns are narrow on any screen. */}
      <div className="@container mt-2">
        <div className="grid gap-x-[18px] @md:grid-cols-2">
        <Row k={t('spoolman.row.vendor')}>{f.vendor?.name || '—'}</Row>
        <Row k={t('spoolman.row.material')}>{f.material || '—'}</Row>
        <Row k={t('common.filament')}>{f.name || '—'}</Row>
        <Row k={t('spoolman.row.colors')}>
          {color ? <Swatches colors={color.map((c) => c.toUpperCase())} /> : '—'}
        </Row>
        <Row k={t('spoolman.row.remaining')}>
          <Amount value={<Left spool={spool}>{fmtWeight(spool.remaining_weight)}</Left>} of={fmtWeight(spool.initial_weight)} />
          <Amount value={fmtLength(spool.remaining_length)} of={fmtLength(spool.initial_length)} sub />
        </Row>
        <Row k={t('spoolman.row.used')}>
          <Amount value={fmtWeight(spool.used_weight)} of={fmtWeight(spool.initial_weight)} />
          <Amount value={fmtLength(spool.used_length)} of={fmtLength(spool.initial_length)} sub />
        </Row>
        {spool.location && <Row k={t('spoolman.row.location')}>{spool.location}</Row>}
        {spool.lot_nr && <Row k={t('spoolman.row.lot_nr')}>{spool.lot_nr}</Row>}
        <Row k={t('spoolman.row.first_used')}>{spool.first_used ? fmtAgo(spool.first_used / 1000) : t('common.never')}</Row>
        <Row k={t('spoolman.row.last_used')}>{spool.last_used ? fmtAgo(spool.last_used / 1000) : t('common.never')}</Row>
        </div>
      </div>
      {spool.comment && <p className="mt-2 mb-0 text-[12.5px] text-ink-2">{spool.comment}</p>}
    </>
  )
}

function Row({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-3 border-b border-line py-[5px]">
      <span className="text-ink-2">{k}</span>
      <span className="num min-w-0 truncate text-right font-[650]">{children}</span>
    </div>
  )
}

function Amount({ value, of, sub }: { value: ReactNode; of: string; sub?: boolean }) {
  return (
    <span className={sub ? 'block text-[12px] font-medium text-ink-3' : 'block'}>
      {value} <small className="font-medium text-ink-3">/ {of}</small>
    </span>
  )
}
