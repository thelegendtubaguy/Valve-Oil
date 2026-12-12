// The editor itself, loaded on demand (ConfigEditor imports this module dynamically) so CodeMirror stays out of the
// main bundle. Colors come from the app's CSS variables, so one theme serves dark and light.

import { basicSetup } from 'codemirror'
import { EditorView, keymap } from '@codemirror/view'
import { Compartment, EditorState, Text, type Extension } from '@codemirror/state'
import { HighlightStyle, StreamLanguage, indentUnit, syntaxHighlighting, type StreamParser } from '@codemirror/language'
import { indentWithTab } from '@codemirror/commands'
import { closeSearchPanel, openSearchPanel, search, searchPanelOpen } from '@codemirror/search'
import { tags as t } from '@lezer/highlight'
import { gcodeFile, klipperConfig } from './klipper-mode'
import { t as tr } from '../../i18n'

export type EditorHandle = {
  getText: () => string
  /** The text now, as CodeMirror holds it; cheap, for marking it saved once the save finishes. */
  getDoc: () => Text
  /** The text that is saved now: the editor says it's changed only while it differs from this. */
  markSaved: (doc: Text) => void
  focus: () => void
  toggleSearch: () => void
  setDark: (dark: boolean) => void
  destroy: () => void
}

// Other files' highlighting loads with the first such file, as nearly every file opened is Klipper config.
const OTHER_LANGUAGES: [RegExp, () => Promise<StreamParser<unknown>>][] = [
  [/\.json$/, () => import('@codemirror/legacy-modes/mode/javascript').then((m) => m.json)],
  [/\.ya?ml$/, () => import('@codemirror/legacy-modes/mode/yaml').then((m) => m.yaml)],
  [/\.sh$/, () => import('@codemirror/legacy-modes/mode/shell').then((m) => m.shell)],
  [/\.py$/, () => import('@codemirror/legacy-modes/mode/python').then((m) => m.python)],
  [/\.css$/, () => import('@codemirror/legacy-modes/mode/css').then((m) => m.css)],
  [/\.toml$/, () => import('@codemirror/legacy-modes/mode/toml').then((m) => m.toml)],
]

/** The file's highlighting, or a promise of it for a language that loads when first needed. */
function languageFor(name: string): Extension | Promise<Extension> {
  const n = name.toLowerCase()
  if (/\.(cfg|conf|ini|bkp|bak)$/.test(n)) return StreamLanguage.define(klipperConfig)
  if (/\.(gcode|g|gco|gc|nc)$/.test(n)) return StreamLanguage.define(gcodeFile)
  const other = OTHER_LANGUAGES.find(([pattern]) => pattern.test(n))
  return other ? other[1]().then((parser) => StreamLanguage.define(parser)) : []
}

const highlight = HighlightStyle.define([
  { tag: [t.heading], color: 'var(--accent-ink)', fontWeight: '700' },
  { tag: [t.labelName], color: 'var(--ink)', fontWeight: '700' },
  { tag: [t.bracket], color: 'var(--accent-ink)' },
  { tag: [t.propertyName, t.attributeName], color: 'var(--series-1)' },
  { tag: [t.keyword], color: 'var(--accent-ink)', fontWeight: '600' },
  { tag: [t.controlKeyword, t.modifier, t.definitionKeyword], color: 'var(--series-7)', fontWeight: '600' },
  { tag: [t.meta, t.brace], color: 'var(--series-5)' },
  { tag: [t.comment, t.lineComment, t.blockComment], color: 'var(--ink-3)', fontStyle: 'italic' },
  { tag: [t.number, t.bool, t.atom, t.null], color: 'var(--series-3)' },
  { tag: [t.string, t.special(t.string)], color: 'var(--ink)' },
  { tag: [t.special(t.variableName), t.function(t.variableName)], color: 'var(--series-2)' },
  { tag: [t.variableName, t.name], color: 'var(--ink)' },
  { tag: [t.operator, t.punctuation], color: 'var(--ink-2)' },
  { tag: [t.typeName, t.className], color: 'var(--series-4)' },
  { tag: t.invalid, color: 'var(--red)' },
])

