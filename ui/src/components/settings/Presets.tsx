import { useState } from 'react'
import { ArrowDown, ArrowUp, Pencil, Plus, Thermometer, Trash2 } from 'lucide-react'
import { confirm, Dialog, DialogActions, Empty, ErrorNotice, Field } from '../ui'
import { attempt } from '../toast'
import { errorText, useBusy, uuid } from '../../lib/browser'
import { prettyName } from '../../lib/format'
import { strings } from '../../lib/json'
import { usePrinter } from '../../state/printer'
import { AUX_FAN, changePresets, mergePreset, presetIndex, PresetRemoved, usePresets, type PresetValue, type TemperaturePreset } from '../../state/presets'
import { presetHeaterMax } from '../../state/preset-gcode'
import { SettingsCard } from './common'
import { t } from '../../i18n'

type Target = { key: string; type: PresetValue['type'] }

/** A heater's or fan's name as people know it: Nozzle, Bed, Chamber, Box 1 heater, Auxiliary fan. */
export function targetLabel(key: string) {
  if (key === 'extruder') return t('common.nozzle')
  if (key === 'heater_bed') return t('common.bed')
  if (key === AUX_FAN) return t('settings.presets.aux_fan')
  const box = /^heater_box(\d+)$/.exec(key)
  return box ? t('settings.presets.box_heater', { n: box[1] }) : prettyName(key)
}

/** A preset value's unit: a fan speed is in percent, every other target in °C. */
export const targetUnit = (type: PresetValue['type']) => (type === 'fan_speed' ? '%' : '°C')

/** Whether a ticked target's value can be sent: a fan speed from 0 to 100%, a heater's above 0 and up to `max`, any other target above 0. */
const validValue = (v: PresetValue, max: number) => (v.type === 'fan_speed' ? v.value >= 0 && v.value <= 100 : v.value > 0 && (v.type !== 'heater' || v.value <= max))

/**
 * What a preset can set: the printer's heaters, then its temperature fans, then the auxiliary fan's speed. Keyed by
 * the short name, as Fluidd keys preset values ("extruder", "chamber", "heater_box1").
 */
function useTargets(): Target[] {
  const keys = usePrinter((s) => {
    // Klipper's heaters object lists them in config order; without it, the heater objects the printer reports.
    const available = s.status.heaters?.available_heaters
    const heaters = Array.isArray(available) ? strings(available) : Object.keys(s.status).filter((k) => k === 'extruder' || k === 'heater_bed' || k.startsWith('heater_generic '))
    const aux = `fan_generic ${AUX_FAN}` in s.status ? [`fan_generic ${AUX_FAN}`] : []
    return [...heaters, ...Object.keys(s.status).filter((k) => k.startsWith('temperature_fan ')), ...aux]
  })
  return keys.map((k) => ({
    key: k.split(' ').pop()!,
    type: k.startsWith('temperature_fan ') ? 'fan' : k.startsWith('fan_generic ') ? 'fan_speed' : 'heater',
  }))
}

export function PresetSettings() {
  const [presets] = usePresets()
  const targets = useTargets()
  const [editing, setEditing] = useState<TemperaturePreset | null>(null)
  const change = (next: (held: TemperaturePreset[]) => TemperaturePreset[]) => attempt(() => changePresets(next))

  const add = () => {
    const values: TemperaturePreset['values'] = {}
    // A fan speed starts unticked, so a new preset doesn't turn the fan off unless it's asked to.
    for (const t of targets) values[t.key] = { value: 0, type: t.type, active: t.type !== 'fan_speed' }
    setEditing({ id: -1, name: '', values })
  }
  const move = (p: TemperaturePreset, by: number) =>
    change((held) => {
      const i = presetIndex(held, p)
      const next = held.toSpliced(i, 1)
      next.splice(Math.max(0, i + by), 0, held[i])
      return next
    })
  const remove = async (p: TemperaturePreset) => {
    if (await confirm({ title: t('common.remove_named', { name: p.name }), body: t('settings.presets.remove_confirm', { name: p.name }), confirm: t('common.remove'), danger: true })) await change((held) => held.toSpliced(presetIndex(held, p), 1))
  }

  return (
    <SettingsCard
      title={t('settings.sections.presets.label')}
      icon={<Thermometer size={14} />}
      aside={
        <button className="btn btn-sm" onClick={add}>
          <Plus size={13} /> {t('settings.presets.add')}
        </button>
      }
    >
      {presets.length === 0 ? (
        <Empty>{t('settings.presets.empty')}</Empty>
      ) : (
        presets.map((p, i) => {
          const active = Object.entries(p.values).filter(([, v]) => v.active)
          return (
            <div key={String(p.id)} className="flex flex-wrap items-center gap-x-3 gap-y-2 py-3 first:pt-0 last:pb-0">
              <div className="min-w-[180px] flex-1">
                <div className="font-semibold">{p.name}</div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {active.length === 0 && !p.gcode && <span className="text-[12.5px] text-ink-3">{t('settings.presets.sets_nothing')}</span>}
                  {active.map(([k, v]) => (
                    <span key={k} className="chip num">
                      {targetLabel(k)} <b className="text-ink">{v.value}{v.type === 'fan_speed' ? '%' : '°'}</b>
                    </span>
                  ))}
                  {p.gcode?.trim() && <span className="chip code">G-code</span>}
                </div>
              </div>
              <div className="ml-auto flex gap-0.5">
                <button className="iconbtn" disabled={i === 0} onClick={() => void move(p, -1)} aria-label={t('settings.presets.move_up_named', { name: p.name })} title={t('settings.presets.move_up')}>
                  <ArrowUp size={16} />
                </button>
                <button className="iconbtn" disabled={i === presets.length - 1} onClick={() => void move(p, 1)} aria-label={t('settings.presets.move_down_named', { name: p.name })} title={t('settings.presets.move_down')}>
                  <ArrowDown size={16} />
                </button>
                <button className="iconbtn" onClick={() => setEditing(p)} aria-label={t('common.edit_named', { name: p.name })} title={t('settings.presets.edit')}>
                  <Pencil size={16} />
                </button>
                <button className="iconbtn" onClick={() => remove(p)} aria-label={t('common.remove_named', { name: p.name })} title={t('settings.presets.remove')}>
                  <Trash2 size={16} />
                </button>
              </div>
            </div>
          )
        })
      )}
      {editing && (
        <PresetDialog
          preset={editing}
          targets={targets}
          onClose={() => setEditing(null)}
        />
      )}
    </SettingsCard>
  )
}

