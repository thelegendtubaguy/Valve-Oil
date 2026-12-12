// Each axis's level: RMS over the last 0.4 s on a log bar with a falling peak tick, updated on Motion's animation frame.
import { useEffect, useRef } from 'react'
import type { FrameLoop } from './frame-loop'
import type { LiveData } from './live-data'
import { meterPercent } from './scales'
import { locale, t } from '../../../i18n'

const AXES = ['x', 'y', 'z'] as const

export function Meters({ data, loop }: { data: LiveData; loop: FrameLoop }) {
  const rows = useRef<(HTMLDivElement | null)[]>([])
  useEffect(() => {
    let n = 0
    const fmt = new Intl.NumberFormat(locale(), { maximumFractionDigits: 0 })
    // Each row's parts, found once, and what was last written to them, so an unchanged level writes nothing.
    const parts = AXES.map((_, i) => {
      const row = rows.current[i]
      return row ? { bar: row.querySelector('i') as HTMLElement, tick: row.querySelector('b') as HTMLElement, num: row.querySelector('.n') as HTMLElement, width: '', left: '', text: '' } : null
    })
    return loop.add(() => {
      // Every third frame at most; a level that changed since asks for the frame that writes it.
      if (n++ % 3) return AXES.some((a, i) => parts[i] && (parts[i].width !== `${meterPercent(data.rms[a])}%` || parts[i].left !== `${meterPercent(data.rmsPeak[a])}%`))
      AXES.forEach((a, i) => {
        const p = parts[i]
        if (!p) return
        const width = `${meterPercent(data.rms[a])}%`
        const left = `${meterPercent(data.rmsPeak[a])}%`
        const text = fmt.format(data.rms[a])
        if (width !== p.width) p.bar.style.width = p.width = width
        if (left !== p.left) p.tick.style.left = p.left = left
        if (text !== p.text) p.num.textContent = p.text = text
      })
      return false
    })
  }, [data, loop])
  return (
    <div className="grid gap-[9px]">
      {AXES.map((a, i) => (
        <div key={a} className="motion-meter" ref={(el) => void (rows.current[i] = el)}>
          <span className={`k ${a}`}>{a.toUpperCase()}</span>
          <span className="track">
            <i style={{ background: `var(--s${a})`, width: 0 }} />
            <b style={{ left: 0 }} />
          </span>
          <span className="val">
            <span className="n">0</span> <small>{t('motion.live.rms_unit')}</small>
          </span>
        </div>
      ))}
    </div>
  )
}