const theme = (dark: boolean) =>
  EditorView.theme(
    {
      '&': { height: '100%', fontSize: '13px', backgroundColor: 'var(--field)', color: 'var(--ink)' },
      '&.cm-focused': { outline: 'none' },
      '.cm-scroller': { fontFamily: 'var(--font-mono)', lineHeight: '1.55' },
      '.cm-content': { caretColor: 'var(--accent)', paddingBottom: '40vh' },
      '.cm-cursor, .cm-dropCursor': { borderLeftColor: 'var(--accent)', borderLeftWidth: '2px' },
      '.cm-gutters': { backgroundColor: 'var(--surface)', color: 'var(--ink-3)', borderRight: '1px solid var(--line)' },
      '.cm-activeLine': { backgroundColor: 'color-mix(in srgb, var(--accent) 6%, transparent)' },
      '.cm-activeLineGutter': { backgroundColor: 'var(--hover)', color: 'var(--ink)' },
      '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': { backgroundColor: 'color-mix(in srgb, var(--accent) 30%, transparent) !important' },
      '.cm-selectionMatch': { backgroundColor: 'color-mix(in srgb, var(--accent) 14%, transparent)' },
      '.cm-searchMatch': { backgroundColor: 'color-mix(in srgb, var(--accent) 28%, transparent)', outline: '1px solid color-mix(in srgb, var(--accent) 60%, transparent)', borderRadius: '2px' },
      '.cm-searchMatch.cm-searchMatch-selected': { backgroundColor: 'var(--accent)', color: 'var(--on-accent)' },
      '.cm-searchMatch.cm-searchMatch-selected *': { color: 'var(--on-accent) !important' },
      '&.cm-focused .cm-matchingBracket': { backgroundColor: 'var(--accent-tint)', outline: '1px solid var(--accent)' },
      '.cm-foldPlaceholder': { backgroundColor: 'var(--inset)', border: '1px solid var(--line-strong)', color: 'var(--ink-2)', padding: '0 6px', borderRadius: '4px' },
      '.cm-tooltip': { backgroundColor: 'var(--surface)', color: 'var(--ink)', border: 'none', boxShadow: 'var(--shadow-overlay)', borderRadius: '10px', overflow: 'hidden' },
      '.cm-tooltip-autocomplete > ul > li[aria-selected]': { backgroundColor: 'var(--accent-tint)', color: 'var(--ink)' },
      '.cm-panels': { backgroundColor: 'var(--surface)', color: 'var(--ink)', fontFamily: 'var(--font-sans)' },
      '.cm-panels.cm-panels-top': { borderBottom: '1px solid var(--line)', position: 'sticky' },
      '.cm-panels.cm-panels-bottom': { borderTop: '1px solid var(--line)' },
      '.cm-panel.cm-search': { padding: '8px 36px 8px 10px', display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '6px' },
      '.cm-panel.cm-search br': { flexBasis: '100%', height: 0, content: '""' },
      '.cm-panel.cm-search label': { display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12.5px', color: 'var(--ink-2)', margin: 0 },
      '.cm-panel.cm-search [name=close]': { position: 'absolute', top: '6px', right: '8px', fontSize: '20px', color: 'var(--ink-3)', background: 'none', border: 0, cursor: 'pointer' },
      '.cm-textfield': { backgroundColor: 'var(--field)', color: 'var(--ink)', border: 0, boxShadow: 'inset 0 0 0 1px var(--line-strong)', borderRadius: '8px', padding: '5px 8px', fontSize: '13px', margin: 0, minWidth: '0', width: '180px', maxWidth: '100%' },
      '.cm-textfield:focus': { outline: 'none', boxShadow: 'inset 0 0 0 1.5px var(--accent)' },
      '.cm-button': { backgroundImage: 'none', backgroundColor: 'var(--inset)', color: 'var(--ink)', border: 0, boxShadow: 'var(--shadow-btn)', borderRadius: '8px', padding: '4px 10px', fontSize: '12.5px', fontWeight: '650', margin: 0, textTransform: 'none' },
      '.cm-button:active': { backgroundImage: 'none', backgroundColor: 'var(--hover-2)' },
      'input[type=checkbox]': { accentColor: 'var(--accent)' },
    },
    { dark },
  )

/** The text as CodeMirror splits it into lines. */
const toDoc = (text: string) => Text.of(text.split(/\r\n?|\n/))

/**
 * `doc` is the text to edit and `saved` the file's text, which differ for a kept draft. `onDirty` says when the text
 * starts or stops differing from what's saved. CodeMirror compares its own document trees, which share every part an
 * edit didn't touch, so a keystroke doesn't copy or compare the whole file.
 */
export function createEditor(parent: HTMLElement, opts: { doc: string; saved: string; filename: string; readOnly: boolean; dark: boolean; onDirty: (dirty: boolean) => void; onSave: () => void }): EditorHandle {
  const themeSlot = new Compartment()
  let savedDoc: Text | null = null
  let dirty = false
  const check = (doc: Text) => {
    const now = !doc.eq(savedDoc!)
    if (now !== dirty) (dirty = now), opts.onDirty(now)
  }
  const languageSlot = new Compartment()
  const language = languageFor(opts.filename)
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc: opts.doc,
      extensions: [
        keymap.of([
          { key: 'Mod-s', preventDefault: true, run: () => (opts.onSave(), true) },
          indentWithTab,
        ]),
        basicSetup,
        search({ top: true }),
        // CodeMirror's own words, in the app's sentence case and language.
        EditorState.phrases.of({
          Find: tr('editor.phrases.find'),
          Replace: tr('editor.phrases.replace'),
          next: tr('editor.phrases.next'),
          previous: tr('editor.phrases.previous'),
          all: tr('editor.phrases.all'),
          'match case': tr('editor.phrases.match_case'),
          regexp: tr('editor.phrases.regexp'),
          'by word': tr('editor.phrases.by_word'),
          replace: tr('editor.phrases.replace'),
          'replace all': tr('editor.phrases.replace_all'),
          close: tr('common.close'),
          'Go to line': tr('editor.phrases.go_to_line'),
          go: tr('editor.phrases.go'),
          'Fold line': tr('editor.phrases.fold_line'),
          'Unfold line': tr('editor.phrases.unfold_line'),
          'folded code': tr('editor.phrases.folded_code'),
          unfold: tr('editor.phrases.unfold'),
        }),
        indentUnit.of('  '),
        EditorState.tabSize.of(2),
        languageSlot.of(language instanceof Promise ? [] : language),
        syntaxHighlighting(highlight),
        themeSlot.of(theme(opts.dark)),
        EditorState.readOnly.of(opts.readOnly),
        EditorView.editable.of(!opts.readOnly),
        EditorView.lineWrapping,
        EditorView.contentAttributes.of({ autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false' }),
        EditorView.updateListener.of((u) => u.docChanged && check(u.state.doc)),
      ],
    }),
  })
  savedDoc = opts.saved === opts.doc ? view.state.doc : toDoc(opts.saved)
  dirty = !view.state.doc.eq(savedDoc)
  let destroyed = false
  if (language instanceof Promise) {
    // Text stays plain if the highlighting can't load.
    language.then((ext) => destroyed || view.dispatch({ effects: languageSlot.reconfigure(ext) }), () => {})
  }
  return {
    getText: () => view.state.doc.toString(),
    getDoc: () => view.state.doc,
    markSaved: (doc) => {
      savedDoc = doc
      dirty = false
      check(view.state.doc)
    },
    focus: () => view.focus(),
    toggleSearch: () => (searchPanelOpen(view.state) ? closeSearchPanel(view) : openSearchPanel(view)),
    setDark: (dark) => view.dispatch({ effects: themeSlot.reconfigure(theme(dark)) }),
    destroy: () => {
      destroyed = true
      view.destroy()
    },
  }
}