function PresetDialog({ preset, targets, onClose }: { preset: TemperaturePreset; targets: Target[]; onClose: () => void }) {
  // Heaters added since the preset was made start off, so editing it doesn't change what it sets.
  const [p, setP] = useState<TemperaturePreset>(() => {
    const values = { ...preset.values }
    for (const t of targets) values[t.key] ??= { value: 0, type: t.type, active: false }
    return { ...preset, values }
  })
  // One that was removed meanwhile can be added again as it was typed.
  const [adding, setAdding] = useState(preset.id === -1)
  const [error, setError] = useState('')
  const [busy, whileBusy] = useBusy()
  const settings = usePrinter((s) => s.settings)
  const setValue = (key: string, v: Partial<PresetValue>) => setP((x) => ({ ...x, values: { ...x.values, [key]: { ...x.values[key], ...v } } }))
  const shown = [...targets.map((t) => t.key), ...Object.keys(p.values).filter((k) => !targets.some((t) => t.key === k))]
  const max = (key: string) => presetHeaterMax(settings, key)
  const invalid = !p.name.trim() || shown.some((k) => p.values[k].active && !validValue(p.values[k], max(k)))
  const save = () =>
    whileBusy(async () => {
      const edited = { ...p, name: p.name === preset.name ? p.name : p.name.trim(), gcode: p.gcode?.trim() ? p.gcode : undefined }
      try {
        await changePresets((held) => {
          if (adding) return [...held, { ...edited, id: uuid() }]
          const i = presetIndex(held, preset)
          return held.with(i, mergePreset(held[i], preset, edited))
        })
        onClose()
      } catch (e) {
        setError(errorText(e))
        if (e instanceof PresetRemoved) setAdding(true)
      }
    })

  return (
    <Dialog
      open
      onClose={onClose}
      title={adding ? t('settings.presets.add') : t('settings.presets.edit')}
      footer={
        <DialogActions onCancel={onClose} onConfirm={() => void save()} disabled={invalid || busy} label={adding ? t('common.add') : t('common.save')} />
      }
    >
      <div className="grid grid-cols-1 gap-4">
        <ErrorNotice error={error} onClose={() => setError('')} />
        <Field label={t('settings.presets.name')} className="grid-cols-1 gap-1.5">
          {/* i18n-ignore: the placeholder is a material's name */}
          <input className="field" value={p.name} autoFocus={preset.id === -1} placeholder="PLA" onChange={(e) => setP((x) => ({ ...x, name: e.target.value }))} />
        </Field>
        <div className="grid grid-cols-1 gap-1.5">
          <span className="lbl">{t('settings.presets.targets')}</span>
          <div className="grid grid-cols-1 divide-y divide-line rounded-[10px] px-3 shadow-[inset_0_0_0_1px_var(--line)]">
            {shown.map((key) => {
              const v = p.values[key]
              const tooHot = v.active && v.type === 'heater' && v.value > max(key)
              return (
                <div key={key} className="flex flex-wrap items-center gap-3 py-2">
                  <label className="flex min-w-0 flex-1 items-center gap-2.5">
                    <input type="checkbox" className="h-4 w-4 flex-none accent-[var(--accent)]" checked={v.active} onChange={(e) => setValue(key, { active: e.target.checked })} />
                    <span className="min-w-0 font-medium break-words">{targetLabel(key)}</span>
                    {!targets.some((x) => x.key === key) && <span className="text-[12px] text-ink-3">{t('settings.presets.not_on_printer')}</span>}
                  </label>
                  <div className="relative w-[120px] flex-none">
                    <input
                      className="field num pr-9 text-right"
                      inputMode="decimal"
                      aria-label={t(v.type === 'fan_speed' ? 'settings.presets.speed_named' : 'settings.presets.target_named', { name: targetLabel(key) })}
                      disabled={!v.active}
                      value={v.value || ''}
                      placeholder="0"
                      onChange={(e) => setValue(key, { value: Number(e.target.value) || 0 })}
                    />
                    <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] font-semibold text-ink-3">{targetUnit(v.type)}</span>
                  </div>
                  {tooHot && <span className="basis-full text-right text-[12px] text-bad">{t('settings.presets.at_most', { max: max(key) })}</span>}
                </div>
              )
            })}
          </div>
        </div>
        <Field label={t('settings.presets.gcode')} className="grid-cols-1 gap-1.5">
          <textarea className="field code min-h-[70px]" rows={3} spellCheck={false} value={p.gcode ?? ''} onChange={(e) => setP((x) => ({ ...x, gcode: e.target.value }))} />
        </Field>
      </div>
    </Dialog>
  )
}
