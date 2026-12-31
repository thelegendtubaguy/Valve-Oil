import { useEffect, useState } from 'react'
import { Clapperboard, Film, ParkingSquare } from 'lucide-react'
import { Choices, Loading } from '../ui'
import { attempt } from '../toast'
import { useConnected } from '../../state/printer'
import { loadTimelapseSettings, postTimelapseSettings, timelapse, useTimelapse } from '../../state/history'
import type { TimelapseSettings } from '../history/logic'
import { Row, SettingsCard, StepperRow, ToggleRow } from './common'
import { useWebcams } from './Cameras'
import { t, type MessageKey } from '../../i18n'
import { TIMELAPSE_ROWS, searchRowProps, timelapseAvailability, type SettingSearchRow } from './search-rows'

// moonraker-timelapse's settings (machine.timelapse.*), as Fluidd's Timelapse settings and render settings show them,
// with Fluidd's labels. Settings the printer's moonraker.conf sets are locked there and shown read-only.

const PARK_POSITIONS = ['front_left', 'front_right', 'center', 'back_left', 'back_right', 'x_only', 'y_only', 'custom']
const parkPositions = () => PARK_POSITIONS.map((value) => ({ value, label: t(`settings.timelapse.park.${value}` as MessageKey) }))

export function TimelapseSettingsSection() {
  const open = useConnected()
  const s = useTimelapse((x) => x.settings) as (TimelapseSettings & Record<string, unknown>) | null
  const [failed, setFailed] = useState(false)
  const cams = useWebcams()

  useEffect(() => {
    if (!open) return
    loadTimelapseSettings()
      .then(() => setFailed(false))
      .catch(() => setFailed(true))
  }, [open])

  if (failed || !s)
    return (
      <SettingsCard title={t('settings.sections.timelapse.label')} icon={<Film size={14} />}>
        {failed ? <div className="text-ink-2">{t('settings.timelapse.read_failed')}</div> : <Loading className="py-4" size={16} />}
      </SettingsCard>
    )

  const has = timelapseAvailability(s)
  const blocked = (k: string) => s.blockedsettings?.includes(k) === true
  const props = (key: string, row: SettingSearchRow) => {
    const setting = searchRowProps(row)
    return { ...setting, sub: blocked(key) ? t('settings.common.managed_by_config') : setting.sub }
  }
  const save = (k: string, v: unknown) =>
    attempt(async () => {
      timelapse.set((cur) => (cur.settings ? { ...cur, settings: { ...cur.settings, [k]: v } } : cur))
      await postTimelapseSettings({ [k]: v })
    })
  const bool = (k: string, row: SettingSearchRow) => (
    <ToggleRow {...props(k, row)} checked={s[k] === true} disabled={blocked(k)} onChange={(v) => save(k, v)} />
  )
  const num = (k: string, row: SettingSearchRow, opts: { step?: number; min?: number; max?: number; digits?: number; unit?: string }) => (
    <StepperRow {...props(k, row)} value={Number(s[k]) || 0} onChange={(v) => save(k, v)} disabled={blocked(k)} step={opts.step ?? 1} min={opts.min ?? 0} max={opts.max} digits={opts.digits ?? 0} unit={opts.unit} />
  )

  if (!has.on)
    return (
      <SettingsCard title={t('settings.sections.timelapse.label')} icon={<Film size={14} />}>
        {bool('enabled', TIMELAPSE_ROWS.enabled)}
      </SettingsCard>
    )

  return (
    <>
      <SettingsCard title={t('settings.sections.timelapse.label')} icon={<Film size={14} />}>
        {bool('enabled', TIMELAPSE_ROWS.enabled)}
        <Row {...props('camera', TIMELAPSE_ROWS.camera)} wide>
          <select className="field" value={String(s.camera ?? '')} disabled={blocked('camera')} onChange={(e) => save('camera', e.target.value)} aria-label={t('home.camera.camera')}>
            {!(cams ?? []).some((c) => c.uid === s.camera) && <option value={String(s.camera ?? '')}>{s.camera ? String(s.camera) : t('settings.timelapse.default_camera')}</option>}
            {(cams ?? []).map((c) => (
              <option key={c.uid ?? c.name} value={c.uid ?? c.name} disabled={!c.enabled}>
                {c.name}
              </option>
            ))}
          </select>
        </Row>
        <Row {...props('mode', TIMELAPSE_ROWS.mode)}>
          <Choices
            value={String(s.mode)}
            disabled={blocked('mode')}
            onChange={(v) => save('mode', v)}
            options={[
              { value: 'layermacro', label: t('settings.timelapse.mode_layermacro') },
              { value: 'hyperlapse', label: t('settings.timelapse.mode_hyperlapse') },
            ]}
          />
        </Row>
        {has.hyperlapse && num('hyperlapse_cycle', TIMELAPSE_ROWS.hyperlapseCycle, { min: 1, unit: 's' })}
        {num('stream_delay_compensation', TIMELAPSE_ROWS.delayCompensation, { step: 0.01, digits: 2, unit: 's' })}
        {bool('gcode_verbose', TIMELAPSE_ROWS.verboseGcode)}
        {bool('parkhead', TIMELAPSE_ROWS.parkHead)}
      </SettingsCard>

      {has.park && (
        <SettingsCard title={t('settings.timelapse.parking')} icon={<ParkingSquare size={14} />}>
          <Row {...props('parkpos', TIMELAPSE_ROWS.parkPosition)}>
            <Choices value={String(s.parkpos)} disabled={blocked('parkpos')} onChange={(v) => save('parkpos', v)} options={parkPositions()} />
          </Row>
          {has.customPark && (
            <>
              {num('park_custom_pos_x', TIMELAPSE_ROWS.parkX, { step: 5, unit: 'mm' })}
              {num('park_custom_pos_y', TIMELAPSE_ROWS.parkY, { step: 5, unit: 'mm' })}
            </>
          )}
          {num('park_custom_pos_dz', TIMELAPSE_ROWS.parkZHop, { step: 0.1, digits: 1, unit: 'mm' })}
          {num('park_travel_speed', TIMELAPSE_ROWS.parkSpeed, { step: 10, min: 1, unit: 'mm/s' })}
          {num('park_time', TIMELAPSE_ROWS.parkTime, { step: 0.1, digits: 1, unit: 's' })}
          {bool('fw_retract', TIMELAPSE_ROWS.fwRetract)}
          {has.manualRetract && (
            <>
              {num('park_retract_distance', TIMELAPSE_ROWS.retractDistance, { step: 0.1, digits: 1, unit: 'mm' })}
              {num('park_retract_speed', TIMELAPSE_ROWS.retractSpeed, { step: 1, min: 1, unit: 'mm/s' })}
              {num('park_extrude_distance', TIMELAPSE_ROWS.extrudeDistance, { step: 0.1, digits: 1, unit: 'mm' })}
              {num('park_extrude_speed', TIMELAPSE_ROWS.extrudeSpeed, { step: 1, min: 1, unit: 'mm/s' })}
            </>
          )}
        </SettingsCard>
      )}

      <SettingsCard title={t('settings.timelapse.render')} icon={<Clapperboard size={14} />}>
        {bool('autorender', TIMELAPSE_ROWS.autorender)}
        {bool('variable_fps', TIMELAPSE_ROWS.variableFps)}
        {has.variableFps ? (
          <>
            {num('targetlength', TIMELAPSE_ROWS.targetLength, { min: 1, unit: 's' })}
            {num('variable_fps_min', TIMELAPSE_ROWS.minFps, { min: 1, unit: 'fps' })}
            {num('variable_fps_max', TIMELAPSE_ROWS.maxFps, { min: 1, unit: 'fps' })}
          </>
        ) : (
          num('output_framerate', TIMELAPSE_ROWS.outputFps, { min: 1, unit: 'fps' })
        )}
        {num('constant_rate_factor', TIMELAPSE_ROWS.crf, { min: 0, max: 51 })}
        {num('duplicatelastframe', TIMELAPSE_ROWS.duplicateFrames, { min: 0 })}
        {bool('previewimage', TIMELAPSE_ROWS.thumbnail)}
        {bool('saveframes', TIMELAPSE_ROWS.saveFrames)}
      </SettingsCard>
    </>
  )
}
