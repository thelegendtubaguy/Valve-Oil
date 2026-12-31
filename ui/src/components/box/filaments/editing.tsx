// Adding, editing, deleting, importing, and exporting filaments: the buttons in the Filaments page's header, what each
// filament's buttons do, and the dialogs they open. The operator adds, duplicates, and edits filaments, resets edited
// ones, and deletes their own and retired ones unless a slot uses them. A file in QIDI's format, such as one exported
// from another printer, can be imported.
import { useMemo, useRef, useState, type ReactNode } from 'react'
import { Download, EllipsisVertical, Plus, Upload } from 'lucide-react'
import { confirm, confirmDelete, MenuButton } from '../../ui'
import { toast } from '../../toast'
import { errorText, saveBlob } from '../../../lib/browser'
import { qidiBoxSlotLabel } from '../../../qidi/qidi-box'
import {
  baseFilament,
  draftOf,
  entryOf,
  followingOwnId,
  fullName,
  importItems,
  libraryQidiShape,
  parseQidiShape,
  sameValues,
  VoFilamentsError,
  type FilamentDraft,
  type FilamentImportItem,
  type VoFilament,
  type VoFilamentEntry,
} from '../../../state/filament-library-model'
import { deleteFilament, resetFilament, saveFilament, saveFilaments, useFilamentLibrary, useNozzleLimit } from '../../../state/filament-library'
import { printerHost } from '../../../state/peers'
import { useUiSetting } from '../../settings/fluidd'
import { FilamentEditDialog } from './FilamentEditDialog'
import { FilamentImportDialog } from './FilamentImportDialog'
import { t, type MessageKey } from '../../../i18n'

/** The editor: the filament edited, or for a new one the entry it takes the values the form doesn't show from. */
type Editor = { filament: VoFilament | null; draft: FilamentDraft; base?: VoFilamentEntry }

export type FilamentEditing = {
  busy: boolean
  edit: (f: VoFilament) => void
  duplicate: (f: VoFilament) => void
  remove: (f: VoFilament) => void
  /** The page header's buttons, or nothing for a library that can't be read. */
  buttons: ReactNode
  dialogs: ReactNode
}

const slotList = (slots: number[]) => slots.map(qidiBoxSlotLabel).join(', ')
const sortedSet = (values: string[]) => [...new Set(values)].filter(Boolean).sort((a, b) => a.localeCompare(b))

