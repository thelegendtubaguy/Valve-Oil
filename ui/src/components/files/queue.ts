// Adding prints to the queue, shared by the print dialog, Files, and History: which slots a print is queued with, and
// a file's details read again where they lack what the queue needs.
import { matchQidiBoxSlots, qidiBoxFileTools } from '../../qidi/qidi-box'
import { filamentLists, sharedBox } from '../../state/box'
import { boxMetadata } from '../../state/file-tools'
import { fetchMeta, rescanMeta, type FileMeta } from '../../state/files'
import { metaOfPlates } from '../../state/plates'
import { queueCommands } from '../../state/print-queue'
import { sourceSlots, sourcesOk, type PrintSourceContext, type PrintSources } from '../../state/print-sources'
import { printer } from '../../state/printer'
import { displayName } from '../../lib/format'
import { record } from '../../lib/json'
import { t } from '../../i18n'
import { toast } from '../toast'

const toolsOf = (meta: FileMeta) => qidiBoxFileTools(boxMetadata(meta))

// Files already rescanned, so a file Moonraker still can't read is rescanned once.
const rescanned = new Set<string>()

async function rescanOnce(filename: string): Promise<FileMeta | null> {
  if (rescanned.has(filename)) return null
  rescanned.add(filename)
  // Without it the details stay as they are.
  return rescanMeta(filename).catch(() => null)
}

/**
 * The file's details read again, or null when they say enough. Older metadata may not name the tools a file uses, or
 * how much each of several takes.
 */
export async function completeMeta(filename: string, meta: FileMeta): Promise<FileMeta | null> {
  const { named, tools } = toolsOf(meta)
  return named && (tools.length < 2 || Array.isArray(meta.filament_weights)) ? null : rescanOnce(filename)
}

/**
 * Whether a print from the queue would use the Box, which is Use QIDI Box as the operator left it. A print from the
 * external spool turns it off until the print ends, and a runout that goes on from a Box slot turns it on.
 */
export function boxLeftOn(variables: Record<string, unknown>, enabled: boolean): boolean {
  const on = (name: string) => ['1', 'true'].includes(String(variables[name] ?? '').trim().toLowerCase())
  return enabled ? !on('vo_box_on_for_runout') : on('vo_box_off_for_external_tool')
}

/**
 * Each tool's slot as the queue takes it, null for one still to be chosen. A file that doesn't name its tools lists
 * more than it may use, so once one has a slot the others are left out, as Start does.
 */
export function queueSlots(context: PrintSourceContext): PrintSources {
  const { hasBox, enabled, fileTools, sources } = context
  if (!hasBox || !enabled || !fileTools) return {}
  if (!fileTools.named && sourcesOk(context)) return Object.fromEntries(sourceSlots(context))
  return Object.fromEntries(fileTools.tools.map(({ tool }) => [tool, sources[tool] ?? null]))
}

/** The slots that match a file, as the print dialog would first show them. */
async function matchedSlots(filename: string): Promise<PrintSources> {
  const state = printer.get()
  const { boxCount, enabled, slots } = sharedBox(state, filamentLists.get())
  if (!boxCount || !boxLeftOn(record(state.status.save_variables?.variables), enabled)) return {}
  let meta = await fetchMeta(filename)
  if (meta && !toolsOf(meta).named) meta = (await rescanOnce(filename)) ?? meta
  return matchQidiBoxSlots(toolsOf(metaOfPlates(meta) ?? { filename }).tools, slots)
}

/** Adds one copy of each file to the end of the queue, in order. Stops at the first the printer refuses. */
export async function queueFiles(files: string[]) {
  let added = 0
  try {
    for (const file of files) {
      await queueCommands.add(file, { slots: await matchedSlots(file) })
      added++
    }
  } finally {
    if (added) toast(files.length === 1 ? t('queue.added', { name: displayName(files[0]) }) : t('queue.added_files', { count: added }))
  }
}
