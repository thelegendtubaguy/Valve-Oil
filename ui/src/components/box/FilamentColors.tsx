// A filament's colors, for a spool of one or of several: a chip for each, and the swatches set the picked one. With more
// than one, whether they run side by side or blend along the filament. Used by a slot's filament dialog, the blank tag
// question, and the spool tag writer, which leaves the last out since a tag can't hold it.
import { useState } from 'react'
import { Plus, X } from 'lucide-react'
import type { FilamentLook } from '../../qidi/qidi-box'
import { Choices } from '../ui'
import { ColorSwatches } from './FilamentPicker'
import { colorLabel, lookBackground, SLOT_COLORS_MAX, TAG_COLORS_MAX, type InUseColor } from './filament-choices'
import { t } from '../../i18n'

export function FilamentColors({ look, onChange, inUse, tag, cols, size, disabled }: { look: FilamentLook; onChange: (look: FilamentLook) => void; inUse: InUseColor[]; tag?: boolean; cols?: number; size?: number; disabled?: boolean }) {
  const { colors, gradient } = look
  const [chosen, setPicked] = useState(0)
  const picked = Math.min(chosen, Math.max(0, colors.length - 1))
  const setColors = (colors: string[]) => onChange({ colors, gradient: gradient && colors.length > 1 })
  const setColor = (c: string) => setColors(colors.length ? colors.map((x, i) => (i === picked ? c.toUpperCase() : x)) : [c.toUpperCase()])
  return (
    <div className="grid gap-3">
      <div className="grid gap-1.5">
        <span className="section-label">{tag ? t('box.tag.colors') : t('box.look.colors')}</span>
        <div className="flex flex-wrap items-center gap-1.5">
          {colors.map((c, i) => (
            <span key={i} className="relative">
              <button type="button" disabled={disabled} aria-pressed={picked === i} aria-label={t('box.tag.color_n', { n: i + 1 })} title={colorLabel(c)} onClick={() => setPicked(i)} className="h-8 w-8 rounded-full border-0" style={{ background: c, boxShadow: picked === i ? '0 0 0 2px var(--surface), 0 0 0 4px var(--accent)' : 'inset 0 0 0 1px oklch(0 0 0 / .25)' }} />
              {colors.length > 1 && picked === i && (
                <button
                  type="button"
                  disabled={disabled}
                  aria-label={t('box.tag.remove_color', { n: i + 1 })}
                  className="absolute -top-1.5 -right-1.5 grid h-4 w-4 place-items-center rounded-full border-0 bg-surface text-ink-2"
                  style={{ boxShadow: 'var(--shadow-overlay)' }}
                  onClick={() => {
                    setColors(colors.filter((_, j) => j !== i))
                    setPicked(0)
                  }}
                >
                  <X size={10} />
                </button>
              )}
            </span>
          ))}
          {colors.length > 0 && colors.length < (tag ? TAG_COLORS_MAX : SLOT_COLORS_MAX) && (
            <button
              type="button"
              disabled={disabled}
              className="grid h-8 w-8 place-items-center rounded-full border border-dashed border-line-strong bg-transparent text-ink-3"
              aria-label={t('box.tag.add_color')}
              title={t('box.tag.add_color')}
              onClick={() => {
                setColors([...colors, colors[colors.length - 1]])
                setPicked(colors.length)
              }}
            >
              <Plus size={14} />
            </button>
          )}
        </div>
      </div>
      {!tag && colors.length > 1 && (
        <Choices
          value={gradient ? 'gradient' : 'split'}
          onChange={(v) => onChange({ colors, gradient: v === 'gradient' })}
          disabled={disabled}
          options={(['split', 'gradient'] as const).map((value) => ({
            value,
            label: (
              <span className="inline-flex items-center gap-2">
                <i className="h-3.5 w-7 flex-none rounded-full" style={{ background: lookBackground({ colors, gradient: value === 'gradient' }), boxShadow: 'inset 0 0 0 1px rgb(128 128 128 / 0.6)' }} />
                {t(`box.look.${value}`)}
              </span>
            ),
          }))}
        />
      )}
      <ColorSwatches value={colors[picked] ?? null} onChange={setColor} inUse={inUse} cols={cols} size={size} disabled={disabled} />
    </div>
  )
}
