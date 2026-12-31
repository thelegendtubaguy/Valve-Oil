// What the Box flows' list and replay call things.
import { t, type MessageKey } from '../../../i18n'
import { qidiBoxSlotLabel } from '../../../qidi/qidi-box'
import type { FlowKind, FlowResult } from './record'
import type { MoveName, Stop } from './replay'

export const kindLabel = (kind: FlowKind) => t(`flows.kinds.${kind}` as MessageKey)
export const resultLabel = (result: FlowResult) => t(`flows.results.${result}` as MessageKey)
export const moveLabel = (name: MoveName) => t(`flows.replay.names.${name}` as MessageKey)
export const resultTone = (result: FlowResult) => (result === 'done' ? 'good' : result === 'recovered' ? 'warn' : result === 'stopped' ? 'muted' : 'bad')

const STEPS = ['heat', 'cut', 'unload', 'load', 'wipe', 'purge', 'eject', 'bite']
/** A step such as BOX_LOAD or EXT_HEAT, or its own name when it's one this page doesn't know. */
export function stepLabel(step: string): string {
  const name = step.replace(/^(BOX|EXT)_/, '').toLowerCase()
  return STEPS.includes(name) ? t(`flows.replay.steps.${name}` as MessageKey) : step
}

/** The slot, or both of a change between two. */
export function slotsLabel({ slot, from }: { slot: number | null; from: number | null }): string {
  // An unload's record names its slot as both.
  const known = [...new Set([from, slot])].filter((s): s is number => s != null).map(qidiBoxSlotLabel)
  return known.length === 2 ? t('flows.from_to', { from: known[0], to: known[1] }) : (known[0] ?? '')
}

export const mm = (value: number) => Math.round(Math.abs(value)).toString()
/** How fast a move went, or null for one that took no time. */
export const speedLabel = ({ speed, average }: Pick<Stop, 'speed' | 'average'>) => speed && t(average ? 'flows.replay.speed_average' : 'flows.replay.speed_value', { speed: seconds(speed) })
export const seconds = (value: number) => (value < 9.95 ? value.toFixed(1) : Math.round(value).toString())
