import { describe, expect, it } from 'vitest'
import { HOTEND_FAN_SECOND_PIN, HOTEND_FAN_STOCK_PINS, LOAD_ALERT_TUNES, VO_SETTINGS, boxFansSlowed, meshGridCommand, meshGridRange, meshGridStatus, meshGridValues, voSettingCommand, voSettingSave, voSettingValue, voWindowCommand, voWindowValid, voWindowValue, type MeshGridStatus, type VoHourWindow, type VoNumber, type VoSettingContext, type VoValueSetting } from './vo-settings'

const setting = (name: string) => {
  const s = VO_SETTINGS.find((x) => x.name === name)
  if (!s || s.kind === 'grid' || s.kind === 'window') throw new Error(name)
  return s as VoValueSetting
}
const hourWindow = (name: string) => {
  const s = VO_SETTINGS.find((x) => x.name === name)
  if (s?.kind !== 'window') throw new Error(name)
  return s as VoHourWindow
}
/** Every saved variable a setting reads, a window's end too. */
const variableNames = () => VO_SETTINGS.flatMap((s) => (s.kind === 'window' ? [s.name, s.end.name] : [s.name]))

// vo_bed_mesh_grid's status on a Plus 5 with QIDI's printer.cfg.
const PLUS5_GRID: MeshGridStatus = { mesh_min: [15, 15], mesh_max: [305, 305], probe_count: [7, 7], probe_count_limits: [4, 11], min_span: 20 }

