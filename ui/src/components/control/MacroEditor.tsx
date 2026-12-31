import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Play, Save, Trash2 } from 'lucide-react'
import { Card, Empty, Field, Loading, Notice, Segmented, Spinner, confirm } from '../ui'
import { attempt, toast } from '../toast'
import { useBusy } from '../../lib/browser'
import { askBeforeUnload } from '../../lib/page'
import { href, navigate, setLeaveGuard } from '../../lib/router'
import { printer as printerStore, runGcode, usePrinter } from '../../state/printer'
import { useJobActive } from '../../state/job'
import { saveUserMacro, useUserMacroFile, useUserMacrosAvailable, useUserMacrosStatus } from '../../state/user-macros'
import { useGcodeHelp } from '../console/store'
import { useTheme } from '../../lib/theme'
import { BreakableName } from './common'
import { useMacrosDb } from './Macros'
import { categoriesOf, macroParams, saveMacros, UNCATEGORIZED } from './macro-settings'
import { lubeExample, macroNameProblem, pastedMacro, stepsGcode, type Limits, type Step, type UserMacro } from './user-macros'
import { StepsEditor } from './MacroSteps'
import type { EditorHandle } from '../editor/codemirror'
import { t } from '../../i18n'

type Mode = 'steps' | 'gcode'
type Draft = { name: string; description: string; variables: [string, string][]; gcode: string; steps: Step[]; mode: Mode; categoryId: string }

const FALLBACK = { min: 0, max: 300 }

/** The printer's travel per axis, from Klipper's toolhead. */
export function useLimits(): Limits {
  const min = usePrinter((s) => s.status.toolhead?.axis_minimum as number[] | undefined)
  const max = usePrinter((s) => s.status.toolhead?.axis_maximum as number[] | undefined)
  return useMemo(() => {
    const axis = (i: number) => (min && max && max[i] > min[i] ? { min: min[i], max: max[i] } : FALLBACK)
    return { X: axis(0), Y: axis(1), Z: axis(2) }
  }, [min, max])
}

const exampleText = () => ({ message: t('control.macro_steps.example_message'), description: t('control.macro_steps.example_description') })

const asDraft = (m: UserMacro, categoryId: string): Draft => {
  const steps = m.steps && stepsGcode(m.steps) === m.gcode ? m.steps : null
  return { name: m.name, description: m.description, variables: m.variables, gcode: m.gcode, steps: steps ?? [], mode: steps || !m.gcode.trim() ? 'steps' : 'gcode', categoryId }
}

/** The macro the draft saves: steps write its G-code while it's in steps, and stay with it while it's theirs. */
function asMacro(d: Draft): UserMacro {
  const gcode = d.mode === 'steps' ? stepsGcode(d.steps) : d.gcode
  return {
    name: d.name.trim().toUpperCase(),
    description: d.description,
    variables: d.variables.filter(([k]) => k.trim()),
    gcode,
    steps: d.steps.length && gcode === stepsGcode(d.steps) ? d.steps : null,
  }
}

/** What saving would change: looking at the steps' G-code changes nothing. */
const snapshot = (d: Draft) => JSON.stringify({ macro: asMacro(d), categoryId: d.categoryId })

/** #/control/macros/new[/lube] and #/control/macros/edit/<name>: one macro's editor. */
export function MacroEditor({ name, example }: { name: string | null; example?: string }) {
  const available = useUserMacrosAvailable()
  const file = useUserMacroFile()
  const { db, loaded } = useMacrosDb()
  const limits = useLimits()
  if (!available)
    return (
      <EditorPage title={t('control.macros.new')} named={false}>
        <Empty>{t('control.macro_editor.unavailable')}</Empty>
      </EditorPage>
    )
  if (file.text == null || !loaded) return <EditorPage title={name ?? t('control.macros.new')} named={name != null}><Loading /></EditorPage>
  const found = name == null ? null : file.macros.find((m) => m.name.toLowerCase() === name.toLowerCase())
  if (name != null && !found)
    return (
      <EditorPage title={name}>
        <Empty>{t('control.macro_editor.not_found', { name })}</Empty>
      </EditorPage>
    )
  const stored = (n: string) => db.stored?.find((s) => s.name.toLowerCase() === n.toLowerCase())?.categoryId ?? UNCATEGORIZED
  const start = found ? asDraft(found, stored(found.name)) : asDraft(example === 'lube' ? lubeExample(limits, exampleText()) : { name: '', description: '', variables: [], gcode: '', steps: null }, UNCATEGORIZED)
  return <Editor key={found?.name ?? `new/${example ?? ''}`} original={found?.name ?? null} start={start} />
}

