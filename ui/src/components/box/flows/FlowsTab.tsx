// History's Box tab: the distances a load is made of, and what the Box's flows did, each played back
// from its record or from a file someone saved.
import { useRef, useState } from 'react'
import { Cog, Download, FolderOpen } from 'lucide-react'
import { Card, Dialog, Empty, Loading, Notice, Spinner } from '../../ui'
import { attempt, toast } from '../../toast'
import { saveBlob } from '../../../lib/browser'
import { record } from '../../../lib/json'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel } from '../../../qidi/qidi-box'
import { filterFlows, moreFlows, NO_FILTERS, readFlow, refreshFlows, useFlows, type FlowSummary } from '../../../state/box-flows'
import { usePrinter } from '../../../state/printer'
import { t } from '../../../i18n'
import { FlowReplay } from './FlowReplay'
import { FlowRow } from './FlowRow'
import { LoadDistances } from './LoadDistances'
import { kindLabel, resultLabel, slotsLabel } from './labels'
import { FLOW_KINDS, FLOW_RESULTS, flowFileName, parseFlowFile, type FlowRecord } from './record'

/** Larger than any record, so a video picked by mistake isn't read into the page. */
const FILE_MAX = 4_000_000

/** A replay open in the dialog: `saved` is the record to save, and `file` names the file it came from instead. */
type Open = { flow: FlowRecord; saved?: unknown; file?: string }

export function FlowsTab() {
  const loads = useFlows((s) => s.loads)
  const [open, setOpen] = useState<Open | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const opening = useRef(0)

  const openFlow = (summary: FlowSummary) => {
    const turn = ++opening.current
    setProblem(null)
    void attempt(async () => {
      const read = await readFlow(summary.id)
      // Only the last one clicked opens.
      if (turn !== opening.current) return
      if (read) return setOpen(read)
      toast(t('flows.no_replay'), 'error')
      void refreshFlows()
    }, () => t('flows.unavailable'))
  }
  const openFile = async (file: File | undefined) => {
    if (!file) return
    ++opening.current
    const flow = file.size > FILE_MAX ? 'not_a_flow' : parseFlowFile(await file.text().catch(() => ''))
    const why = typeof flow === 'string' ? t(`flows.replay.${flow}`, { name: file.name }) : null
    setProblem(why)
    if (typeof flow !== 'string') setOpen({ flow, file: file.name })
  }

  return (
    <div className="grid grid-cols-1 gap-4">
      <LoadDistances loads={loads} />
      <Card
        title={t('flows.title')}
        icon={<Cog size={14} />}
        aside={
          <button type="button" className="btn btn-sm" onClick={() => input.current?.click()}>
            <FolderOpen size={14} /> {t('flows.open_file')}
          </button>
        }
      >
        {/* iOS greys out a .json file for a picker that asks for one. */}
        <input ref={input} type="file" accept={/iPad|iPhone|iPod/.test(navigator.userAgent) ? undefined : '.json'} hidden onChange={(e) => (void openFile(e.target.files?.[0]), (e.target.value = ''))} />
        {problem && <Notice tone="bad" role="alert" onClose={() => setProblem(null)} className="mb-3">{problem}</Notice>}
        <Filters />
        <List onOpen={openFlow} />
      </Card>
      {open && <ReplayDialog {...open} onClose={() => setOpen(null)} />}
    </div>
  )
}

function Filters() {
  const filters = useFlows((s) => s.filters)
  const loads = useFlows((s) => s.loads)
  const boxes = usePrinter((s) => Number(record(s.status.save_variables?.variables).box_count ?? 0))
  const slots = [...new Set([...Array.from({ length: boxes * 4 }, (_, i) => i), ...loads.map((s) => s.slot), ...(filters.slot == null ? [] : [filters.slot]), QIDI_BOX_EXTERNAL_SLOT])].sort((a, b) => a - b)
  return (
    <div className="mb-2 flex flex-wrap gap-2">
      <Pick label={t('flows.slot_filter')} any={t('flows.all_slots')} value={filters.slot} options={slots} name={qidiBoxSlotLabel} onChange={(slot) => filterFlows({ slot })} />
      <Pick label={t('flows.kind_filter')} any={t('flows.all_kinds')} value={filters.kind} options={FLOW_KINDS} name={kindLabel} onChange={(kind) => filterFlows({ kind })} />
      <Pick label={t('flows.result_filter')} any={t('flows.all_results')} value={filters.result} options={FLOW_RESULTS} name={resultLabel} onChange={(result) => filterFlows({ result })} />
    </div>
  )
}

function Pick<T extends string | number>({ label, any, value, options, name, onChange }: { label: string; any: string; value: T | null; options: readonly T[]; name: (value: T) => string; onChange: (value: T | null) => void }) {
  return (
    <select className="field w-auto!" aria-label={label} value={value ?? ''} onChange={(e) => onChange(options.find((o) => String(o) === e.target.value) ?? null)}>
      <option value="">{any}</option>
      {options.map((o) => (
        <option key={o} value={o}>
          {name(o)}
        </option>
      ))}
    </select>
  )
}

function List({ onOpen }: { onOpen: (flow: FlowSummary) => void }) {
  const flows = useFlows((s) => s.flows)
  const more = useFlows((s) => s.more)
  const failed = useFlows((s) => s.failed)
  const loadingMore = useFlows((s) => s.loadingMore)
  const filtered = useFlows((s) => s.filters !== NO_FILTERS)
  if (!flows) return failed ? <Empty>{t('flows.unavailable')}</Empty> : <Loading />
  return (
    <>
      {failed && <Notice tone="warn" className="mb-2">{t('flows.unavailable')}</Notice>}
      {!flows.length && <Empty>{t(filtered ? 'flows.empty_filtered' : 'flows.empty')}</Empty>}
      {flows.map((flow) => (
        <FlowRow key={flow.seq} flow={flow} onOpen={() => onOpen(flow)} />
      ))}
      {more && (
        <div className="mt-3 flex justify-center">
          <button type="button" className="btn btn-sm" disabled={loadingMore} onClick={() => void attempt(moreFlows, () => t('flows.unavailable'))}>
            {loadingMore && <Spinner size={14} />} {t('flows.more')}
          </button>
        </div>
      )}
    </>
  )
}

function ReplayDialog({ flow, saved, file, onClose }: Open & { onClose: () => void }) {
  const slots = slotsLabel(flow)
  const save = () => saveBlob(new Blob([JSON.stringify(saved)], { type: 'application/json' }), flowFileName(flow, flow.slot == null ? '' : qidiBoxSlotLabel(flow.slot)))
  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={slots ? t('flows.replay.title', { kind: kindLabel(flow.kind), slots }) : kindLabel(flow.kind)}
      footer={
        <>
          <span className="min-w-0 flex-1 text-[12.5px] text-ink-3 [overflow-wrap:anywhere]">{file ? t('flows.replay.file', { name: file }) : t('flows.replay.save_hint')}</span>
          {!file && (
            <button type="button" className="btn btn-sm" onClick={save}>
              <Download size={14} /> {t('flows.replay.save')}
            </button>
          )}
        </>
      }
    >
      <FlowReplay flow={flow} />
    </Dialog>
  )
}
