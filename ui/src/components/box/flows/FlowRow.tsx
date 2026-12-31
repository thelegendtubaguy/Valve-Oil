// One Box flow in History's list.
import { ChevronRight } from 'lucide-react'
import { displayName, fmtClock, fmtDayTime } from '../../../lib/format'
import { t } from '../../../i18n'
import { kindLabel, mm, resultLabel, resultTone, slotsLabel } from './labels'
import type { FlowSummary } from '../../../state/box-flows'

export function FlowRow({ flow, onOpen }: { flow: FlowSummary; onOpen: () => void }) {
  const about = [flow.filament, flow.print && displayName(flow.print)].filter(Boolean).join(' · ')
  return (
    <button type="button" disabled={!flow.replay} title={flow.replay ? undefined : t('flows.no_replay')} onClick={onOpen} className="flex w-full flex-wrap items-center gap-x-3 gap-y-0.5 border-t border-line px-1 py-2.5 text-left first:border-t-0 enabled:hover:bg-hover">
      <span className="swatch h-3.5! w-3.5!" style={{ background: flow.color ?? 'transparent' }} />
      <span className="min-w-0 flex-1">
        <span className="block font-semibold">
          {kindLabel(flow.kind)} <span className="whitespace-nowrap text-ink-2">{slotsLabel(flow)}</span>
        </span>
        <span className="block truncate text-[12.5px] text-ink-3">{about}</span>
        <span className="num block text-[12.5px] text-ink-3 lg:hidden">{fmtDayTime(flow.start)}</span>
      </span>
      <span className="num hidden w-20 text-right text-ink-2 sm:block">{flow.push != null && t('flows.distance', { mm: mm(flow.push) })}</span>
      <span className="num hidden w-32 text-right text-[12.5px] text-ink-3 lg:block">{fmtDayTime(flow.start)}</span>
      <span className="num hidden w-14 text-right text-ink-2 sm:block">{fmtClock(flow.duration)}</span>
      <span className="flex justify-end sm:w-32">
        <span className={`pill pill-xs tone-${resultTone(flow.result)}`}>{resultLabel(flow.result)}</span>
      </span>
      <ChevronRight size={15} className={`flex-none text-ink-3 ${flow.replay ? '' : 'invisible'}`} />
      {flow.error && (
        <span className="basis-full pl-[26px] text-[12.5px] text-bad">
          {flow.error.message}
        </span>
      )}
    </button>
  )
}
