// What differs between two items that look the same, as the operator knows the values.
import { DRAFT_FIELDS, draftDifferences, draftOf } from '../../state/filament-library-model'
import { NOTIFY_EVENTS } from '../../state/notify-model'
import type { Answer, Question, QuestionKind } from '../../state/peers-model'
import { canKeepBoth } from '../../state/peers-model'
import { num, record, strings, text } from '../../lib/json'
import { listAnd } from '../../state/box-model'
import { draftLabel, draftValue } from '../box/filaments/draft-text'
import { targetLabel, targetUnit } from '../settings/Presets'
import type { PresetValue } from '../../state/presets'
import { t, type MessageKey } from '../../i18n'

type Item = Question['mine']
export type Difference = { label: string; mine: string; theirs: string }

const yes = (value: unknown) => (value === true ? t('common.yes') : t('common.no'))

function presetTarget(item: Item, key: string): string {
  const value = record(record(item.values)[key])
  const target = num(value.value)
  if (value.active !== true || target == null) return '–'
  const unit = targetUnit(value.type as PresetValue['type'])
  return unit === '%' ? `${target}%` : `${target} ${unit}`
}

const notifyEvents = (item: Item) => {
  const events = strings(item.events)
  return listAnd(NOTIFY_EVENTS.filter((e) => events.includes(e)).map((e) => t(`settings.notifications.event.${e}` as MessageKey))) || '–'
}

/** The rows a kind can show, before those that are the same on both are left out. */
function rows(kind: QuestionKind, mine: Item, theirs: Item): Difference[] {
  if (kind === 'filaments') {
    const [a, b] = [mine, theirs].map((item) => draftOf(text(item.name), record(item.entry)))
    const differ = draftDifferences(a, b)
    return DRAFT_FIELDS.filter((k) => differ.includes(k)).map((k) => ({ label: draftLabel(k), mine: draftValue(k, a[k]), theirs: draftValue(k, b[k]) }))
  }
  const row = (label: string, of: (item: Item) => string): Difference => ({ label, mine: of(mine), theirs: of(theirs) })
  if (kind === 'presets') {
    const targets = [...new Set([...Object.keys(record(mine.values)), ...Object.keys(record(theirs.values))])]
    // i18n-ignore: G-code is the same in every language
    return [...targets.map((key) => row(targetLabel(key), (item) => presetTarget(item, key))), row('G-code', (item) => text(item.gcode).trim() || '–')]
  }
  return [
    row(t('printers.settings.address'), (item) => text(item.address)),
    row(t('settings.notifications.events'), notifyEvents),
    row(t('settings.notifications.photo'), (item) => yes(item.photo)),
  ]
}

export const differences = (kind: QuestionKind, { mine, theirs }: Question) => rows(kind, mine, theirs).filter((d) => d.mine !== d.theirs)

// ---- the answers ----

/** `join` is for items that are the same on both, where whose values stay makes no difference. */
export type Pick = 'join' | 'mine' | 'theirs' | 'keep' | ''

export const itemName = (q: Question) => text(q.mine.name) || text(q.theirs.name)

/** What can be picked for a question. */
export function picks(q: Question): Exclude<Pick, ''>[] {
  const one = q.same ? (['join'] as const) : (['mine', 'theirs'] as const)
  return [...(q.join ? one : []), ...(canKeepBoth(q) ? (['keep'] as const) : [])]
}

/** Identical items are joined unless something else is picked. The others wait for a choice. */
export const presetPick = (q: Question): Pick => (q.same && q.join ? 'join' : '')

/** A printer can't have two filaments of one name. */
export const needsName = (kind: QuestionKind) => kind === 'filaments'

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase()
export const nameTaken = (q: Question, name: string) => !name.trim() || same(name, text(q.mine.name)) || same(name, text(q.theirs.name))

/** The answer to send, or null while there is none. */
export function answerOf(kind: QuestionKind, q: Question, pick: Pick, name: string): Answer | null {
  if (!pick) return null
  if (pick !== 'keep') return { id: q.id, join: pick === 'theirs' ? 'theirs' : 'mine' }
  if (!needsName(kind)) return { id: q.id, keep: true }
  return nameTaken(q, name) ? null : { id: q.id, keep: true, name: name.trim() }
}
