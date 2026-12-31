// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { VO_SETTINGS } from '../../state/vo-settings'
import { printerSearchEntry } from './printer-setting-rows'

const entry = (name: string, variables: Record<string, unknown> = {}) => printerSearchEntry(VO_SETTINGS.find((s) => s.name === name)!, variables)

describe("where a setting's search result leads", () => {
  it('opens the page the setting is on, in Settings or on another screen', () => {
    expect(entry('vo_box_runout')).toMatchObject({ section: 'filament', id: 'vo_box_runout', route: undefined })
    expect(entry('vo_box1_left_fan_speed')).toMatchObject({ section: 'filament', route: undefined })
    expect(entry('vo_resonance_sweep').route).toEqual(['tune', 'motion', 'vo_resonance_sweep'])
    expect(entry('vo_box_link_monitor').route).toEqual(['system', 'diagnostics', 'vo_box_link_monitor'])
  })

  it('leads to the switch that hides the setting while it is off', () => {
    expect(entry('vo_quiet_hours_speed').id).toBe('vo_quiet_hours')
    expect(entry('vo_quiet_hours_speed', { vo_quiet_hours: 1 }).id).toBe('vo_quiet_hours_speed')
    // This one shows while its switch is off, and turns it on.
    expect(entry('vo_step_loss_recovery', { vo_step_loss_monitor: 0 }).id).toBe('vo_step_loss_recovery')
  })
})
