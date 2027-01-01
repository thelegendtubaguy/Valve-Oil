import { describe, expect, it } from 'vitest'
import { pauseReason } from './pause-reason'

const paused = (pause: unknown, runout = false) => ({
  print_stats: { state: 'paused' },
  vo_load_alert: { waiting: false, pause },
  vo_box_runout_continue: { runout },
})

describe('pauseReason', () => {
  it('names why the print paused itself', () => {
    for (const reason of ['external_runout', 'reload_failed', 'box_buffer', 'step_loss', 'z_offset', 'paused_by_print']) {
      expect(pauseReason(paused({ reason, step: '', since: 1765300000 }))).toEqual({ reason, step: '' })
    }
  })

  const boxError = (task: Record<string, unknown> = {}) => ({ vo_box_motion: { task: { is_paused: false, error: null, pause_error: { code: 'QDE_004_017', message: 'Pull it out of the toolhead, then resume.' }, ...task } } })
  const ownPause = paused({ reason: 'paused_by_print', step: '', since: 1 })

  it('gives the Box’s own reason in place of the print pausing itself, when no failed step can be retried', () => {
    const shown = { reason: 'box_error', step: '', error: 'Pull it out of the toolhead, then resume. (QDE_004_017)' }
    expect(pauseReason({ ...ownPause, ...boxError() })).toEqual(shown)
    // Before the pause alert has settled on a reason, and after a resume the operator's own pause led to.
    expect(pauseReason({ ...paused(null), ...boxError() })).toEqual(shown)
    expect(pauseReason({ ...ownPause, ...boxError({ pause_error: { code: null, message: 'Lost the sensor' } }) })).toMatchObject({ error: 'Lost the sensor' })
  })

  it('leaves out an old error, one of a flow waiting for Retry, and one with a screen of its own', () => {
    const error = { code: 'QDE_004_006', message: 'Old failure.' }
    expect(pauseReason({ ...ownPause, ...boxError({ error, pause_error: null }) })).toEqual({ reason: 'paused_by_print', step: '' })
    expect(pauseReason({ ...paused({ reason: 'box_step', step: 'BOX_LOAD', since: 1 }), ...boxError({ is_paused: true, current_step: 'BOX_LOAD' }) })).toEqual({ reason: 'box_step', step: 'BOX_LOAD' })
    expect(pauseReason({ ...paused(null, true), ...boxError() })).toBeNull()
    expect(pauseReason({ ...paused(null), ...boxError(), 'gcode_macro _VO_START_SPOOL_CHOICE': { pending: 1 } })).toBeNull()
    expect(pauseReason({ ...ownPause, ...boxError(), print_stats: { state: 'printing' } })).toBeNull()
  })

  it("carries why the Z offset wasn't measured", () => {
    const error = 'The plate has no free spot for the test line.'
    expect(pauseReason(paused({ reason: 'z_offset', step: '', error, since: 1 }))).toEqual({ reason: 'z_offset', step: '', error })
    expect(pauseReason(paused({ reason: 'step_loss', step: '', error: '', since: 1 }))).toEqual({ reason: 'step_loss', step: '' })
  })

  it('carries the Box step that stopped', () => {
    expect(pauseReason(paused({ reason: 'box_step', step: 'EXT_CUT', since: 1765300000 }))).toEqual({ reason: 'box_step', step: 'EXT_CUT' })
  })

  it('leaves a Box slot runout and the spool question to their own screens', () => {
    expect(pauseReason(paused({ reason: 'box_runout', step: '', since: 1 }))).toBeNull()
    expect(pauseReason(paused({ reason: 'spool_choice', step: '', since: 1 }))).toBeNull()
  })

  it('leaves an external runout with a Box to the runout screen', () => {
    expect(pauseReason(paused({ reason: 'external_runout', step: '', since: 1 }, true))).toBeNull()
  })

  it("shows nothing for the operator's own pause, a reason it doesn't know, or a print that isn't paused", () => {
    expect(pauseReason(paused(null))).toBeNull()
    expect(pauseReason(paused({ reason: 'something_new', step: '', since: 1 }))).toBeNull()
    expect(pauseReason({ ...paused({ reason: 'step_loss', step: '', since: 1 }), print_stats: { state: 'printing' } })).toBeNull()
    expect(pauseReason({ print_stats: { state: 'paused' } })).toBeNull()
  })
})