describe('Valve Oil settings', () => {
  it('saves print start and finish tunes independently and defaults both to off', () => {
    const start = setting('vo_print_start_tune')
    const finish = setting('vo_print_finish_tune')
    expect(voSettingValue(start, {})).toBe('off')
    expect(voSettingValue(finish, {})).toBe('off')
    expect(voSettingValue(start, { vo_print_start_tune: 'chime' })).toBe('chime')
    expect(voSettingValue(finish, { vo_print_finish_tune: 'default_beep' })).toBe('default_beep')
    expect(voSettingValue(start, { vo_print_start_tune: 'default_beep' })).toBe('off')
    expect(voSettingCommand(finish, 'arcade')).toBe(`SAVE_VARIABLE VARIABLE=vo_print_finish_tune VALUE='"arcade"'`)
  })
  it('saves switches as 1 or 0, numbers in plain decimals, and a mesh profile quoted', () => {
    expect(voSettingCommand(setting('vo_step_loss_monitor'), false)).toBe('SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=0')
    expect(voSettingCommand(setting('vo_homing_guard'), true)).toBe('SAVE_VARIABLE VARIABLE=vo_homing_guard VALUE=1')
    expect(voSettingCommand(setting('vo_box_heater_pwm_cycle_time'), 0.01)).toBe('SAVE_VARIABLE VARIABLE=vo_box_heater_pwm_cycle_time VALUE=0.01')
    expect(voSettingCommand(setting('vo_pause_timeout_hours'), 24)).toBe('SAVE_VARIABLE VARIABLE=vo_pause_timeout_hours VALUE=24')
    expect(voSettingCommand(setting('vo_start_bed_mesh_profile'), 'default')).toBe(`SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='"default"'`)
    expect(voSettingCommand(setting('vo_start_bed_mesh_profile'), '')).toBe(`SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='""'`)
    expect(voSettingCommand(setting('vo_motors_off_minutes'), '30')).toBe('SAVE_VARIABLE VARIABLE=vo_motors_off_minutes VALUE=30')
    expect(voSettingCommand(setting('vo_load_alert_tune'), 'chime')).toBe(`SAVE_VARIABLE VARIABLE=vo_load_alert_tune VALUE='"chime"'`)
    expect(voSettingCommand(setting('vo_hotend_fan_pin'), 'thr:pb10')).toBe(`SAVE_VARIABLE VARIABLE=vo_hotend_fan_pin VALUE='"thr:pb10"'`)
    expect(voSettingCommand(setting('vo_board_fan_speed'), 80)).toBe('SAVE_VARIABLE VARIABLE=vo_board_fan_speed VALUE=80')
    expect(voSettingCommand(setting('vo_box_runout'), 'pause')).toBe(`SAVE_VARIABLE VARIABLE=vo_box_runout VALUE='"pause"'`)
    expect(voSettingCommand(setting('vo_box_runout'), 'type')).toBe(`SAVE_VARIABLE VARIABLE=vo_box_runout VALUE='"type"'`)
    expect(voSettingCommand(setting('vo_box_runout'), 'type_color')).toBe(`SAVE_VARIABLE VARIABLE=vo_box_runout VALUE='"type_color"'`)
  })

  it('reads an unsaved setting as its default, and saved ones as the modules do', () => {
    expect(voSettingValue(setting('vo_step_loss_monitor'), {})).toBe(true)
    expect(voSettingValue(setting('vo_step_loss_recovery'), {})).toBe(false)
    expect(voSettingValue(setting('vo_step_loss_monitor'), { vo_step_loss_monitor: 0 })).toBe(false)
    // On the Smart 5 it's off until it's saved on.
    expect(voSettingValue(setting('vo_step_loss_monitor'), {}, { vo_step_loss_monitor: { enabled: false } })).toBe(false)
    expect(voSettingValue(setting('vo_step_loss_monitor'), { vo_step_loss_monitor: 1 }, { vo_step_loss_monitor: { enabled: false } })).toBe(true)
    expect(voSettingValue(setting('vo_box_humidity_warning'), { vo_box_humidity_warning: 'on' })).toBe(true)
    const allTypes = setting('vo_box_humidity_all_types')
    expect(voSettingValue(allTypes, {})).toBe(false)
    expect(allTypes.needs).toBe('vo_box_humidity_warning')
    expect(voSettingCommand(allTypes, true)).toBe('SAVE_VARIABLE VARIABLE=vo_box_humidity_all_types VALUE=1')
    expect(voSettingValue(setting('vo_box_humidity_threshold'), { vo_box_humidity_threshold: 95 })).toBe(90)
    expect(voSettingValue(setting('vo_pause_timeout_hours'), { vo_pause_timeout_hours: 'x' })).toBe(72)
    expect(voSettingValue(setting('vo_start_bed_mesh_profile'), { vo_start_bed_mesh_profile: 'kamp' })).toBe('kamp')
    expect(voSettingValue(setting('vo_motors_off_minutes'), {})).toBe('5')
    expect(voSettingValue(setting('vo_motors_off_minutes'), { vo_motors_off_minutes: 30 })).toBe('30')
    expect(voSettingValue(setting('vo_motors_off_minutes'), { vo_motors_off_minutes: 0 })).toBe('0')
    expect(voSettingValue(setting('vo_motors_off_minutes'), { vo_motors_off_minutes: 15 })).toBe('5')
    expect(voSettingValue(setting('vo_load_alert_tune'), {})).toBe('fanfare')
    expect(voSettingValue(setting('vo_load_alert_tune'), { vo_load_alert_tune: 'Robot' })).toBe('robot')
    expect(voSettingValue(setting('vo_load_alert_tune'), { vo_load_alert_tune: 'kazoo' })).toBe('fanfare')
  })

  it("reads the fan settings as vo_hotend_fan and vo_max4_fans do", () => {
    const pin = setting('vo_hotend_fan_pin')
    expect(voSettingValue(pin, {})).toBe('thr:pa15')
    expect(voSettingValue(pin, { vo_hotend_fan_pin: 'thr:pb10' })).toBe('thr:pb10')
    expect(voSettingValue(pin, { vo_hotend_fan_pin: 'THR:PB10' })).toBe('thr:pb10')
    expect(voSettingValue(pin, { vo_hotend_fan_pin: 'thr:pa0' })).toBe('thr:pa15')
    const speed = setting('vo_board_fan_speed')
    expect(voSettingValue(speed, {})).toBe(60)
    expect(voSettingValue(speed, { vo_board_fan_speed: 100 })).toBe(100)
    expect(voSettingValue(speed, { vo_board_fan_speed: 75 })).toBe(75)
    // The module keeps QIDI's 60% for a value below it, which reads as 60 here too.
    expect(voSettingValue(speed, { vo_board_fan_speed: 40 })).toBe(60)
    expect(speed.kind === 'number' && [speed.min, speed.max]).toEqual([60, 100])
  })

  it('shows the hotend fan pin printer.cfg sets while none is saved, which the module then saves', () => {
    const pin = setting('vo_hotend_fan_pin')
    const pb10 = { vo_hotend_fan: { pin: 'THR:PB10', speed_check: false } }
    expect(voSettingValue(pin, {}, pb10)).toBe('thr:pb10')
    // Saved wins; the module reports the saved pin once Klipper restarts.
    expect(voSettingValue(pin, { vo_hotend_fan_pin: 'thr:pa15' }, pb10)).toBe('thr:pa15')
    // A pin it can't set reads as QIDI's.
    expect(voSettingValue(pin, {}, { vo_hotend_fan: { pin: 'THR:PA0' } })).toBe('thr:pa15')
    expect(voSettingValue(pin, {}, {})).toBe('thr:pa15')
    const check = setting('vo_hotend_fan_speed_check')
    expect(voSettingValue(check, {})).toBe(true)
    expect(voSettingValue(check, {}, pb10)).toBe(false)
    expect(voSettingValue(check, { vo_hotend_fan_speed_check: 1 }, pb10)).toBe(true)
  })

  it('turns the step-loss monitor on with recovery', () => {
    expect(voSettingSave(setting('vo_step_loss_recovery'), true)).toBe('SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=1\nSAVE_VARIABLE VARIABLE=vo_step_loss_recovery VALUE=1')
    expect(voSettingSave(setting('vo_step_loss_recovery'), false)).toBe('SAVE_VARIABLE VARIABLE=vo_step_loss_recovery VALUE=0')
    expect(voSettingSave(setting('vo_step_loss_monitor'), false)).toBe('SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=0')
  })

  it('shows the runout mode Klipper follows while none is saved', () => {
    const runout = setting('vo_box_runout')
    expect(voSettingValue(runout, {})).toBe('pause')
    expect(voSettingValue(runout, {}, { vo_box_runout_continue: { mode: 'type_color' } })).toBe('type_color')
    expect(voSettingValue(runout, {}, { vo_box_runout_continue: { mode: 'type' } })).toBe('type')
    expect(voSettingValue(runout, { vo_box_runout: 'type' }, { vo_box_runout_continue: { mode: 'pause' } })).toBe('type')
    expect(voSettingValue(runout, { vo_box_runout: 'Type_Color' })).toBe('type_color')
    expect(voSettingValue(runout, { vo_box_runout: 'reload' })).toBe('pause')
  })

  it('saves the bed mesh as vo_bed_mesh_grid reads it, and None for printer.cfg', () => {
    expect(meshGridCommand('mesh_min', [30, 20.5])).toBe('SAVE_VARIABLE VARIABLE=vo_bed_mesh_min VALUE=[30,20.5]')
    expect(meshGridCommand('mesh_max', [290, 305])).toBe('SAVE_VARIABLE VARIABLE=vo_bed_mesh_max VALUE=[290,305]')
    expect(meshGridCommand('probe_count', [11, 9])).toBe('SAVE_VARIABLE VARIABLE=vo_bed_mesh_probe_count VALUE=[11,9]')
    expect(meshGridCommand('probe_count', null)).toBe('SAVE_VARIABLE VARIABLE=vo_bed_mesh_probe_count VALUE=None')
  })

  it('reads the bed mesh as vo_bed_mesh_grid does', () => {
    const qidi = { mesh_min: [15, 15], mesh_max: [305, 305], probe_count: [7, 7] }
    expect(meshGridStatus({})).toBeNull()
    expect(meshGridStatus(undefined)).toBeNull()
    expect(meshGridStatus({ ...PLUS5_GRID })).toEqual(PLUS5_GRID)
    expect(meshGridValues({}, PLUS5_GRID)).toEqual(qidi)
    expect(meshGridValues({ vo_bed_mesh_min: null, vo_bed_mesh_probe_count: null }, PLUS5_GRID)).toEqual(qidi)
    expect(meshGridValues({ vo_bed_mesh_min: [30, 20.5], vo_bed_mesh_max: [290, 305], vo_bed_mesh_probe_count: [11, 9] }, PLUS5_GRID)).toEqual({ mesh_min: [30, 20.5], mesh_max: [290, 305], probe_count: [11, 9] })
    // Counts Klipper can't take for the algorithm, or that aren't a whole X and Y.
    for (const count of [[3, 3], [12, 12], [9.5, 9], [9], 'lots', [true, 9]]) expect(meshGridValues({ vo_bed_mesh_probe_count: count }, PLUS5_GRID).probe_count).toEqual([7, 7])
    // An area off printer.cfg's, or under 20 mm a side, leaves both corners; an unreadable corner only itself.
    for (const [min, max] of [[[10, 15], [305, 305]], [[15, 15], [306, 305]], [[200, 15], [219, 305]]]) {
      const values = meshGridValues({ vo_bed_mesh_min: min, vo_bed_mesh_max: max }, PLUS5_GRID)
      expect([values.mesh_min, values.mesh_max]).toEqual([[15, 15], [305, 305]])
    }
    expect(meshGridValues({ vo_bed_mesh_min: [15, 'x'], vo_bed_mesh_max: [290, 290] }, PLUS5_GRID).mesh_max).toEqual([290, 290])
  })

  it('offers each bed mesh value within what the others leave', () => {
    const values = meshGridValues({ vo_bed_mesh_min: [30, 40], vo_bed_mesh_max: [290, 300] }, PLUS5_GRID)
    expect(meshGridRange('mesh_min', 0, values, PLUS5_GRID)).toEqual([15, 270])
    expect(meshGridRange('mesh_min', 1, values, PLUS5_GRID)).toEqual([15, 280])
    expect(meshGridRange('mesh_max', 0, values, PLUS5_GRID)).toEqual([50, 305])
    expect(meshGridRange('mesh_max', 1, values, PLUS5_GRID)).toEqual([60, 305])
    expect(meshGridRange('probe_count', 0, values, { ...PLUS5_GRID, probe_count_limits: [3, 6] })).toEqual([3, 6])
    expect(meshGridRange('mesh_min', 0, meshGridValues({}, { ...PLUS5_GRID, mesh_min: [15.5, 15] }), { ...PLUS5_GRID, mesh_min: [15.5, 15] })).toEqual([16, 285])
  })

  it("takes vo_bed_mesh_grid's variable names and smallest side", async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../../../installer/klipper/extras/bed_mesh_grid.py', import.meta.url), 'utf8')
    const names = [...(source.match(/^VARIABLES = \{([^}]*)\}/m)?.[1] ?? '').matchAll(/"(vo_[a-z_]+)"/g)].map((m) => m[1])
    expect(names).toEqual(['vo_bed_mesh_min', 'vo_bed_mesh_max', 'vo_bed_mesh_probe_count'])
    expect(VO_SETTINGS.filter((s) => s.kind === 'grid').map((s) => s.name)).toEqual(names)
    for (const option of ['mesh_min', 'mesh_max', 'probe_count'] as const) expect(meshGridCommand(option, null)).toContain(names[['mesh_min', 'mesh_max', 'probe_count'].indexOf(option)])
  })

  it("offers each printer its own hotend fan pin and vo_hotend_fan's second one", async () => {
    const { readFileSync } = await import('node:fs')
    const read = (path: string) => readFileSync(new URL(`../../../installer/klipper/${path}`, import.meta.url), 'utf8')
    expect(read('extras/hotend_fan.py').match(/^SECOND_PIN = "([^"]+)"/m)?.[1].toLowerCase()).toBe(HOTEND_FAN_SECOND_PIN)
    const stock = ['max4', 'plus5', 'q2', 'smart5'].map((printer) => read(`printers/${printer}/printer_profile.cfg`).match(/^stock_pin: (\S+)/m)?.[1] ?? '')
    expect(new Set(stock.map((pin) => pin.toLowerCase()))).toEqual(new Set(HOTEND_FAN_STOCK_PINS))
    for (const pin of stock) {
      const offered = VO_SETTINGS.filter((s) => s.name === 'vo_hotend_fan_pin' && s.when?.({ closedLoop: false, box: false, objects: [], hotendFanStockPin: pin }))
      expect(offered.map((s) => s.kind === 'choice' && [s.default, s.options])).toEqual([[pin.toLowerCase(), [pin.toLowerCase(), 'thr:pb10']]])
    }
  })

  it('asks only for modules Klipper lists, which are the ones with a status', async () => {
    const { readFileSync } = await import('node:fs')
    const asked = new Set<string>()
    // Has every object it's asked for, so each `when` asks for all of its objects.
    const objects = ['box_heater_fan heater_fan_a_box1']
    objects.includes = (object) => !!asked.add(object)
    for (const s of VO_SETTINGS) s.when?.({ closedLoop: true, box: true, meshGrid: true, objects })
    const modules = [...asked].filter((object) => object.startsWith('vo_'))
    expect(modules).toContain('vo_resonance_sweep')
    const unlisted = modules.filter((name) => !/^    def get_status\(/m.test(readFileSync(new URL(`../../../installer/klipper/extras/${name.slice(3)}.py`, import.meta.url), 'utf8')))
    expect(unlisted).toEqual([])
  })

  it('leaves out settings the printer has no use for', () => {
    const shown = (c: VoSettingContext) => VO_SETTINGS.filter((s) => !s.when || s.when(c)).map((s) => s.name)
    // With four Boxes.
    const max4 = shown({ closedLoop: true, box: true, meshGrid: true, measuresFilament: true, boxFanSlowed: true, hotendFanStockPin: 'THR:PA15', objects: [...[1, 2, 3, 4].flatMap((n) => [`box_heater_fan heater_fan_a_box${n}`, `box_heater_fan heater_fan_b_box${n}`]), 'heater_generic chamber', 'fan_generic auxiliary_cooling_fan', 'fan_generic chamber_circulation_fan', 'output_pin caselight', 'output_pin polar_cooler', 'vo_pause_timeout', 'vo_bed_mesh_fade', 'vo_box_humidity', 'vo_resonance_sweep', 'vo_box_link_monitor', 'vo_load_alert', 'vo_finish_light', 'neopixel RGB', 'vo_motors_off', 'vo_hotend_fan', 'vo_max4_fans', 'vo_box_runout_continue', 'vo_quiet_hours', 'vo_beeper', 'vo_measure_z_offset'] })
    // Every setting, with the hotend fan's pin once, as the Max 4's.
    expect(max4).toEqual([...new Set(VO_SETTINGS.map((s) => s.name))])
    // Without a USB Box, Klipper has no fans or heater for the USB Box settings to change.
    expect(shown({ closedLoop: false, box: true, objects: [] }).filter((name) => /^vo_box_(fan|heater)_/.test(name))).toEqual([])
    const plus5NoBox = shown({ closedLoop: false, box: false, objects: ['heater_generic chamber', 'fan_generic auxiliary_cooling_fan', 'vo_pause_timeout', 'vo_bed_mesh_fade', 'vo_resonance_sweep', 'vo_motors_off'] })
    expect(plus5NoBox).toEqual(['vo_start_bed_mesh_profile', 'vo_staggered_start_heating', 'vo_staggered_start_heating_dwell_seconds', 'vo_chamber_heat_aux_fan', 'vo_pause_timeout_hours', 'vo_bed_mesh_fade_end', 'vo_motors_off_minutes', 'vo_resonance_sweep'])
    // The bed mesh rows need vo_bed_mesh_grid able to set the mesh.
    expect(shown({ closedLoop: false, box: false, meshGrid: true, objects: [] })).toEqual(expect.arrayContaining(['vo_bed_mesh_min', 'vo_bed_mesh_max', 'vo_bed_mesh_probe_count']))
    // The auxiliary fan's speed while the chamber heats needs a chamber heater, which the Smart 5 doesn't have.
    expect(shown({ closedLoop: false, box: false, objects: ['fan_generic auxiliary_cooling_fan'] })).not.toContain('vo_chamber_heat_aux_fan')
    // The step-loss settings follow what the motors can tell, not the closed-loop drivers alone.
    expect(shown({ closedLoop: false, stepLoss: true, box: false, objects: [] }).filter((name) => name.startsWith('vo_step_loss'))).toEqual(['vo_step_loss_monitor', 'vo_step_loss_recovery'])
    // The hotend fan's settings follow vo_hotend_fan, and the mainboard fan's vo_max4_fans, which only the Max 4 has.
    const fans = (c: VoSettingContext) => shown(c).filter((name) => name.startsWith('vo_hotend_fan_') || name === 'vo_board_fan_speed')
    expect(fans({ closedLoop: true, box: false, objects: [] })).toEqual([])
    expect(fans({ closedLoop: false, box: false, objects: ['vo_max4_fans'] })).toEqual(['vo_board_fan_speed'])
    expect(fans({ closedLoop: false, box: false, hotendFanStockPin: 'THR:PA11', objects: ['vo_hotend_fan'] })).toEqual(['vo_hotend_fan_pin', 'vo_hotend_fan_speed_check'])
  })

  it("offers each USB Box's two fan speeds, and the ramp once one of them is below full speed", () => {
    const objects = ['box_heater_fan heater_fan_a_box1', 'box_heater_fan heater_fan_b_box1', 'box_heater_fan heater_fan_a_box3', 'box_heater_fan heater_fan_b_box3', 'box_heater_fan board_fan_box1']
    const shown = (variables: Record<string, unknown>, box = true) => {
      const c: VoSettingContext = { closedLoop: false, box, objects }
      return VO_SETTINGS.filter((s) => !s.when || s.when({ ...c, boxFanSlowed: boxFansSlowed(c, variables) })).map((s) => s.name).filter((name) => /_fan_(speed|ramp)/.test(name))
    }
    const speeds = ['vo_box1_left_fan_speed', 'vo_box1_right_fan_speed', 'vo_box3_left_fan_speed', 'vo_box3_right_fan_speed']
    expect(shown({})).toEqual(speeds)
    expect(shown({ vo_box3_right_fan_speed: 100 })).toEqual(speeds)
    expect(shown({ vo_box3_right_fan_speed: 60 })).toEqual([...speeds, 'vo_box_fan_ramp_start', 'vo_box_fan_ramp_full'])
    // A Box this printer doesn't have.
    expect(shown({ vo_box2_left_fan_speed: 60 })).toEqual(speeds)
    expect(shown({ vo_box1_left_fan_speed: 60 }, false)).toEqual([])
    expect(voSettingCommand(setting('vo_box1_left_fan_speed'), 0)).toBe('SAVE_VARIABLE VARIABLE=vo_box1_left_fan_speed VALUE=0')
    expect(setting('vo_box3_right_fan_speed').boxTitle).toEqual({ key: 'vo_box_right_fan_speed', n: 3 })
  })

  it("takes vo_box_circulation's variable names, ranges, and defaults", async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../../../installer/klipper/extras/box_circulation.py', import.meta.url), 'utf8')
    const constant = (name: string) => source.match(new RegExp(`^${name} = (.*)$`, 'm'))?.[1]
    const pair = (name: string) => constant(name)?.replace(/[()]/g, '').split(',').map(Number)
    expect(constant('SPEED_VARIABLE')).toBe('"vo_box%s_%s_fan_speed"')
    expect(constant('SIDES')).toBe('{"a": "left", "b": "right"}')
    const speed = setting('vo_box2_left_fan_speed') as VoNumber
    expect([speed.min, speed.max]).toEqual(pair('SPEED_RANGE'))
    const ramp = [setting('vo_box_fan_ramp_start'), setting('vo_box_fan_ramp_full')] as VoNumber[]
    expect(ramp.map((s) => `"${s.name}"`)).toEqual([constant('RAMP_START_VARIABLE'), constant('RAMP_FULL_VARIABLE')])
    expect(ramp.map((s) => s.default)).toEqual(pair('DEFAULT_RAMP'))
    for (const s of ramp) expect([s.min, s.max]).toEqual(pair('RAMP_RANGE'))
  })

  it("takes vo_fan_frequency's variable names and range, each only with the fans it sets", async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../../../installer/klipper/extras/fan_frequency.py', import.meta.url), 'utf8')
    const names = [...source.matchAll(/^ {4}"(vo_[a-z_]+)":$/gm)].map((m) => m[1])
    const range = source.match(/^FREQUENCY_RANGE = \((.*)\)$/m)?.[1].split(',').map(Number)
    const settings = VO_SETTINGS.filter((s): s is VoNumber => s.kind === 'number' && s.unit === 'Hz')
    expect(settings.map((s) => s.name)).toEqual(names)
    for (const s of settings) expect([[s.min, s.max], s.default, s.restart]).toEqual([range, 100, true])
    const shown = (box: boolean, ...objects: string[]) => settings.filter((s) => s.when?.({ closedLoop: false, box, objects })).map((s) => s.name)
    expect(shown(true)).toEqual([])
    expect(shown(false, 'fan_generic chamber_circulation_fan')).toEqual(['vo_exhaust_fan_frequency'])
    expect(shown(true, 'box_heater_fan heater_fan_a_box1')).toEqual(['vo_box_fan_frequency'])
  })

  it('reads quiet hours as vo_quiet_hours does', () => {
    expect(voSettingValue(setting('vo_quiet_hours'), {})).toBe(false)
    expect(voSettingValue(setting('vo_quiet_hours'), { vo_quiet_hours: 1 })).toBe(true)
    expect(voSettingValue(setting('vo_quiet_hours'), { vo_quiet_hours: 'yes' })).toBe(true)
    expect(voSettingValue(setting('vo_quiet_hours_speed'), {})).toBe(75)
    expect(voSettingValue(setting('vo_quiet_hours_speed'), { vo_quiet_hours_speed: 40 })).toBe(50)
    expect(voSettingValue(setting('vo_quiet_hours_speed'), { vo_quiet_hours_speed: 120 })).toBe(100)
    expect(voSettingValue(setting('vo_quiet_hours_exhaust'), {})).toBe(50)
    expect(voSettingValue(setting('vo_quiet_hours_exhaust'), { vo_quiet_hours_exhaust: 0 })).toBe(0)
    expect(voSettingValue(setting('vo_quiet_hours_exhaust'), { vo_quiet_hours_exhaust: 'loud' })).toBe(50)
    expect(voSettingValue(setting('vo_quiet_hours_lights'), {})).toBe(true)
    expect(voSettingValue(setting('vo_quiet_hours_beeper'), { vo_quiet_hours_beeper: 0 })).toBe(false)
    expect(voSettingCommand(setting('vo_quiet_hours_speed'), 60)).toBe('SAVE_VARIABLE VARIABLE=vo_quiet_hours_speed VALUE=60')
    expect(voSettingCommand(setting('vo_quiet_hours_lights'), false)).toBe('SAVE_VARIABLE VARIABLE=vo_quiet_hours_lights VALUE=0')
  })

  it('reads the quiet hours window as whole hours 0 to 23, else their defaults', () => {
    const hours = hourWindow('vo_quiet_hours_start')
    expect(hours.end.name).toBe('vo_quiet_hours_end')
    expect(voWindowValue(hours, {})).toEqual([22, 8])
    expect(voWindowValue(hours, { vo_quiet_hours_start: 0, vo_quiet_hours_end: 23 })).toEqual([0, 23])
    expect(voWindowValue(hours, { vo_quiet_hours_start: 21, vo_quiet_hours_end: 6 })).toEqual([21, 6])
    for (const bad of [24, -1, 7.5, 'x', '', null, true, [1]]) expect(voWindowValue(hours, { vo_quiet_hours_start: bad, vo_quiet_hours_end: bad })).toEqual([22, 8])
    // Equal hours make no window.
    expect(voWindowValue(hours, { vo_quiet_hours_start: 3, vo_quiet_hours_end: 3 })).toEqual([3, 3])
    expect(voWindowValid([3, 3])).toBe(false)
    expect(voWindowValid([22, 8])).toBe(true)
    expect(voWindowValid([0, 23])).toBe(true)
  })

  it('saves the quiet hours window as both hours', () => {
    const hours = hourWindow('vo_quiet_hours_start')
    expect(voWindowCommand(hours, [21, 7])).toBe('SAVE_VARIABLE VARIABLE=vo_quiet_hours_start VALUE=21\nSAVE_VARIABLE VARIABLE=vo_quiet_hours_end VALUE=7')
    expect(voWindowCommand(hours, [0, 6])).toBe('SAVE_VARIABLE VARIABLE=vo_quiet_hours_start VALUE=0\nSAVE_VARIABLE VARIABLE=vo_quiet_hours_end VALUE=6')
  })

  it('shows quiet hours only with vo_quiet_hours, and each limit only with what it quiets', () => {
    const quiet = (...objects: string[]) => VO_SETTINGS.filter((s) => s.group === 'quiet' && (!s.when || s.when({ closedLoop: false, box: false, objects }))).map((s) => s.name)
    expect(quiet('fan_generic chamber_circulation_fan', 'output_pin caselight', 'neopixel RGB', 'vo_beeper')).toEqual([])
    expect(quiet('vo_quiet_hours')).toEqual(['vo_quiet_hours', 'vo_quiet_hours_start', 'vo_quiet_hours_speed'])
    expect(quiet('vo_quiet_hours', 'fan_generic chamber_circulation_fan', 'output_pin caselight', 'neopixel RGB', 'vo_beeper')).toEqual(['vo_quiet_hours', 'vo_quiet_hours_start', 'vo_quiet_hours_speed', 'vo_quiet_hours_exhaust', 'vo_quiet_hours_lights', 'vo_quiet_hours_beeper'])
    // Either light is enough for Lights off.
    expect(quiet('vo_quiet_hours', 'neopixel RGB')).toContain('vo_quiet_hours_lights')
    expect(quiet('vo_quiet_hours', 'output_pin caselight')).toContain('vo_quiet_hours_lights')
    // Every row after the switch follows it.
    expect(VO_SETTINGS.filter((s) => s.group === 'quiet' && s.name !== 'vo_quiet_hours').every((s) => s.needs === 'vo_quiet_hours')).toBe(true)
  })

  it("offers vo_load_alert's tunes", async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../../../installer/klipper/extras/load_alert.py', import.meta.url), 'utf8')
    const table = source.slice(source.indexOf('TUNES = {'), source.indexOf('WAIT_STEPS'))
    const tunes = [...table.matchAll(/^ {4}"([a-z]+)": \{/gm)].map((m) => m[1])
    expect([...tunes, 'off']).toEqual(LOAD_ALERT_TUNES)
  })

  it('covers every saved setting in docs/settings.md', async () => {
    const { readFileSync } = await import('node:fs')
    const doc = readFileSync(new URL('../../../docs/settings.md', import.meta.url), 'utf8')
    const table = doc.slice(doc.indexOf('## Saved settings'), doc.indexOf('## Commands'))
    const documented = [...table.matchAll(/^\| \[`(vo_[a-z0-9_]+)`\]/gm)].map((m) => m[1]).sort()
    // The docs give Box 1's of the settings each Box has.
    expect([...new Set(variableNames().map((name) => name.replace(/^vo_box\d_/, 'vo_box1_')))].sort()).toEqual(documented)
  })

  it('has the default docs/settings.md gives each setting', async () => {
    const { readFileSync } = await import('node:fs')
    const doc = readFileSync(new URL('../../../docs/settings.md', import.meta.url), 'utf8')
    for (const [, name, value] of doc.matchAll(/^\| \[`(vo_[a-z0-9_]+)`\]\([^)]*\) \| `([^`]*)` \|/gm)) {
      const hours = VO_SETTINGS.find((x) => x.kind === 'window' && (x.name === name || x.end.name === name)) as VoHourWindow | undefined
      if (hours) {
        expect([name, hours.name === name ? hours.default : hours.end.default]).toEqual([name, Number(value)])
        continue
      }
      const s = VO_SETTINGS.find((x) => x.name === name)
      if (!s || s.kind === 'grid' || s.kind === 'window') continue
      const documented = s.kind === 'switch' ? value === '1' : s.kind === 'number' ? Number(value) : value.replace(/"/g, '')
      expect([name, s.default]).toEqual([name, documented])
    }
  })
})