function EditorPage({ title, named = true, actions, children }: { title: string; named?: boolean; actions?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="dashboard-page" data-route="control">
      {/* The buttons have a row of their own on a phone, which leaves the name the page's width. */}
      <div className="page-head">
        <h1 className="flex flex-1 items-center gap-2 max-sm:basis-full">
          <a className="iconbtn" href={href('control', 'macros')} aria-label={t('control.screen.tab_macros')} title={t('control.screen.tab_macros')}>
            <ArrowLeft size={18} />
          </a>
          <span className={`min-w-0 wrap-anywhere ${named ? 'code' : ''}`}>
            <BreakableName>{title}</BreakableName>
          </span>
        </h1>
        {actions}
      </div>
      <div className="mt-3.5">{children}</div>
    </div>
  )
}

function Editor({ original, start }: { original: string | null; start: Draft }) {
  const [draft, setDraft] = useState<Draft>(start)
  const [saved, setSaved] = useState(() => snapshot(start))
  const [error, setError] = useState<string | null>(null)
  const [busy, whileBusy] = useBusy()
  const [gcodeRev, setGcodeRev] = useState(0)
  const [showProblem, setShowProblem] = useState(false)
  // A new macro can be saved from the start, and asks before leaving only once it's been changed.
  const dirty = snapshot(draft) !== saved
  const changed = !original || dirty
  const status = useUserMacrosStatus()
  const file = useUserMacroFile()
  const commands = usePrinter((s) => s.commands)
  const ready = usePrinter((s) => s.klippy === 'ready')
  const active = useJobActive()
  const { db, save: saveDb } = useMacrosDb()
  const limits = useLimits()

  const done = useRef(false)

  // Klipper's word on this macro: an error from the last load, until the next save. The editor is made anew for
  // another macro, so only a new load changes it.
  const generation = status?.generation
  const [readGeneration, setReadGeneration] = useState<number | undefined | null>(null)
  if (generation !== readGeneration) {
    setReadGeneration(generation)
    if (original) setError(status?.errors.find((e) => e.name.toLowerCase() === original.toLowerCase())?.message ?? null)
  }

  const update = (change: Partial<Draft>) => setDraft((d) => ({ ...d, ...change }))
  const macro = asMacro(draft)
  const name = macro.name
  const others = file.macros.filter((m) => m.name.toLowerCase() !== original?.toLowerCase())
  const rule = macroNameProblem(name)
  const nameProblem = !name
    ? t('control.macro_editor.name_empty')
    : rule === 'characters'
      ? t('control.macro_editor.name_invalid')
      : rule === 'digit_start'
        ? t('control.macro_editor.name_digit_start')
        : rule === 'digit_middle'
          ? t('control.macro_editor.name_digit_middle')
          : others.some((m) => m.name.toUpperCase() === name)
            ? t('control.macro_editor.name_yours', { name })
            : commands.includes(name) && !status?.macros.some((m) => m.name.toUpperCase() === name)
              ? t('control.macro_editor.name_taken', { name })
              : null
  const loadedHere = !!original && !error && !!status?.macros.some((m) => m.name.toLowerCase() === original.toLowerCase())

  const save = async (run: boolean) => {
    if (busy || active || !ready) return
    if (nameProblem) return setShowProblem(true)
    const result = await whileBusy(() => attempt(() => saveUserMacro(original, macro)))
    if (result === undefined) return
    const next = { ...draft, name }
    if (draft.categoryId !== (db.stored?.find((s) => s.name.toLowerCase() === name.toLowerCase())?.categoryId ?? UNCATEGORIZED)) saveDb(saveMacros(db, [{ name, categoryId: draft.categoryId }]))
    setDraft(next)
    setSaved(snapshot(next))
    setError(result)
    if (result == null) {
      toast(t('control.macro_editor.saved', { name }))
      if (run) attempt(() => runGcode(name))
    }
    if (original !== name) {
      done.current = true
      location.replace(href('control', 'macros', 'edit', name))
    }
  }

  const remove = async () => {
    if (!original) return
    if (!(await confirm({ title: t('control.macro_editor.delete_title', { name: original }), body: t('control.macro_editor.delete_body'), confirm: t('common.delete'), danger: true }))) return
    const removed = await whileBusy(() => attempt(async () => (await saveUserMacro(original, null), true)))
    if (!removed) return
    done.current = true
    toast(t('control.macro_editor.deleted', { name: original }))
    navigate('control', 'macros')
  }

  const latest = useRef({ changed, dirty, save })
  latest.current = { changed, dirty, save }

  // Leaving with unsaved changes asks first. Leaving after a save or a delete doesn't.
  useEffect(() => {
    setLeaveGuard((proceed, stay) => {
      if (done.current || !latest.current.dirty) return true
      confirm({ title: t('editor.unsaved'), body: t('control.macro_editor.unsaved_body'), confirm: t('editor.discard'), danger: true }).then((leave) => (leave ? proceed() : stay()))
      return false
    })
    const stopAsking = askBeforeUnload(() => latest.current.dirty && !done.current)
    return () => {
      setLeaveGuard(null)
      stopAsking()
    }
  }, [])

  // Cmd or Ctrl+S saves from anywhere on the page; the G-code editor handles its own.
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.key !== 's' || !(e.metaKey || e.ctrlKey)) return
      e.preventDefault()
      if (latest.current.changed) latest.current.save(false)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])

  const setMode = async (mode: Mode) => {
    if (mode === draft.mode) return
    if (mode === 'gcode') return update({ mode, gcode: stepsGcode(draft.steps) }), setGcodeRev((r) => r + 1)
    // Back to steps keeps them only while the G-code is still what they wrote.
    if (draft.gcode !== stepsGcode(draft.steps) && !(await confirm({ title: t('control.macro_editor.to_steps_title'), body: t('control.macro_editor.to_steps_body'), confirm: t('control.macro_editor.to_steps'), danger: true }))) return
    update({ mode })
  }

  const takePaste = (text: string) => {
    const pasted = pastedMacro(text)
    if (!pasted) return false
    const apply = () => {
      const m = pasted.macro
      setDraft((d) => ({ ...d, name: original && d.name ? d.name : m.name.toUpperCase(), description: m.description || d.description, variables: m.variables, gcode: m.gcode, mode: 'gcode' }))
      setGcodeRev((r) => r + 1)
      toast(pasted.others ? t('control.macro_editor.pasted_others', { name: m.name, count: pasted.others }) : t('control.macro_editor.pasted', { name: m.name }))
      if (pasted.ignored.length) toast(t('control.macro_editor.pasted_ignored', { options: pasted.ignored.join(', ') }))
    }
    if (!draft.gcode.trim()) apply()
    else confirm({ title: t('control.macro_editor.paste_title', { name: pasted.macro.name }), body: t('control.macro_editor.paste_body'), confirm: t('control.macro_editor.paste_replace') }).then((ok) => ok && apply())
    return true
  }

  const params = macroParams({ name: name || 'MACRO', gcode: macro.gcode })
  const canRun = ready && !active && !nameProblem && (changed || loadedHere)
  // Steps apply to a new macro and one built from them; one written as G-code stays G-code.
  const stepsApply = draft.mode === 'steps' || draft.steps.length > 0 || !draft.gcode.trim()
  const actions = active ? null : (
    <span className="ml-auto flex flex-none items-center gap-2">
      {original && (
        <button className="iconbtn" disabled={busy} onClick={remove} aria-label={t('common.delete_named', { name: original })} title={t('common.delete')}>
          <Trash2 size={16} />
        </button>
      )}
      {canRun && (
        <button className="btn" disabled={busy} onClick={() => (changed ? save(true) : attempt(() => runGcode(name)))}>
          <Play size={14} /> {changed ? t('control.macro_editor.save_run') : t('control.macro_editor.run')}
        </button>
      )}
      <button className="btn btn-primary" disabled={!changed || busy || !ready} onClick={() => save(false)}>
        {busy ? <Spinner size={14} /> : <Save size={14} />} {t('common.save')}
      </button>
    </span>
  )
  const onEnter = (e: React.KeyboardEvent) => e.key === 'Enter' && changed && save(false)

  return (
    <EditorPage title={name || t('control.macros.new')} named={!!name} actions={actions}>
      <div className="grid grid-cols-1 gap-3.5">
        {active && <Notice tone="info">{t('control.macro_editor.printing')}</Notice>}
        {error && <Notice tone="bad">{t('control.macro_editor.not_loaded', { message: error })}</Notice>}
        {/* On a phone the name comes first, then the steps or G-code, then the rest. */}
        <div className={`grid grid-cols-1 items-start gap-3.5 lg:grid-cols-[minmax(0,1fr)_minmax(300px,380px)] lg:grid-rows-[auto_1fr] ${draft.mode === 'steps' ? 'wide:grid-cols-[minmax(0,900px)_minmax(300px,480px)]' : ''}`}>
          <div className="grid min-w-0 grid-cols-1 gap-3 lg:col-start-1 lg:row-span-2 lg:row-start-1">
            {stepsApply && (
              <div className="flex">
                <Segmented label={t('control.macro_editor.mode')} value={draft.mode} onChange={setMode} options={[{ value: 'steps', label: t('control.macro_editor.steps') }, { value: 'gcode', label: t('control.macro_editor.gcode') }]} />
              </div>
            )}
            {draft.mode === 'steps' ? (
              <StepsEditor steps={draft.steps} limits={limits} onChange={(steps) => update({ steps })} onExample={!original && !draft.steps.length ? () => setDraft((d) => ({ ...d, ...asDraft(lubeExample(limits, exampleText()), d.categoryId), name: d.name || 'LUBE_RAILS' })) : undefined} onPaste={() => setMode('gcode')} />
            ) : (
              <GcodeField key={gcodeRev} value={draft.gcode} params={params.map((p) => p.name)} onChange={(gcode) => update({ gcode })} onSave={() => changed && save(false)} onPasteMacro={takePaste} />
            )}
          </div>
          <div className="order-first min-w-0 lg:order-none lg:col-start-2 lg:row-start-1">
            <Card title={t('control.macro_editor.about')}>
              <div className="grid gap-3">
                <Field label={t('control.macros.name')}>
                  <input className="field code" value={draft.name} spellCheck={false} autoCapitalize="characters" onKeyDown={onEnter} onChange={(e) => (setShowProblem(true), update({ name: e.target.value.toUpperCase().replace(/\s/g, '_') }))} />
                  {nameProblem && showProblem && <span className="text-[12.5px] text-warn">{nameProblem}</span>}
                </Field>
                <Field label={t('control.macro_editor.description')}>
                  <input className="field" value={draft.description} onKeyDown={onEnter} onChange={(e) => update({ description: e.target.value })} />
                </Field>
                {categoriesOf(db).length > 0 && (
                  <Field label={t('control.macro_editor.category')}>
                    <select className="field" value={draft.categoryId} onChange={(e) => update({ categoryId: e.target.value })}>
                      <option value={UNCATEGORIZED}>{t('control.macros.uncategorized')}</option>
                      {categoriesOf(db).map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </Field>
                )}
              </div>
            </Card>
          </div>
          {/* The rest stays in view beside long steps. */}
          <div className="grid min-w-0 gap-3.5 lg:sticky lg:top-3.5 lg:col-start-2 lg:row-start-2">
            {params.length > 0 && (
              <Card title={t('control.macros.parameters')}>
                <div className="flex flex-wrap gap-1.5">
                  {params.map((p) => (
                    <span key={p.name} className="chip code">
                      {p.value !== '' ? `${p.name}=${p.value}` : p.name}
                    </span>
                  ))}
                </div>
              </Card>
            )}
            {draft.mode === 'gcode' ? (
              <Variables variables={draft.variables} onChange={(variables) => update({ variables })} />
            ) : (
              <Card title={t('control.macro_editor.gcode')} aside={draft.steps.length > 0 && <button className="btn btn-sm" onClick={() => setMode('gcode')}>{t('control.macro_editor.edit_gcode')}</button>}>
                {macro.gcode ? <pre className="code m-0 rounded-lg bg-inset px-3 py-2 text-[12px] leading-relaxed wrap-anywhere whitespace-pre-wrap text-ink-2">{macro.gcode}</pre> : <div className="text-ink-3">{t('control.macro_editor.preview_empty')}</div>}
              </Card>
            )}
          </div>
        </div>
      </div>
    </EditorPage>
  )
}

