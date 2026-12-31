import { useMemo, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUp, ArrowUpToLine, ChevronDown, Gauge, House, Move as MoveIcon, Pipette, Settings2, Snowflake, Wrench } from 'lucide-react'
import { Card, Choices, MenuButton, Segmented, Stepper } from '../ui'
import { ResetButton, NumberInput, Note, jog as jogAxis, send, sendHome, useHomedAxes, useHoming, usePercent, useZOffset } from './common'
import { useJobActive, usePrinting } from '../../state/job'
import { extrudeGcode, gcode, moveGcode, zAdjustGcode, zEnds } from './gcode'
import { FlowLimit, PressureCurve, usePressureCurve } from './PressureCurve'
import { FeedStoppedNotice } from '../box/FeedStoppedNotice'
import { useHasCommand, useKlippyReady, usePrinter, type PrinterState } from '../../state/printer'
import { num } from '../../lib/json'
import { createStore, patcher, useStore } from '../../lib/store'
import { t } from '../../i18n'
import { tr } from '../../i18n/rich'
import { confirmAndSaveConfig } from '../save-config'
import { useUiSetting } from '../settings/fluidd'
import { ToolheadOptions } from '../settings/Toolhead'

// Fluidd's defaults (uiSettings.general): 130 mm/s for X and Y, 10 mm/s for Z, and 10 mm at 5 mm/s for the extruder.
export const XY_SPEED = 130
export const Z_SPEED = 10
export const axisSpeed = (axis: string) => (axis === 'Z' ? Z_SPEED : XY_SPEED)
const STEPS = [0.1, 1, 10, 25, 50, 100]
// A long Z jog with the bed under the nozzle is the easiest crash to make, so Z steps stop at 25 mm.
export const Z_STEP_MAX = 25

/** The sign of the Z move behind the upper Z buttons: Z+ (bed down) unless "Invert Z control" is on, which makes it Z− (bed up). */
export function useZUp(): 1 | -1 {
  return useUiSetting('general.axis.z.inverted')[0] ? -1 : 1
}

// Kept for the session, so switching tabs doesn't reset them.
const prefs = createStore({ step: 10, eLength: 10, eSpeed: 5, gcodeCoords: false })
const usePrefs = () => useStore(prefs, (s) => s)
const setPref = patcher(prefs)

export function useClientMacro() {
  return usePrinter((s) => (s.objects.includes('gcode_macro _CLIENT_LINEAR_MOVE') ? '_CLIENT_LINEAR_MOVE' : null))
}

/** The Extrude and Retract buttons' command, for a length that is negative to retract. */
export function useExtrudeGcode() {
  const clientMacro = useClientMacro()
  const boxRetracts = useHasCommand('VO_RETRACT')
  return (amount: number, rate: number) => extrudeGcode(amount, rate, clientMacro, boxRetracts)
}

/** Whether any stepper is powered. Printers without stepper_enable status count as on. */
export function useSteppersOn() {
  return usePrinter((s) => {
    const st = s.status.stepper_enable?.steppers as Record<string, boolean> | undefined
    return st ? Object.values(st).some(Boolean) : true
  })
}

