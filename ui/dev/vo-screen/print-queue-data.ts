// The made-up queue the print queue mockups show.
import { STAND } from './thumbs'

export const CLIP = '/dev/vo-screen/thumb-clip.svg'
export const HOOK = '/dev/vo-screen/thumb-hook.svg'

export type Used = { slot: string; name: string; color: string }
export const WHITE: Used = { slot: '1B', name: 'QIDI PLA Matte', color: '#f2f2f2' }
export const BLACK: Used = { slot: '1A', name: 'QIDI PLA Matte', color: '#2b2f36' }
export const ORANGE: Used = { slot: '1C', name: 'Polymaker PETG', color: '#f2803a' }
export type Queued = { name: string; thumb: string; line: string; used: Used[]; copies?: number; warn?: string }
export const QUEUE: Queued[] = [
  { name: 'headphone_stand', thumb: STAND, line: '4 h 46 m · 122 g', used: [WHITE, ORANGE] },
  { name: 'cable_clip', thumb: CLIP, line: '38 min · 14 g', used: [BLACK], copies: 3 },
  { name: 'wall_hook', thumb: HOOK, line: '1 h 12 m · 41 g', used: [ORANGE], warn: '1C may run out' },
]
