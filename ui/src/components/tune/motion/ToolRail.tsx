// Motion's tools with their last values: a column beside the scope on wide screens, a row of chips above it on narrower ones.
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Activity, AudioWaveform, Axis3d, Infinity as BeltIcon, Vibrate, Waves } from 'lucide-react'
import { useObject, usePrinter } from '../../../state/printer'
import type { ShakeTuneResult } from '../shaketune'
import { phaseStatus } from '../phase-correction'
import { MOTION_TOOLS, type MotionPick, type MotionTool } from './motion-tools'
import { needsResult, summary } from './rail-summary'
import { readResult, useResults } from './results'
import { t, type MessageKey } from '../../../i18n'

export const TOOL_ICONS: Record<MotionTool, ReactNode> = {
  live: <Activity size={15} />,
  input_shaper: <AudioWaveform size={15} />,
  belts: <BeltIcon size={15} />,
  vibrations: <Vibrate size={15} />,
  axes_map: <Axis3d size={15} />,
}

export const toolName = (tool: MotionTool) => (tool === 'live' ? t('motion.tool.live') : t(`tune.shaketune.tool.${tool}` as MessageKey))

export function ToolRail({ tool, onSelect, live, running, phase }: { tool: MotionPick; onSelect: (t: MotionPick) => void; live: string; running: { tool: MotionTool; text: string } | null; phase: boolean }) {
  return (
    <nav className="motion-rail" aria-label={t('motion.tools')}>
      <div className="section-label motion-rail-label">{t('motion.title')}</div>
      {MOTION_TOOLS.map((id) => (
        <button key={id} type="button" className={`motion-tool ${tool === id ? 'on' : ''}`} aria-pressed={tool === id} onClick={() => onSelect(id)}>
          <span className="nm">
            {TOOL_ICONS[id]}
            {toolName(id)}
          </span>
          {running?.tool === id ? <span className="vl run">{running.text}</span> : id === 'live' ? <span className="vl">{live}</span> : <ToolValue tool={id} />}
        </button>
      ))}
      {phase && (
        <button type="button" className={`motion-tool ${tool === 'phase' ? 'on' : ''}`} aria-pressed={tool === 'phase'} onClick={() => onSelect('phase')}>
          <span className="nm">
            <Waves size={15} />
            {t('tune.phase.title')}
          </span>
          <PhaseValue />
        </button>
      )}
    </nav>
  )
}

/** The newest result of a tool, read once; none is read while `wanted` is false. */
function useNewest(tool: Exclude<MotionTool, 'live'>, wanted: boolean) {
  const { entries } = useResults(tool)
  const path = wanted ? (entries[0]?.path ?? null) : null
  const [result, setResult] = useState<{ path: string; r: ShakeTuneResult } | null>(null)
  useEffect(() => {
    if (!path) return
    let live = true
    readResult(path).then(
      (r) => live && setResult({ path, r }),
      () => {},
    )
    return () => {
      live = false
    }
  }, [path])
  return path && result?.path === path ? result.r : null
}

function ToolValue({ tool }: { tool: Exclude<MotionTool, 'live'> }) {
  const saved = usePrinter((s) => s.settings.input_shaper) as Record<string, unknown> | undefined
  // What each axis uses now, which a calibration or Use changes without a restart; printer.cfg's on an older module.
  const inUse = (useObject('vo_shaketune') as { shapers?: Record<string, { type?: unknown; freq?: unknown }> }).shapers
  const cfg = useMemo(() => {
    if (!inUse || !Object.keys(inUse).length) return saved
    const out: Record<string, unknown> = {}
    for (const [axis, v] of Object.entries(inUse)) Object.assign(out, { [`shaper_type_${axis}`]: v.type, [`shaper_freq_${axis}`]: v.freq })
    return out
  }, [inUse, saved])
  // A saved shaper is what the input shaper's summary shows, so its result file isn't downloaded for it.
  const r = useNewest(tool, needsResult(tool, cfg))
  const text = summary(tool, r, cfg)
  return <span className="vl">{text ?? '—'}</span>
}

/** Phase correction's state: what a measurement is doing, or whether the correction is on. */
function PhaseValue() {
  const s = phaseStatus(useObject('vo_phase_correction'))
  if (s.active) {
    const step = s.phase === 'analyzing' ? t('tune.phase.phase_analyzing') : t('tune.phase.phase_moving')
    return <span className="vl run">{s.progress ? `${step} · ${s.progress.done}/${s.progress.total}` : step}</span>
  }
  return <span className="vl">{!s.available ? '—' : s.enabled ? t('tune.phase.on') : t('tune.phase.off')}</span>
}
