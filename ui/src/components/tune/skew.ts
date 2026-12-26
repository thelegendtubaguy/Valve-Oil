// Tune → Skew's rules (Valve Oil's vo_skew), kept apart from the page so they can be tested. The printer refuses the
// same lines with the same messages; fixtures/skew/lines.json holds both to that.
import { t } from '../../i18n'

export const PLANES = ['xy', 'xz', 'yz'] as const
type Plane = (typeof PLANES)[number]
/** Each plane's skew, in degrees. */
export type Skew = Record<Plane, number>
export type SkewProfile = Skew & { name: string; removable: boolean }
export type SkewStatus = {
  profiles?: SkewProfile[]
  /** The profile prints use, "" for Off. */
  profile?: string
  /** The one the running print was given, "" for Off, and null before its prime line ends or with no print. */
  print_profile?: string | null
  print_factors?: number[]
}

/** The most skew a plane may have, degrees, and the longest name, as vo_skew has them. */
const MAX_DEGREES = 1
export const LONGEST_NAME = 40

const LENGTH = /^[+-]?(\d+\.?\d*|\.\d+)$/

/** Klipper's calc_skew_factor in degrees, or null for lengths no part has. */
function skewDegrees([ac, bd, ad]: number[]) {
  const side = Math.sqrt(2 * ac * ac + 2 * bd * bd - 4 * ad * ad) / 2
  const factor = Math.tan(Math.PI / 2 - Math.acos((ac * ac - side * side - ad * ad) / (2 * side * ad)))
  return Number.isFinite(factor) ? (factor * 180) / Math.PI : null
}

/** What a pasted SET_SKEW line gives: each plane's skew, and its lengths as VO_SKEW_PROFILE takes them, or why it can't be right. */
export function readSkewLine(text: string): { skew: Skew; lengths: string } | { error: string } {
  const line = /^[ \t]*SET_SKEW\b([^\r\n;]*)/im.exec(text)
  if (!line) return { error: t('tune.skew.not_a_line') }
  const skew: Skew = { xy: 0, xz: 0, yz: 0 }
  const lengths: string[] = []
  const params = new Map(line[1].replace(/\s*([,=])\s*/g, '$1').trim().split(/\s+/).map((word) => word.split('=', 2) as [string, string?]).map(([key, value]) => [key.toLowerCase(), value]))
  for (const plane of PLANES) {
    const value = params.get(plane)
    if (!value) continue
    const name = plane.toUpperCase()
    const words = value.split(',')
    const numbers = words.map(Number)
    const degrees = words.length === 3 && words.every((w) => LENGTH.test(w)) && numbers.every((n) => n > 0) ? skewDegrees(numbers) : null
    if (degrees == null) return { error: t('tune.skew.impossible', { plane: name }) }
    if (Math.abs(degrees) > MAX_DEGREES) return { error: t('tune.skew.too_much', { plane: name, degrees: Math.abs(degrees).toFixed(2), max: MAX_DEGREES }) }
    skew[plane] = degrees
    lengths.push(`${name}=${value}`)
  }
  return lengths.length ? { skew, lengths: lengths.join(' ') } : { error: t('tune.skew.no_plane') }
}

/** A plane's skew as the page shows it, such as −0.07°. */
export function fmtDegrees(degrees: number) {
  const text = Math.abs(degrees).toFixed(2)
  return `${degrees < 0 && Number(text) ? '−' : ''}${text}°`
}

/** Two sentences, what a running print keeps and what the next one uses, once the choice differs from the print's own. */
export function skewPrintNote({ profile = '', print_profile, print_factors = [] }: SkewStatus) {
  // A print resumed after a power loss keeps its correction when its profile is gone.
  const unnamed = print_profile == null && print_factors.length > 0
  if (!unnamed && (print_profile == null || print_profile === profile)) return null
  const now = unnamed ? t('tune.skew.print_unnamed') : print_profile ? t('tune.skew.print_keeps', { name: print_profile }) : t('tune.skew.print_off')
  return [now, profile ? t('tune.skew.next_uses', { name: profile }) : t('tune.skew.next_off')]
}

// Always quoted, so a name such as 1e5 isn't taken for a number.
const quoted = (name: string) => `"${name.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`
export const saveSkew = (name: string, lengths: string) => `VO_SKEW_PROFILE SAVE=${quoted(name.trim())} ${lengths}`
export const removeSkew = (name: string) => `VO_SKEW_PROFILE REMOVE=${quoted(name)}`
export const chooseSkew = (name: string) => (name ? `VO_SKEW_PROFILE USE=${quoted(name)}` : 'VO_SKEW_PROFILE OFF=1')
