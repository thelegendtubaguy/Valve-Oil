import { describe, it, expect } from 'vitest'
import { homingStatus, tuneTab, tuneTabs } from './tabs'

const full = { full: true, bed: true, motion: true, filament: true, skew: true }

describe('tuneTabs', () => {
  it('shows full calibration first on a printer with the QIDI routines', () => {
    expect(tuneTabs(full)).toEqual(['full', 'bed', 'probe', 'motion', 'filament', 'skew'])
  })
  it('shows no Motion tab without a resonance tester', () => {
    expect(tuneTabs({ full: true, bed: true, motion: false, filament: false, skew: false })).toEqual(['full', 'bed', 'probe'])
  })
  it('shows no Bed tab when the printer has nothing for it', () => {
    expect(tuneTabs({ full: false, bed: false, motion: true, filament: false, skew: true })).toEqual(['probe', 'motion', 'skew'])
  })
  it('keeps individual tools on a printer without the QIDI routines', () => {
    expect(tuneTabs({ full: false, bed: true, motion: true, filament: false, skew: true })).toEqual(['bed', 'probe', 'motion', 'skew'])
  })
})

describe('tuneTab', () => {
  it('opens each tab by its own path', () => {
    expect(tuneTab('full', full)).toBe('full')
    expect(tuneTab('bed', full)).toBe('bed')
    expect(tuneTab('probe', full)).toBe('probe')
    expect(tuneTab('motion', full)).toBe('motion')
    expect(tuneTab('filament', full)).toBe('filament')
    expect(tuneTab('skew', full)).toBe('skew')
  })
  it('opens the first tab with no path or an unknown one', () => {
    expect(tuneTab(undefined, full)).toBe('full')
    expect(tuneTab('', full)).toBe('full')
    expect(tuneTab('shaper', full)).toBe('full')
    expect(tuneTab(undefined, { full: false, bed: false, motion: true, filament: false, skew: true })).toBe('probe')
  })
  it('opens Probe from an old Calibrate link', () => {
    expect(tuneTab('calibrate', full)).toBe('probe')
  })
  it('opens Bed from an old bed soak link', () => {
    expect(tuneTab('soak', full)).toBe('bed')
  })
  it('falls back when the printer lacks the tab asked for', () => {
    expect(tuneTab('full', { full: false, bed: true, motion: true, filament: false, skew: true })).toBe('bed')
    expect(tuneTab('motion', { full: false, bed: true, motion: false, filament: false, skew: false })).toBe('bed')
    expect(tuneTab('soak', { full: false, bed: false, motion: false, filament: false, skew: false })).toBe('probe')
  })
})

describe('homingStatus', () => {
  it.each(['printing', 'paused'])('shows a homed printer that is %s as homed, with Home all disabled', (state) => {
    expect(homingStatus('xyz', state, 'Ready')).toEqual({ homed: true, axes: '', hint: false, canHome: false })
  })
  it('shows the hint on an idle printer only until every axis is homed, and keeps Home all available', () => {
    expect(homingStatus('', 'standby', 'Idle')).toEqual({ homed: false, axes: '', hint: true, canHome: true })
    expect(homingStatus('xy', 'standby', 'Idle')).toEqual({ homed: false, axes: 'X Y', hint: true, canHome: true })
    expect(homingStatus('xyz', 'standby', 'Idle')).toEqual({ homed: true, axes: '', hint: false, canHome: true })
  })
  it('disables Home all while commands run outside a print', () => {
    expect(homingStatus('xyz', 'complete', 'Printing').canHome).toBe(false)
  })

  it('does not claim a repeat home is finished while G28 still runs', () => {
    expect(homingStatus('xyz', 'standby', 'Printing', true)).toEqual({ homed: false, axes: '', hint: false, canHome: false })
    expect(homingStatus('xyz', 'standby', 'Ready')).toEqual({ homed: true, axes: '', hint: false, canHome: true })
  })
})
