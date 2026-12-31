import { expect, it } from 'vitest'
import { digitsText, parseAlert, parsePeers, parseQuestions, questionCount, wholeGroup } from './peers-model'

const plus5 = { id: 'p5', name: 'Plus 5', model: 'plus5', address: '192.168.1.51' }

it('reads the state', () => {
  const peers = parsePeers({
    id: 'm4', name: 'Garage', model: 'max4', state: 'printing', progress: 0.4, color: '#F0B158',
    share: { filaments: true, alerts: false },
    printers: [{ ...plus5, online: true, state: 'paused', progress: 0.9, color: null, update_needed: { kinds: ['spools'], printer: 'p5' } }],
    found: [{ id: 's5', name: '', model: 'smart5', address: '192.168.1.52', offer: true }],
    pairing: { side: 'asked', printer: plus5, group: ['Q2'], digits: '123456' },
    ended: { reason: 'declined', printer: 'Plus 5' },
    questions: { filaments: 2, presets: 0 },
    not_shared: [{ kind: 'notifications', name: 'Chat', reason: 'full' }],
  })!
  expect(peers).toMatchObject({ id: 'm4', name: 'Garage', model: 'Max 4', state: 'printing', progress: 0.4, color: '#f0b158', share: { filaments: true, alerts: false } })
  expect(peers.printers[0]).toMatchObject({ name: 'Plus 5', online: true, state: 'paused', updateNeeded: { kinds: ['spools'], printer: 'p5' } })
  // A printer without a name goes by its model.
  expect(peers.found[0]).toMatchObject({ name: 'Smart 5', offer: true })
  expect(wholeGroup(peers, peers.pairing!)).toEqual(['Garage', 'Plus 5', 'Q2'])
  expect(peers.ended).toEqual({ reason: 'declined', printer: 'Plus 5' })
  expect(questionCount(peers)).toBe(2)
  expect(peers.questions).toEqual({ filaments: 2 })
})

it('takes the state of an earlier or a later release', () => {
  // The menu asks the first printer, whatever its release.
  expect(parsePeers({ id: 'm4' })).toMatchObject({ id: 'm4', state: null, progress: null, share: {}, printers: [], found: [], pairing: null, ended: null, questions: {}, notShared: [] })
  const later = parsePeers({ id: 'm4', name: 'Max 4', model: 'max9', state: 'dreaming', share: { filaments: true, macros: true }, ended: { reason: 'moon', printer: 'Plus 5' }, questions: { macros: 3 }, printers: [plus5, null, { name: 'no ID' }], more: {} })!
  expect(later).toMatchObject({ model: 'max9', state: null, share: { filaments: true }, ended: { reason: null, printer: 'Plus 5' }, questions: {} })
  expect(later.printers).toEqual([expect.objectContaining({ id: 'p5', online: false, updateNeeded: null })])
  for (const value of [null, 'x', [], {}, { name: 'no ID' }]) expect(parsePeers(value)).toBeNull()
})

it('reads what waits on a printer, and a print on its way here', () => {
  const read = (more: object) => parsePeers({ id: 'm4', printers: [{ ...plus5, online: true, queue: { count: 3, rev: 'r1' } }], ...more })!
  expect(read({ share: { queue: false } })).toMatchObject({ share: { queue: false }, take: null, printers: [{ queue: { count: 3, rev: 'r1' } }] })
  expect(parsePeers({ id: 'm4', printers: [plus5] })!.printers[0].queue).toBeNull()
  const take = { printer: 'p5', name: 'Garage', file: 'a.gcode', stage: 'failed', progress: 0.5, reason: 'refused', message: 'why' }
  expect(read({ take }).take).toEqual({ name: 'Garage', file: 'a.gcode', stage: 'failed', progress: 0.5, reason: 'refused', message: 'why' })
  expect(read({ take: { ...take, reason: 'moon' } }).take?.reason).toBeNull()
  expect(read({ take: { ...take, stage: 'dreaming' } }).take).toBeNull()
})

it('shows a pairing before its digits are known', () => {
  expect(parsePeers({ id: 'm4', pairing: { side: 'asking', printer: plus5, digits: null } })!.pairing).toMatchObject({ side: 'asking', digits: '' })
})

it('splits the digits as both printers show them', () => expect(digitsText('604218')).toBe('604 218'))

it('reads alerts and questions, leaving out what it cannot show', () => {
  const alert = { id: 'a', printer: 'p5', name: 'Plus 5', event: 'failed', message: 'why' }
  expect(parseAlert({ ...alert, active: true })).toEqual({ alert, active: true })
  expect(parseAlert({ ...alert, active: false })?.active).toBe(false)
  expect(parseAlert({ ...alert, event: 'exploded' })).toBeNull()
  expect(parseQuestions({ questions: [{ id: 'q', mine: { name: 'A' }, theirs: { name: 'A' }, same: true, printer: 'p5' }, { id: 'broken' }] })).toHaveLength(1)
  expect(parseQuestions(null)).toEqual([])
})
