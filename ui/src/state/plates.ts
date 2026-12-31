// A `.3mf` with several plates, as a slicer sends for all of them. Its metadata is the first plate's, and `vo_plates` has
// what each one prints (`installer/runtime/moonraker_used_extruders.py`). The VO screen has the same in Rust
// (`data/job.rs`).
import { joinPath, parentOf } from '../components/files/fs'
import type { FileMeta } from './files'

/**
 * What the plate Klipper's `print_stats.plateindex` names prints: the file's own metadata, but for a `.3mf` with
 * several plates (`vo_plates`), whose metadata is the first one's. As FileMeta::plate in the VO screen.
 */
export function metaOfPlate<M extends FileMeta | null | undefined>(meta: M, index: unknown): M | FileMeta {
  const plates = Array.isArray(meta?.vo_plates) ? (meta.vo_plates as Record<string, unknown>[]) : []
  const plate = plates.find((p) => String(p?.index) === String(index))
  if (!meta || !plate) return meta
  const thumbnails = meta.thumbnails?.map((thumb) => ({ ...thumb, relative_path: joinPath(parentOf(thumb.relative_path), `plate_${plate.index}.png`) }))
  return { ...meta, ...plate, thumbnails } as FileMeta
}

/** How many plates a print of the whole file prints. */
export const plateCount = (meta: FileMeta | null | undefined) => (Array.isArray(meta?.vo_plates) ? Math.max(1, meta.vo_plates.length) : 1)

/** What every plate of the file prints together: the times and filament added up, for a print of the whole file. */
export function metaOfPlates<M extends FileMeta | null | undefined>(meta: M): M | FileMeta {
  if (!meta || plateCount(meta) < 2) return meta
  const plates = meta.vo_plates as Partial<FileMeta & { used_extruders: number[]; filament_weights: number[] | null }>[]
  const sum = (key: 'estimated_time' | 'filament_total' | 'filament_weight_total') => (plates.every((p) => typeof p[key] === 'number') ? plates.reduce((n, p) => n + p[key]!, 0) : undefined)
  const weights = plates.map((p) => p.filament_weights)
  return {
    ...meta,
    estimated_time: sum('estimated_time'),
    filament_total: sum('filament_total'),
    filament_weight_total: sum('filament_weight_total'),
    used_extruders: [...new Set(plates.flatMap((p) => p.used_extruders ?? []))].sort((a, b) => a - b),
    filament_weights: weights.every((w) => Array.isArray(w)) ? Array.from({ length: Math.max(...weights.map((w) => w.length)) }, (_, tool) => weights.reduce((n, w) => n + (w[tool] ?? 0), 0)) : null,
  } as FileMeta
}