/** The macro's variable_ options, which SET_GCODE_VARIABLE changes while it runs. */
function Variables({ variables, onChange }: { variables: [string, string][]; onChange: (v: [string, string][]) => void }) {
  const set = (i: number, at: 0 | 1, value: string) => onChange(variables.map((v, j) => (j === i ? (at === 0 ? [value, v[1]] : [v[0], value]) : v)))
  return (
    <Card title={t('control.macro_editor.variables')} aside={<button className="btn btn-sm" onClick={() => onChange([...variables, ['', '0']])}>{t('control.macro_editor.add_variable')}</button>}>
      {variables.length === 0 ? (
        <div className="text-ink-3">{t('control.macro_editor.no_variables')}</div>
      ) : (
        <div className="grid gap-2">
          {variables.map(([k, v], i) => (
            <div key={i} className="flex items-center gap-2">
              <input className="field code min-w-0 flex-1" aria-label={t('control.macro_editor.variable_name_n', { n: i + 1 })} placeholder={t('common.name')} value={k} spellCheck={false} onChange={(e) => set(i, 0, e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_'))} />
              <input className="field code min-w-0 flex-1" aria-label={t('control.macro_editor.variable_value_n', { n: i + 1 })} value={v} spellCheck={false} onChange={(e) => set(i, 1, e.target.value)} />
              <button className="iconbtn" aria-label={t('control.macro_editor.remove_variable_n', { n: i + 1 })} onClick={() => onChange(variables.filter((_, j) => j !== i))}>
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}

/** The macro's G-code in the config editor's CodeMirror, with completion and a pasted macro taken whole. */
function GcodeField({ value, params, onChange, onSave, onPasteMacro }: { value: string; params: string[]; onChange: (text: string) => void; onSave: () => void; onPasteMacro: (text: string) => boolean }) {
  const host = useRef<HTMLDivElement>(null)
  const editor = useRef<EditorHandle | null>(null)
  const help = useGcodeHelp()
  const helpRef = useRef(help)
  helpRef.current = help
  const callbacks = useRef({ onChange, onSave, onPasteMacro, params })
  callbacks.current = { onChange, onSave, onPasteMacro, params }
  const [dark] = useTheme()
  const [ready, setReady] = useState(false)
  useEffect(() => {
    let live = true
    Promise.all([import('../editor/codemirror'), import('../editor/macro-extensions')]).then(([cm, ext]) => {
      if (!live || !host.current) return
      editor.current = cm.createEditor(host.current, {
        doc: value,
        saved: value,
        filename: 'macro.gcode',
        readOnly: false,
        dark: document.documentElement.classList.contains('dark'),
        onDirty: () => {},
        onSave: () => callbacks.current.onSave(),
        onChange: (text) => callbacks.current.onChange(text),
        extensions: ext.macroExtensions(
          { commands: () => helpRef.current.help, status: () => printerStore.get().status, params: () => callbacks.current.params },
          (text) => callbacks.current.onPasteMacro(text),
          t('control.macro_editor.gcode_placeholder'),
        ),
      })
      setReady(true)
      if (window.matchMedia('(pointer: fine)').matches) editor.current.focus()
    })
    return () => {
      live = false
      editor.current?.destroy()
      editor.current = null
    }
    // The text is the editor's own once it's made; a pasted macro remakes it with a new key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => editor.current?.setDark(dark === 'dark'), [dark])
  return (
    <div className="relative min-h-[360px] overflow-hidden rounded-[14px] shadow-[var(--shadow-card)]" style={{ height: 'min(62vh, 680px)' }}>
      <div ref={host} className="h-full" />
      {!ready && <Loading className="absolute inset-0" />}
    </div>
  )
}
