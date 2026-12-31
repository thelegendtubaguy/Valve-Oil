// A file's tools as the Box matches them, from its metadata.
import type { QidiBoxFileMetadata } from '../qidi/qidi-box'
import type { FileMeta } from './files'

// Upstream Moonraker reports filament_type as one ';'-separated string; the Box matcher wants one entry per filament.
export function boxMetadata(meta: FileMeta): QidiBoxFileMetadata {
  const split = (v: unknown) => (typeof v === 'string' ? v.split(';').map((x) => x.trim()) : Array.isArray(v) ? v.map(String) : undefined)
  return { ...(meta as QidiBoxFileMetadata), filament_type: split(meta.filament_type) }
}