export function useFilamentEditing(): FilamentEditing {
  const maxTemp = useNozzleLimit()
  const { library, unavailable, busy } = useFilamentLibrary()
  const [instanceName] = useUiSetting('general.instanceName')
  const [editor, setEditor] = useState<Editor | null>(null)
  const [imported, setImported] = useState<FilamentImportItem[] | null>(null)
  const file = useRef<HTMLInputElement>(null)

  const filaments = useMemo(() => library?.filaments ?? [], [library])
  const drafts = useMemo(() => filaments.map((f) => draftOf(f.name, f.entry)), [filaments])
  const vendors = useMemo(() => sortedSet(drafts.map((d) => d.vendor)), [drafts])
  const types = useMemo(() => sortedSet(drafts.map((d) => d.type)), [drafts])

  const failed = (key: MessageKey, name: string, e: unknown) => toast(t(key, { name, error: errorText(e) }), 'error')

  const add = () => {
    const base = baseFilament(filaments, 'PLA')
    const draft = base ? draftOf(base.name, base.entry) : draftOf('', {})
    setEditor({ filament: null, draft: { ...draft, vendor: '', name: '' } })
  }
  const edit = (f: VoFilament) => setEditor({ filament: f, draft: draftOf(f.name, f.entry) })
  // The copy's name goes into the library, which QIDI's touchscreen shows too: keep it English. i18n-ignore
  const duplicate = (f: VoFilament) => setEditor({ filament: null, draft: { ...draftOf(f.name, f.entry), name: `${draftOf(f.name, f.entry).name} (copy)` }, base: f.entry })

  const save = async (draft: FilamentDraft) => {
    if (!editor) return
    const name = fullName(draft)
    const f = editor.filament
    try {
      if (f) {
        const entry = entryOf(f.entry, draft, f.id)
        // Saving Valve Oil's own values back drops the edit, so later updates reach the filament again.
        if (f.name !== name || !sameValues(f.entry, entry)) await saveFilament(f.id, name, entry)
      } else {
        const base = editor.base ?? baseFilament(filaments, draft.type)?.entry ?? {}
        await saveFilament(null, name, entryOf(structuredClone(base), draft, library?.nextId ?? ''))
      }
      setEditor(null)
    } catch (e) {
      failed('box.filaments.save_failed', name, e)
    }
  }

  const reset = async (f: VoFilament) => {
    const ok = await confirm({ title: t('box.filaments.reset_title'), body: t('box.filaments.reset_body', { name: f.name }), confirm: t('common.reset'), danger: true })
    if (!ok) return
    try {
      await resetFilament(f)
      setEditor(null)
    } catch (e) {
      failed('box.filaments.reset_failed', f.name, e)
    }
  }

  const remove = async (f: VoFilament) => {
    const inUse = (slots: number[]) => toast(t('box.filaments.in_use', { name: f.name, slots: slotList(slots) }), 'error')
    if (f.inUse.length) return inUse(f.inUse)
    const ok = await confirmDelete(t('box.filaments.delete_title'), t('box.filaments.delete_body', { name: f.name }))
    if (!ok) return
    try {
      await deleteFilament(f)
    } catch (e) {
      if (e instanceof VoFilamentsError && e.code === 'in_use') inUse(e.slots)
      else failed('box.filaments.delete_failed', f.name, e)
    }
  }

  const exportList = () => {
    if (!library) return toast(t('box.filaments.export_failed'), 'error')
    const text = `${JSON.stringify(libraryQidiShape(library), null, 2)}\n`
    saveBlob(new Blob([text], { type: 'application/json' }), `valve-oil-filaments-${instanceName || printerHost() || 'printer'}.json`)
  }
  const importFile = async (picked: File | undefined) => {
    if (!picked || !library) return
    let shape = null
    try {
      shape = parseQidiShape(JSON.parse(await picked.text()))
    } catch {}
    if (!shape) return toast(t('box.filaments.not_a_list'), 'error')
    setImported(importItems(library, shape))
  }
  const doImport = async (names: string[]) => {
    if (!imported || !library) return
    // New filaments get the operator's next IDs, in order.
    const used = new Set(filaments.map((f) => f.id))
    let next = library.nextId
    const saves = imported
      .filter((item) => names.includes(item.name) && item.status !== 'invalid')
      .map((item) => {
        if (item.id) return { id: item.id, name: item.name, entry: { ...item.entry, filament_id: item.id } }
        const id = next ?? ''
        if (next) used.add(next)
        next = next ? followingOwnId(used, next) : null
        return { id: null, name: item.name, entry: { ...item.entry, filament_id: id } }
      })
    const stopped = await saveFilaments(saves)
    if (stopped) failed('box.filaments.save_failed', stopped.name, stopped.error)
    else setImported(null)
  }

  // Before the library loads its buttons are drawn and off, so the page doesn't move when it does.
  const off = busy || !library
  const pickFile = () => file.current?.click()
  const buttons = (library != null || !unavailable) && (
    <span className="flex items-center gap-2">
      <button className="btn max-sm:hidden" disabled={off} onClick={pickFile}>
        <Upload size={15} /> {t('box.filaments.import_button')}
      </button>
      <button className="btn max-sm:hidden" disabled={off} onClick={exportList}>
        <Download size={15} /> {t('box.filaments.export')}
      </button>
      <button className="btn btn-primary" disabled={off} onClick={add}>
        <Plus size={15} /> {t('common.add')}
      </button>
      <span className="sm:hidden">
        <MenuButton
          button={<EllipsisVertical size={17} />}
          label={t('app.nav.more')}
          items={[
            { icon: <Upload size={15} />, label: t('box.filaments.import_button'), onSelect: pickFile, disabled: off },
            { icon: <Download size={15} />, label: t('box.filaments.export'), onSelect: exportList, disabled: off },
          ]}
        />
      </span>
    </span>
  )
  const names = (except: VoFilament | null) => new Set(filaments.filter((f) => f !== except).map((f) => f.name))
  const dialogs = (
    <>
      <input ref={file} type="file" accept={/iPad|iPhone|iPod/.test(navigator.userAgent) ? undefined : '.json'} hidden onChange={(e) => (importFile(e.target.files?.[0]), (e.target.value = ''))} />
      {editor && (
        <FilamentEditDialog
          filament={editor.filament}
          initial={editor.draft}
          names={names(editor.filament)}
          vendors={vendors}
          types={types}
          maxTemp={maxTemp}
          busy={busy}
          onSave={save}
          onReset={() => editor.filament && void reset(editor.filament)}
          onClose={() => setEditor(null)}
        />
      )}
      {imported && <FilamentImportDialog items={imported} busy={busy} onImport={doImport} onClose={() => setImported(null)} />}
    </>
  )
  return { busy, edit, duplicate, remove: (f) => void remove(f), buttons, dialogs }
}
