// The current layer's paths while following a print, built a piece at a time. buildLayerPaths (the fork's) builds a
// layer from its first move to the one printing, so following a print rebuilt the whole layer on every status update,
// a cost that grows with the layer. This runs the same loop, keeping its state between calls, so each update adds
// only the moves printed since. The path text is exactly buildLayerPaths' for the same range, and each group's
// Path2D is extended with the new piece rather than parsed again.
import { formatCoordinate, groupPrefixes, moveToSVGPath, rangeBucket } from './gcode-preview'
import { MoveFlags, type BuildLayerPathsOptions, type LayerPaths, type MoveStore, type Point } from './types'

const TRAVELING = -1

/** The new path text of one group since the last call: `start` begins a new path, else it carries on from `from`. */
export type PathPiece = { key: string; text: string; from: string | null }

export class LayerPathBuilder {
  /** The last move taken in. */
  end: number
  private readonly prefix: string
  private x: number
  private y: number
  private activeGroup = TRAVELING
  private currentTool = 0
  private readonly moves: string[]
  private readonly groups = new Map<number, string[]>()
  private activePath: string[] = []
  private readonly retractions: Point[] = []
  private readonly unretractions: Point[] = []
  // Where each group's text, and the travel text, ends. A piece that doesn't start with M carries on from there.
  private readonly ends = new Map<string, string>()
  // Where each text ended before the last call's pieces.
  private endBefore: Map<string, string>

  constructor(
    private readonly store: MoveStore,
    readonly start: number,
    private readonly options: BuildLayerPathsOptions = {},
  ) {
    const startIndex = Math.min(start, store.length - 1)
    this.x = startIndex >= 0 ? store.x[startIndex] : 0
    this.y = startIndex >= 0 ? store.y[startIndex] : 0
    this.prefix = groupPrefixes[options.colorBy ?? 'tool']
    this.moves = options.includeMoves ? [`M${formatCoordinate(this.x)},${formatCoordinate(this.y)}`] : []
    if (options.includeMoves) this.ends.set('moves', `${formatCoordinate(this.x)},${formatCoordinate(this.y)}`)
    this.endBefore = new Map(this.ends)
    this.end = Math.max(0, start) - 1
  }

  /** Takes in moves up to `endMove` (from where the last call stopped), returning each group's new text. */
  advance(endMove: number): PathPiece[] {
    const { includeExtrusions = true, includeMoves = false, includeRetractions = false, includeTools = false, colorBy = 'tool', speedRange, fanRange } = this.options
    const { tool, role, speed, fan, flags: moveFlags, length } = this.store
    const before = new Map<string, number>()
    const mark = (key: string, arr: string[]) => !before.has(key) && before.set(key, arr.length)
    if (includeMoves) mark('moves', this.moves)
    const last = Math.min(endMove, length - 1)
    for (let index = this.end + 1; index <= last; index++) {
      if (includeTools) this.currentTool = tool[index]
      const flags = moveFlags[index]
      if ((flags & MoveFlags.Extruding) !== 0) {
        if (includeRetractions && this.activeGroup === TRAVELING) this.unretractions.push({ x: formatCoordinate(this.x), y: formatCoordinate(this.y) })
        let group: number
        switch (colorBy) {
          case 'role':
            group = role[index]
            break
          case 'speed':
            group = rangeBucket(speed[index], speedRange)
            break
          case 'fan':
            group = rangeBucket(fan[index], fanRange)
            break
          default:
            group = this.currentTool
        }
        if (includeExtrusions) {
          if (this.activeGroup !== group) {
            this.activePath = this.groups.get(group) ?? []
            this.groups.set(group, this.activePath)
            mark(`${this.prefix}${group}`, this.activePath)
            this.activePath.push(`M${formatCoordinate(this.x)},${formatCoordinate(this.y)}`)
          } else mark(`${this.prefix}${group}`, this.activePath)
          this.activePath.push(moveToSVGPath(this.store, index, this.x, this.y))
          this.ends.set(`${this.prefix}${group}`, `${formatCoordinate(this.store.x[index])},${formatCoordinate(this.store.y[index])}`)
        }
        this.activeGroup = group
      } else {
        if (includeMoves) {
          if (this.activeGroup !== TRAVELING) this.moves.push(`M${formatCoordinate(this.x)},${formatCoordinate(this.y)}`)
          this.moves.push(moveToSVGPath(this.store, index, this.x, this.y))
          this.ends.set('moves', `${formatCoordinate(this.store.x[index])},${formatCoordinate(this.store.y[index])}`)
        }
        this.activeGroup = TRAVELING
        if (includeRetractions && (flags & MoveFlags.Retracting) !== 0) this.retractions.push({ x: formatCoordinate(this.x), y: formatCoordinate(this.y) })
      }
      this.x = this.store.x[index]
      this.y = this.store.y[index]
    }
    const from = new Map(this.ends)
    this.end = Math.max(this.end, endMove)
    const pieces: PathPiece[] = []
    for (const [key, n] of before) {
      const arr = key === 'moves' ? this.moves : this.groups.get(Number(key.slice(this.prefix.length)))!
      if (arr.length === n) continue
      pieces.push({ key, text: arr.slice(n).join(''), from: n === 0 ? null : (this.endBefore.get(key) ?? null) })
    }
    this.endBefore = from
    return pieces
  }

  /** A group's whole text so far ('moves' for travel). */
  text(key: string): string {
    return (key === 'moves' ? this.moves : (this.groups.get(Number(key.slice(this.prefix.length))) ?? [])).join('')
  }

  /** The marks and toolhead of the moves taken in so far, without joining the path text. */
  marks(): Pick<LayerPaths, 'retractions' | 'unretractions' | 'toolhead' | 'tool'> {
    return { retractions: [...this.retractions], unretractions: [...this.unretractions], toolhead: { x: formatCoordinate(this.x), y: formatCoordinate(this.y) }, tool: `T${this.currentTool}` }
  }

  /** What buildLayerPaths gives for the moves taken in so far. */
  paths(): LayerPaths {
    const extrusions: Record<string, string> = {}
    for (const [group, path] of this.groups) extrusions[`${this.prefix}${group}`] = path.join('')
    return {
      extrusions,
      moves: this.moves.join(''),
      retractions: [...this.retractions],
      unretractions: [...this.unretractions],
      toolhead: { x: formatCoordinate(this.x), y: formatCoordinate(this.y) },
      tool: `T${this.currentTool}`,
    }
  }
}

/** A piece's text as a path of its own, which starts at its group's end when it carries on from there. */
export const pieceText = (p: PathPiece) => (p.from != null && !p.text.startsWith('M') ? `M${p.from}${p.text}` : p.text)