// ---- toolhead: jog, home, position ----
export function ToolheadCard() {
  const homed = useHomedAxes()
  const homing = useHoming()
  const printing = usePrinting()
  // While a print is paused, homing Z or turning the motors off would lose the position RESUME goes back to.
  const active = useJobActive()
  // Until Klipper has answered on this connection, the card shows its last state and nothing moves.
  const ready = useKlippyReady()
  const steppersOn = useSteppersOn()
  const clientMacro = useClientMacro()
  const { step } = usePrefs()
  const zUp = useZUp()
  const move = (axis: 'X' | 'Y' | 'Z', dir: 1 | -1, Icon: typeof ArrowUp, text: string, label = text, sub?: string) => (
    <Jog label={label} text={text} sub={sub} icon={<Icon size={18} />} disabled={!ready || !homed.includes(axis.toLowerCase())} onClick={() => jogAxis(axis, dir * (axis === 'Z' ? Math.min(step, Z_STEP_MAX) : step), axisSpeed(axis), clientMacro)} />
  )
  // Z+ moves the bed down and Z− moves it up; the buttons say which, whichever way "Invert Z control" puts them.
  const zJog = (dir: 1 | -1, Icon: typeof ArrowUp) =>
    dir > 0
      ? move('Z', 1, Icon, t('control.toolhead.bed_down'), t('control.toolhead.z_up'), 'Z+' /* i18n-ignore: an axis name */)
      : move('Z', -1, Icon, t('control.toolhead.bed_up'), t('control.toolhead.z_down'), 'Z−' /* i18n-ignore: an axis name */)
  const ends = useZEnds()
  const zEnd = (end: ZEnd, Icon: typeof ArrowUp) =>
    end && (
      <button type="button" title={end.title} aria-label={end.title} disabled={end.disabled} onClick={end.go} className="btn jog end">
        <Icon size={15} />
        <span className="ax">Z {end.z}</span>
      </button>
    )
  const home = (label: string, text: string, command: string) => <Jog label={label} text={text} icon={<House size={17} />} home disabled={!ready} onClick={() => sendHome(command)} />
  const missing = 'XYZ'.split('').filter((a) => !homed.includes(a.toLowerCase()))
  const [options, setOptions] = useState(false)
  return (
    <Card
      title={t('settings.sections.toolhead.label')}
      icon={<MoveIcon size={14} />}
      aside={<span className="flex items-center gap-1.5"><span className={`pill ${homing ? 'tone-info' : missing.length ? 'tone-warn' : 'tone-good'}`}>{homing ? t('control.toolhead.homing') : missing.length === 3 ? t('control.toolhead.not_homed') : missing.length ? t('control.toolhead.axes_not_homed', { axes: missing.join('') }) : t('control.toolhead.homed')}</span>
        <button type="button" className="iconbtn h-7 w-7" onClick={() => setOptions(true)} aria-label={t('settings.toolhead.options')} title={t('settings.toolhead.options')}>
          <Settings2 size={15} />
        </button>
      </span>}
    >
      {options && <ToolheadOptions onClose={() => setOptions(false)} />}
      {/* While a print runs the card is only the position. */}
      {!printing && (
        <div className="mb-4 flex flex-wrap items-start gap-x-6 gap-y-4 border-b border-line pb-4">
          <div className="flex max-w-full gap-3">
            <div className="grid flex-none grid-cols-3 gap-1.5 self-center" role="group" aria-label={t('control.toolhead.move_xy')}>
              <span />
              {move('Y', 1, ArrowUp, 'Y+')}
              <span />
              {move('X', -1, ArrowLeft, 'X−')}
              {active ? <span /> : home(`${t('control.toolhead.home_xy')} · XY`, 'XY', 'G28 X Y')}
              {move('X', 1, ArrowRight, 'X+')}
              <span />
              {move('Y', -1, ArrowDown, 'Y−')}
              <span />
            </div>
            <div className="jog-z grid gap-1.5" role="group" aria-label={t('control.toolhead.move_z')}>
              {zEnd(zUp > 0 ? ends.down : ends.up, ArrowUpToLine)}
              {zJog(zUp, ArrowUp)}
              {!active && home(t('control.toolhead.home_z'), 'Z', 'G28 Z')}
              {zJog(zUp === 1 ? -1 : 1, ArrowDown)}
              {zEnd(zUp > 0 ? ends.up : ends.down, ArrowDownToLine)}
            </div>
          </div>
          <div className="@container grid max-w-[420px] min-w-[220px] flex-1 content-start gap-3">
            {/* The six steps in one row, or two rows of three. */}
            <div className="[&>.flex]:grid [&>.flex]:grid-cols-3 @[19rem]:[&>.flex]:grid-cols-6 [&_.choice]:px-0">
              <div className="section-label mb-1.5">{t('control.toolhead.step')}</div>
              <Choices value={step} options={STEPS.map((v) => ({ value: v, label: `${v}` }))} onChange={(v) => setPref({ step: v })} />
              <div className="mt-1.5">
                <Note>{t('control.toolhead.z_note', { max: Z_STEP_MAX })}</Note>
              </div>
            </div>
            {!active && (
              <div>
                <div className="section-label mb-1.5">{t('control.toolhead.home')}</div>
                <div className="flex flex-wrap gap-1.5">
                  <div className="flex gap-1.5">
                    {['X', 'Y', 'Z'].map((a) => (
                      <button key={a} className="btn btn-sm" disabled={!ready} onClick={() => sendHome(`G28 ${a}`)}>
                        {a}
                      </button>
                    ))}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <button className="btn btn-sm btn-primary" disabled={!ready} onClick={() => sendHome('G28')}>
                      <House size={13} /> {t('control.toolhead.home_all')}
                    </button>
                    <button className="btn btn-sm" disabled={!ready || !steppersOn} onClick={() => send('M84')}>
                      {t('control.toolhead.motors_off')}
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
      <Position />
      {!printing && !active && missing.length > 0 && <Note>{t('control.toolhead.home_first')}</Note>}
    </Card>
  )
}

/**
 * "Z all the way up" and "Z all the way down", the ends of the Z strips: the bed up to Z 10, or down to 10 mm short of
 * max Z, in one press. An end is null when the printer reports no max Z with room for it.
 */
export function useZEnds() {
  const zHomed = useHomedAxes().includes('z')
  const printing = usePrinting()
  const ready = useKlippyReady()
  const clientMacro = useClientMacro()
  const { top, bottom } = zEnds(usePrinter((s) => (s.status.toolhead?.axis_maximum as number[] | undefined)?.[2]))
  const end = (z: number | null, up: boolean) =>
    z == null
      ? null
      : {
          z,
          disabled: printing || !ready || !zHomed,
          title: t(up ? 'control.toolhead.z_top' : 'control.toolhead.z_bottom', { z }),
          go: () => send(moveGcode({ Z: z }, Z_SPEED, true, clientMacro)),
        }
  return { up: end(top, true), down: end(bottom, false) }
}

export type ZEnd = ReturnType<typeof useZEnds>['up']

function Jog({ label, text, sub, icon, disabled, onClick, home }: { label: string; text: string; sub?: string; icon: ReactNode; disabled?: boolean; onClick: () => void; home?: boolean }) {
  return (
    <button type="button" title={label} aria-label={label} disabled={disabled} onClick={onClick} className={`btn jog ${home ? 'home' : ''}`}>
      <span className="grid justify-items-center gap-0.5">
        {icon}
        <span className="ax">{text}</span>
        {sub && <span className="ax">({sub})</span>}
      </span>
    </button>
  )
}

/** Live, toolhead, and G-code positions, with a move to an entered position. */
function Position() {
  const live = usePrinter((s) => (s.status.motion_report?.live_position as number[] | undefined) ?? null)
  const toolhead = usePrinter((s) => (s.status.toolhead?.position as number[] | undefined) ?? null)
  const gcodePos = usePrinter((s) => (s.status.gcode_move?.gcode_position as number[] | undefined) ?? null)
  const absolute = usePrinter((s) => s.status.gcode_move?.absolute_coordinates !== false)
  const homed = useHomedAxes()
  const printing = usePrinting()
  const ready = useKlippyReady()
  const clientMacro = useClientMacro()
  const { gcodeCoords } = usePrefs()
  const shown = gcodeCoords ? gcodePos : toolhead
  return (
    <div className="grid grid-cols-1 gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="section-label mr-auto">{t('control.toolhead.position')}</span>
        <div className="flex max-w-full flex-wrap gap-2">
          <Segmented
            label={t('control.toolhead.coordinates')}
            value={gcodeCoords ? 'gcode' : 'toolhead'}
            options={[
              { value: 'toolhead', label: t('control.toolhead.coords_toolhead') },
              { value: 'gcode', label: 'G-code' },
            ]}
            onChange={(v) => setPref({ gcodeCoords: v === 'gcode' })}
          />
          {!printing && (
            <Segmented
              label={t('control.toolhead.positioning')}
              value={absolute ? 'abs' : 'rel'}
              options={[
                { value: 'abs', label: t('control.toolhead.absolute'), disabled: !ready },
                { value: 'rel', label: t('control.toolhead.relative'), disabled: !ready },
              ]}
              onChange={(v) => send(v === 'abs' ? 'G90' : 'G91')}
            />
          )}
        </div>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {['X', 'Y', 'Z'].map((a, i) => (
          <label key={a} className="grid gap-1">
            <span className="lbl flex justify-between gap-1">
              <span>{a}</span>
              <span className="num" title={t('control.toolhead.live_position')}>
                {live ? live[i].toFixed(i === 2 ? 3 : 2) : ''}
              </span>
            </span>
            <NumberInput
              label={t('control.toolhead.move_to', { axis: a })}
              value={shown?.[i] ?? 0}
              digits={i === 2 ? 3 : 2}
              disabled={!homed.includes(a.toLowerCase())}
              readOnly={printing || !ready}
              onCommit={(v) => send(moveGcode({ [a]: v }, axisSpeed(a), true, clientMacro))}
            />
          </label>
        ))}
      </div>
      <Note>{t(printing ? 'control.toolhead.locked_printing' : 'control.toolhead.position_note')}</Note>
    </div>
  )
}

// ---- calibration tools, manual probe, bed screws ----
/** `calibration`: it probes, levels, or sets Z, so it waits for a paused print to end too. */
type Tool = { name: string; label?: string; disabled?: boolean; homeFirst?: boolean; calibration?: boolean } | null

export function useTools(): Tool[] {
  const settings = usePrinter((s) => s.settings)
  const objects = usePrinter((s) => s.objects)
  const probing = usePrinter((s) => s.status.manual_probe?.is_active === true)
  // Looking the macros up lower-cases every object name, so it's done when these change, not on every render.
  return useMemo(() => tools(settings, objects, probing), [settings, objects, probing])
}

export function tools(settings: PrinterState['settings'], objects: string[], probing: boolean): Tool[] {
  const macro = (...names: string[]) => names.map((n) => objects.find((o) => o.toLowerCase() === `gcode_macro ${n.toLowerCase()}`)).find(Boolean)?.slice(12)
  const description = (name: string) => {
    const d = settings[`gcode_macro ${name.toLowerCase()}`]?.description
    return typeof d === 'string' && d && d !== 'G-Code macro' ? d : null
  }
  const tools: Tool[] = []
  const park = macro('PARK_TOOLHEAD', 'TOOLHEAD_PARK', 'G27')
  const clean = macro('CLEAN_NOZZLE', 'NOZZLE_CLEAN', 'WIPE_NOZZLE', 'NOZZLE_WIPE', 'G12')
  if (clean) tools.push({ name: clean.toUpperCase(), label: clean.toLowerCase() === 'g12' ? `G12 (${description(clean) ?? t('control.tools.clean_nozzle')})` : undefined })
  if (park) tools.push({ name: park.toUpperCase(), label: park.toLowerCase() === 'g27' ? `G27 (${description(park) ?? t('control.tools.park_toolhead')})` : undefined, homeFirst: true })
  if (tools.length) tools.push(null)
  const calib = (name: string) => tools.push({ name, homeFirst: true, disabled: probing, calibration: true })
  if (settings.bed_screws) calib('BED_SCREWS_ADJUST')
  if (settings.bed_tilt) calib('BED_TILT_CALIBRATE')
  if (settings.delta_calibrate) calib('DELTA_CALIBRATE')
  calib('MANUAL_PROBE')
  if (settings.probe || settings.bltouch || settings.smart_effector) {
    calib('PROBE_ACCURACY')
    calib('PROBE_CALIBRATE')
  }
  if (settings.quad_gantry_level) calib('QUAD_GANTRY_LEVEL')
  if (settings.screws_tilt_adjust) calib('SCREWS_TILT_CALCULATE')
  if (settings.stepper_z?.position_endstop != null) calib('Z_ENDSTOP_CALIBRATE')
  if (settings.z_tilt) calib('Z_TILT_ADJUST')
  return tools
}

/** The tools a print leaves to use: none while it prints, and no calibration while it's paused. */
export const toolsNow = (tools: Tool[], printing: boolean, active: boolean) => (printing ? [] : tools.filter((tool) => !(active && tool?.calibration)))

/** The tools as menu items. Tools that need the printer homed home it first. */
export function useToolItems() {
  const tools = useTools()
  const homed = usePrinter((s) => s.status.toolhead?.homed_axes === 'xyz')
  const printing = usePrinting()
  const active = useJobActive()
  const ready = useKlippyReady()
  return toolsNow(tools, printing, active).map((tool) => (tool ? { label: <span className="code">{tool.label ?? tool.name}</span>, onSelect: () => send(tool.homeFirst && !homed ? `G28\n${tool.name}` : tool.name), disabled: !ready || tool.disabled } : null))
}

/** The menu in the page header: the printer's calibration commands, as Fluidd's toolhead card offers them, and parking and cleaning. */
export function ToolsMenu() {
  const items = useToolItems()
  // A paused print leaves only parking and cleaning.
  const active = useJobActive()
  if (!items.some(Boolean)) return null
  const label = active ? t('control.tools.title') : t('control.tools.calibrate')
  return (
    <MenuButton
      className="btn btn-sm"
      label={label}
      button={
        <>
          <Wrench size={13} /> {label} <ChevronDown size={13} />
        </>
      }
      items={items}
    />
  )
}

// ---- extruder ----
export function ExtruderCard() {
  // What the card shows, with the temperature only as far as it decides whether the nozzle can extrude.
  const ext = usePrinter((s) => {
    const e = s.status.extruder ?? {}
    const min = (s.settings.extruder?.min_extrude_temp as number | undefined) ?? 170
    const temp = typeof e.temperature === 'number' ? e.temperature : undefined
    return {
      can_extrude: typeof e.can_extrude === 'boolean' ? e.can_extrude : undefined,
      pressure_advance: typeof e.pressure_advance === 'number' ? e.pressure_advance : undefined,
      smooth_time: typeof e.smooth_time === 'number' ? e.smooth_time : undefined,
      hot: temp != null ? temp >= min : undefined,
      temperature: e.can_extrude === true || temp == null ? undefined : Math.round(temp),
    }
  })
  const cfg = usePrinter((s) => s.settings.extruder ?? {})
  const factor = usePrinter((s) => (s.status.gcode_move?.extrude_factor as number | undefined) || 1)
  const direction = usePrinter((s) => Math.sign((s.status.motion_report?.live_extruder_velocity as number | undefined) ?? 0))
  const printing = usePrinting()
  const klippyReady = useKlippyReady()
  const extrude = useExtrudeGcode()
  const { eLength, eSpeed } = usePrefs()
  const [details, setDetails] = useState(false)
  const ready = ext.can_extrude ?? ext.hot === true
  const maxLength = (cfg.max_extrude_only_distance as number | undefined) || 50
  const maxSpeed = (cfg.max_extrude_only_velocity as number | undefined) || 500
  const fil = (cfg.filament_diameter as number | undefined) || 1.75
  const noz = (cfg.nozzle_diameter as number | undefined) || 0.4
  const layer = 0.2
  const length = Math.round(eLength * factor * (fil ** 2 / noz ** 2) * 10) / 10
  const flow = Math.round((Math.PI / 4) * fil ** 2 * eSpeed * 10) / 10
  const maxPrintSpeed = Math.round((flow / (layer * (noz + layer * (Math.PI / 4 - 1)))) * 10) / 10
  const valid = eLength > 0 && eLength <= maxLength && eSpeed > 0 && eSpeed <= maxSpeed
  const hasPa = typeof ext.pressure_advance === 'number'
  const curve = usePressureCurve()
  return (
    <Card
      className="@container"
      title={t('control.extruder.title')}
      icon={<Pipette size={14} />}
      aside={
        !ready ? (
          <span className="pill tone-info">
            <Snowflake size={12} /> {t('control.extruder.cold')}
          </span>
        ) : direction ? (
          <span className={`pill ${direction < 0 ? 'tone-bad' : 'tone-good'}`}>{direction < 0 ? t('control.extruder.retracting') : t('control.extruder.extruding')}</span>
        ) : undefined
      }
    >
      {!printing && (
        <>
          <div className="grid gap-3 @sm:grid-cols-2">
            <Labeled label={t('control.extruder.length')}>
              <Stepper label={t('control.extruder.extrude_length')} value={eLength} onChange={(v) => setPref({ eLength: v })} step={5} min={0.1} max={maxLength} digits={1} unit="mm" />
            </Labeled>
            <Labeled label={t('common.speed')}>
              <Stepper label={t('control.extruder.extrude_speed')} value={eSpeed} onChange={(v) => setPref({ eSpeed: v })} step={1} min={0.1} max={maxSpeed} digits={1} unit="mm/s" />
            </Labeled>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <button className="btn" disabled={!klippyReady || !ready || !valid} onClick={() => send(extrude(-eLength, eSpeed))}>
              <ArrowUp size={14} /> {t('control.extruder.retract')}
            </button>
            <button className="btn btn-primary" disabled={!klippyReady || !ready || !valid} onClick={() => send(extrude(eLength, eSpeed))}>
              <ArrowDown size={14} /> {t('control.extruder.extrude')}
            </button>
          </div>
          <FeedStoppedNotice className="mt-2.5" />
          {!ready && (
            <div className="mt-2">
              <Note tone="info">
                {t('control.extruder.too_cold', { min: num(cfg.min_extrude_temp) ?? '—', temp: ext.temperature ?? '—' })}
              </Note>
            </div>
          )}
          <button type="button" className="mt-3 flex w-full items-center gap-2 wide:max-w-[600px] rounded-lg border-0 bg-inset px-3 py-2 text-left text-[12.5px] text-ink-2" onClick={() => setDetails((d) => !d)} aria-expanded={details}>
            <span className="num min-w-0 flex-1">
              ~ {length} mm @ {flow} mm³/s, {maxPrintSpeed} mm/s
            </span>
            <ChevronDown size={14} className={details ? 'rotate-180' : ''} />
          </button>
          {details && (
            <div className="mt-2 grid gap-1.5 text-[12.5px] text-ink-2">
              <p className="m-0">{tr('control.extruder.detail_setup', { fil, noz }, { b: bold })}</p>
              <p className="m-0">{tr('control.extruder.detail_flow', { speed: eSpeed, flow }, { b: bold })}</p>
              <p className="m-0">{tr('control.extruder.detail_length', { length: eLength, factor: Math.round(factor * 100), extruded: length }, { b: bold })}</p>
              <p className="m-0">{tr('control.extruder.detail_speed', { layer, speed: maxPrintSpeed }, { b: bold })}</p>
            </div>
          )}
        </>
      )}
      {hasPa && (
        <div className={`grid gap-3 @sm:grid-cols-2 ${printing ? '' : 'mt-4 border-t border-line pt-3'}`}>
          <Labeled label={t('control.extruder.pressure_advance')}>
            {curve != null ? (
              <PressureCurve name={curve} disabled={!klippyReady} />
            ) : (
              <Stepper label={t('control.extruder.pressure_advance')} value={ext.pressure_advance ?? 0} step={0.001} min={0} max={2} digits={3} disabled={!klippyReady} onChange={(v) => send(gcode`SET_PRESSURE_ADVANCE ADVANCE=${v}`)} />
            )}
          </Labeled>
          <Labeled label={t('control.extruder.smooth_time')}>
            <Stepper label={t('control.extruder.smooth_time_label')} value={ext.smooth_time ?? 0} step={0.005} min={0} max={0.2} digits={3} unit="s" disabled={!klippyReady} onChange={(v) => send(gcode`SET_PRESSURE_ADVANCE SMOOTH_TIME=${v}`)} />
          </Labeled>
        </div>
      )}
    </Card>
  )
}

const bold = (c: ReactNode) => <b className="text-ink">{c}</b>

function Labeled({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1">
      <span className="section-label">{label}</span>
      {children}
    </div>
  )
}

// ---- Z offset ----
export const Z_STEPS = [0.001, 0.005, 0.01, 0.025, 0.05]

/** Z offset changes, which move the nozzle too once Z is homed, and the save commands the printer has. */
export function useZOffsetControls() {
  const zHomed = useHomedAxes().includes('z')
  return {
    probe: useHasCommand('Z_OFFSET_APPLY_PROBE'),
    endstop: useHasCommand('Z_OFFSET_APPLY_ENDSTOP'),
    adjust: (d: number) => send(zAdjustGcode(d, zHomed)),
    clear: `SET_GCODE_OFFSET Z=0 MOVE=${+zHomed}`,
  }
}

export function ZOffsetCard() {
  const z = useZOffset()
  const pending = usePrinter((s) => s.status.configfile?.save_config_pending === true)
  const printing = usePrinting()
  const ready = useKlippyReady()
  const { probe, endstop, adjust, clear } = useZOffsetControls()
  const [step, setStep] = useState(Z_STEPS[2])
  const saveDisabled = printing || !ready || z === 0
  return (
    <Card title={t('home.tune.z_offset')} icon={<ArrowDown size={14} />} aside={<span className="num text-[15px] font-bold text-ink">{`${z >= 0 ? '+' : ''}${z.toFixed(3)} mm`}</span>}>
      <div className="grid gap-3">
        <div className="max-w-[280px] [&_.choice]:px-0 [&>.flex]:grid [&>.flex]:grid-cols-5">
          <div className="section-label mb-1.5">{t('control.z_offset.step')}</div>
          <Choices value={step} options={Z_STEPS.map((v) => ({ value: v, label: `${v}` }))} onChange={setStep} />
        </div>
        {/* Side by side where both labels fit. */}
        <div className="flex flex-wrap gap-2">
          <button className="btn flex-1 px-2!" disabled={!ready} onClick={() => adjust(-step)} title="SET_GCODE_OFFSET Z_ADJUST" /* i18n-ignore: a command name */>
            {t('control.z_offset.closer')}
          </button>
          <button className="btn flex-1 px-2!" disabled={!ready} onClick={() => adjust(step)} title="SET_GCODE_OFFSET Z_ADJUST" /* i18n-ignore: a command name */>
            {t('control.z_offset.farther')}
          </button>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <button className="btn btn-sm" disabled={!ready || z === 0} onClick={() => send(clear)}>
            {t('control.z_offset.clear')}
          </button>
          {probe && endstop ? (
            <MenuButton
              className="btn btn-sm"
              label={t('control.z_offset.save_label')}
              button={
                <>
                  {t('common.save')} <ChevronDown size={13} />
                </>
              }
              items={['Z_OFFSET_APPLY_ENDSTOP', 'Z_OFFSET_APPLY_PROBE'].map((c) => ({ label: <span className="code">{c}</span>, onSelect: () => send(c), disabled: saveDisabled }))}
            />
          ) : probe || endstop ? (
            <button className="btn btn-sm" disabled={saveDisabled} onClick={() => send(probe ? 'Z_OFFSET_APPLY_PROBE' : 'Z_OFFSET_APPLY_ENDSTOP')} title={probe ? 'Z_OFFSET_APPLY_PROBE' : 'Z_OFFSET_APPLY_ENDSTOP'} /* i18n-ignore: command names */>
              {t('common.save')}
            </button>
          ) : null}
          {pending && (
            <button
              className="btn btn-sm btn-primary"
              disabled={printing || !ready}
              onClick={() =>
                confirmAndSaveConfig({ title: t('app.save_config.confirm_title'), body: t('control.z_offset.save_config_body'), confirm: t('common.save_and_restart') })
              }
            >
              {t('app.save_config.button')}
            </button>
          )}
        </div>
        <Note>{probe ? t('control.z_offset.note_probe') : t('control.z_offset.note_endstop')}</Note>
      </div>
    </Card>
  )
}

// ---- speed and flow ----
export function SpeedFlowCard() {
  const speed = usePercent('speed_factor')
  const flow = usePercent('extrude_factor')
  const ready = useKlippyReady()
  const rows = [
    { label: t('common.speed'), value: speed, command: 'M220', step: 5, max: 500 },
    { label: t('home.tune.flow'), value: flow, command: 'M221', step: 1, max: 200 },
  ]
  return (
    <Card className="@container" title={t('control.speed_flow.title')} icon={<Gauge size={14} />}>
      <div className="grid gap-3 @sm:grid-cols-2">
        {rows.map(({ label, value, command, step, max }) => (
          <div key={command} className="grid gap-1">
            <span className="section-label flex justify-between">
              {label}
              {value !== 100 && (
                <ResetButton disabled={!ready} onClick={() => send(`${command} S100`)}>
                  {t('common.reset')}
                </ResetButton>
              )}
            </span>
            <Stepper label={label} value={value} step={step} min={1} max={max} unit="%" disabled={!ready} onChange={(v) => send(gcode`${command} S${Math.round(v)}`)} />
            {command === 'M221' && <FlowLimit />}
          </div>
        ))}
      </div>
    </Card>
  )
}

