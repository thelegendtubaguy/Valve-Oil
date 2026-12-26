import { describe, expect, it } from 'vitest'
import { misreadGcodeNumber } from '../control/gcode'
import lines from './fixtures/skew/lines.json'
import { chooseSkew, fmtDegrees, readSkewLine, removeSkew, saveSkew, skewPrintNote } from './skew'

const REPORTED = lines[0].line

describe("a calculator's SET_SKEW line", () => {
  it.each(lines)('reads as the printer does: $line', ({ line, ...expected }) => {
    const read = readSkewLine(line)
    if ('error' in read) expect(read).toEqual(expected)
    else expect(Object.fromEntries(Object.entries(read.skew).map(([plane, degrees]) => [plane, Number(degrees.toFixed(4)) + 0]))).toEqual(expected)
  })
  it('is found among the other lines a calculator gives, however it is spaced', () => {
    const read = readSkewLine('; Calilantern\n  set_skew xy = 141.3363, 141.5064, 99.8692 ; XY\nSKEW_PROFILE SAVE=calilantern')
    expect(read).toMatchObject({ lengths: 'XY=141.3363,141.5064,99.8692' })
  })
  it('is asked for when the text has none', () => {
    for (const text of ['SKEW_PROFILE LOAD=calilantern', 'XY=141.3363,141.5064,99.8692', 'RESET_SKEW'])
      expect(readSkewLine(text)).toEqual({ error: 'Paste the line that starts with SET_SKEW.' })
  })
})

describe('VO_SKEW_PROFILE', () => {
  it('saves the lengths as they were pasted, and quotes every name', () => {
    const read = readSkewLine(REPORTED)
    expect('lengths' in read && saveSkew(' Calilantern "ASA" ', read.lengths)).toBe(`VO_SKEW_PROFILE SAVE="Calilantern \\"ASA\\"" ${REPORTED.slice('SET_SKEW '.length)}`)
    expect(chooseSkew('1e5')).toBe('VO_SKEW_PROFILE USE="1e5"')
    expect(misreadGcodeNumber(chooseSkew('1e5'))).toBeNull()
    expect(chooseSkew('')).toBe('VO_SKEW_PROFILE OFF=1')
    expect(removeSkew('PLA')).toBe('VO_SKEW_PROFILE REMOVE="PLA"')
  })
})

describe('the note during a print', () => {
  it('shows once the choice differs from what the print was given', () => {
    expect(skewPrintNote({ profile: 'PLA', print_profile: null, print_factors: [] })).toBeNull()
    expect(skewPrintNote({ profile: 'PLA', print_profile: 'PLA', print_factors: [0.001, 0, 0] })).toBeNull()
    expect(skewPrintNote({ profile: 'ASA', print_profile: 'PLA' })).toEqual(['This print keeps PLA.', 'The next print uses ASA.'])
    expect(skewPrintNote({ profile: '', print_profile: 'PLA' })).toEqual(["This print keeps PLA.", "The next print isn't corrected."])
    expect(skewPrintNote({ profile: 'ASA', print_profile: '' })).toEqual(["This print isn't corrected.", 'The next print uses ASA.'])
    expect(skewPrintNote({ profile: '', print_profile: null, print_factors: [0.001, 0, 0] })).toEqual(["This print keeps its correction.", "The next print isn't corrected."])
  })
})

describe('fmtDegrees', () => {
  it('shows two decimals and no minus on zero', () => expect([-0.0689, 0.0172, -0.0038].map(fmtDegrees)).toEqual(['−0.07°', '0.02°', '0.00°']))
})
