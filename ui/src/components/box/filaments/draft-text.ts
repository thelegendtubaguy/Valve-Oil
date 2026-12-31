// How a filament's values are called and shown, in its editor and where two printers' are compared.
import type { DraftField, FilamentDraft } from '../../../state/filament-library-model'
import { t, type MessageKey } from '../../../i18n'

const LABELS: Record<DraftField, MessageKey> = {
  vendor: 'box.picker.brand',
  name: 'common.filament',
  type: 'box.filaments.edit.type',
  nozzleMin: 'box.filaments.edit.nozzle_min',
  nozzleMax: 'box.filaments.edit.nozzle_max',
  boxMax: 'box.filaments.edit.box_max',
  chamber: 'common.chamber',
  support: 'box.filaments.edit.support',
  boxDryTemp: 'box.filaments.edit.box_dry_temp',
  boxDryHours: 'box.filaments.edit.box_dry_hours',
  bedDryTemp: 'box.filaments.edit.bed_dry_temp',
  bedDryHours: 'box.filaments.edit.bed_dry_hours',
}

export const draftLabel = (field: DraftField) => t(LABELS[field])

export const draftValue = (field: DraftField, value: FilamentDraft[DraftField]): string =>
  typeof value === 'boolean' ? (value ? t('common.yes') : t('common.no'))
  : value == null ? '–'
  : field.endsWith('Hours') ? `${value} ${t('common.hours_unit')}`
  : typeof value === 'number' ? `${value} °C`
  : value
