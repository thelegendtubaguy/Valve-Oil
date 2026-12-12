import { describe, expect, it } from 'vitest'
import { HOTEND_FAN_PINS, LOAD_ALERT_TUNES, VO_SETTINGS, voSettingCommand, voSettingInUse, voSettingValue, type VoSettingContext } from './vo-settings'

const setting = (name: string) => {
  const s = VO_SETTINGS.find((x) => x.name === name)
  if (!s) throw new Error(name)
  return s
}

describe('Valve Oil settings', () => {
  it('saves switches as 1 or 0, numbers in plain decimals, and a mesh profile quoted', () => {
    expect(voSettingCommand(setting('vo_step_loss_monitor'), false)).toBe('SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=0')
    expect(voSettingCommand(setting('vo_homing_guard'), true)).toBe('SAVE_VARIABLE VARIABLE=vo_homing_guard VALUE=1')
    expect(voSettingCommand(setting('vo_box_heater_pwm_cycle_time'), 0.01)).toBe('SAVE_VARIABLE VARIABLE=vo_box_heater_pwm_cycle_time VALUE=0.01')
    expect(voSettingCommand(setting('vo_pause_timeout_hours'), 24)).toBe('SAVE_VARIABLE VARIABLE=vo_pause_timeout_hours VALUE=24')
    expect(voSettingCommand(setting('vo_start_bed_mesh_profile'), 'default')).toBe(`SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='"default"'`)
    expect(voSettingCommand(setting('vo_start_bed_mesh_profile'), '')).toBe(`SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='""'`)
    expect(voSettingCommand(setting('vo_motors_off_minutes'), '30')).toBe('SAVE_VARIABLE VARIABLE=vo_motors_off_minutes VALUE=30')
    expect(voSettingCommand(setting('vo_load_alert_tune'), 'morse')).toBe(`SAVE_VARIABLE VARIABLE=vo_load_alert_tune VALUE='"morse"'`)
    expect(voSettingCommand(setting('vo_hotend_fan_pin'), 'thr:pb10')).toBe(`SAVE_VARIABLE VARIABLE=vo_hotend_fan_pin VALUE='"thr:pb10"'`)
    expect(voSettingCommand(setting('vo_board_fan_speed'), 80)).toBe('SAVE_VARIABLE VARIABLE=vo_board_fan_speed VALUE=80')
  })

  it('reads an unsaved setting as its default, and saved ones as the modules do', () => {
    expect(voSettingValue(setting('vo_step_loss_monitor'), {})).toBe(true)
    expect(voSettingValue(setting('vo_step_loss_recovery'), {})).toBe(false)
    expect(voSettingValue(setting('vo_step_loss_monitor'), { vo_step_loss_monitor: 0 })).toBe(false)
    expect(voSettingValue(setting('vo_box_humidity_warning'), { vo_box_humidity_warning: 'on' })).toBe(true)
    expect(voSettingValue(setting('vo_box_humidity_threshold'), { vo_box_humidity_threshold: 95 })).toBe(90)
    expect(voSettingValue(setting('vo_pause_timeout_hours'), { vo_pause_timeout_hours: 'x' })).toBe(72)
    expect(voSettingValue(setting('vo_start_bed_mesh_profile'), { vo_start_bed_mesh_profile: 'kamp' })).toBe('kamp')
    expect(voSettingValue(setting('vo_motors_off_minutes'), {})).toBe('5')
    expect(voSettingValue(setting('vo_motors_off_minutes'), { vo_motors_off_minutes: 30 })).toBe('30')
    expect(voSettingValue(setting('vo_motors_off_minutes'), { vo_motors_off_minutes: 0 })).toBe('0')
    expect(voSettingValue(setting('vo_motors_off_minutes'), { vo_motors_off_minutes: 15 })).toBe('5')
    expect(voSettingValue(setting('vo_load_alert_tune'), {})).toBe('knock')
    expect(voSettingValue(setting('vo_load_alert_tune'), { vo_load_alert_tune: 'Sonar' })).toBe('sonar')
    expect(voSettingValue(setting('vo_load_alert_tune'), { vo_load_alert_tune: 'kazoo' })).toBe('knock')
  })

  it("reads the Max 4's fan settings as vo_max4_fans does", () => {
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

  it("shows the hotend fan pin printer.cfg sets while none is saved, and offers to keep it", () => {
    const pin = setting('vo_hotend_fan_pin')
    const pb10 = { vo_max4_fans: { hotend_fan_pin: 'THR:PB10' } }
    expect(voSettingValue(pin, {}, pb10)).toBe('thr:pb10')
    expect(voSettingInUse(pin, {}, pb10)).toBe('thr:pb10')
    // Saved wins; the module reports the saved pin once Klipper restarts.
    expect(voSettingValue(pin, { vo_hotend_fan_pin: 'thr:pa15' }, pb10)).toBe('thr:pa15')
    expect(voSettingInUse(pin, { vo_hotend_fan_pin: 'thr:pa15' }, pb10)).toBeUndefined()
    // QIDI's pin needs no keeping, and a pin it can't set reads as QIDI's.
    expect(voSettingInUse(pin, {}, { vo_max4_fans: { hotend_fan_pin: 'THR:PA15' } })).toBeUndefined()
    expect(voSettingValue(pin, {}, { vo_max4_fans: { hotend_fan_pin: 'THR:PA0' } })).toBe('thr:pa15')
    expect(voSettingInUse(pin, {}, { vo_max4_fans: { hotend_fan_pin: 'THR:PA0' } })).toBeUndefined()
    expect(voSettingInUse(pin, {}, {})).toBeUndefined()
  })

  it("offers vo_max4_fans' pins", async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../../../installer/klipper/extras/max4_fans.py', import.meta.url), 'utf8')
    const pins = [...(source.match(/^PINS = \(([^)]*)\)/m)?.[1] ?? '').matchAll(/"([^"]+)"/g)].map((m) => m[1].toLowerCase())
    expect(pins).toEqual(HOTEND_FAN_PINS)
  })

  it('leaves out settings the printer has no use for', () => {
    const shown = (c: VoSettingContext) => VO_SETTINGS.filter((s) => !s.when || s.when(c)).map((s) => s.name)
    const max4 = shown({ closedLoop: true, box: true, objects: ['output_pin polar_cooler', 'vo_pause_timeout', 'vo_bed_mesh_fade', 'vo_box_humidity', 'vo_box_circulation', 'vo_resonance_sweep', 'vo_box_link_monitor', 'vo_load_alert', 'neopixel RGB', 'vo_motors_off', 'vo_max4_fans', 'vo_box_runout_continue'] })
    expect(max4).toHaveLength(VO_SETTINGS.length)
    const plus5NoBox = shown({ closedLoop: false, box: false, objects: ['vo_pause_timeout', 'vo_bed_mesh_fade', 'vo_resonance_sweep', 'vo_motors_off'] })
    expect(plus5NoBox).toEqual(['vo_start_bed_mesh_profile', 'vo_staggered_start_heating', 'vo_staggered_start_heating_dwell_seconds', 'vo_pause_timeout_hours', 'vo_bed_mesh_fade_end', 'vo_motors_off_minutes', 'vo_resonance_sweep'])
    // The fan settings follow vo_max4_fans, which only the Max 4's config loads, not the closed-loop drivers.
    const fans = (c: VoSettingContext) => shown(c).filter((name) => name === 'vo_hotend_fan_pin' || name === 'vo_board_fan_speed')
    expect(fans({ closedLoop: true, box: false, objects: [] })).toEqual([])
    expect(fans({ closedLoop: false, box: false, objects: ['vo_max4_fans'] })).toEqual(['vo_hotend_fan_pin', 'vo_board_fan_speed'])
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
    expect(VO_SETTINGS.map((s) => s.name).sort()).toEqual(documented)
  })

  it('has the default docs/settings.md gives each setting', async () => {
    const { readFileSync } = await import('node:fs')
    const doc = readFileSync(new URL('../../../docs/settings.md', import.meta.url), 'utf8')
    for (const [, name, value] of doc.matchAll(/^\| \[`(vo_[a-z0-9_]+)`\]\([^)]*\) \| `([^`]*)` \|/gm)) {
      const s = setting(name)
      const documented = s.kind === 'switch' ? value === '1' : s.kind === 'number' ? Number(value) : value.replace(/"/g, '')
      expect([name, s.default]).toEqual([name, documented])
    }
  })
})
