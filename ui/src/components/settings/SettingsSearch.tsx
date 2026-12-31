import { useState, type ReactNode } from 'react'
import { Search } from 'lucide-react'
import { t, languageStore } from '../../i18n'
import { href, navigate, useSubPath, type Route } from '../../lib/router'
import { useStore } from '../../lib/store'
import { focusSetting } from './common'
import { CameraPicture } from './CameraPicture'
import { PreviewOptions } from './GcodePreviewSettings'
import { ToolheadOptions } from './Toolhead'
import { printerSearchEntry, usePrinterSettingRows } from './printer-setting-rows'
import { searchSettings, type SearchEntry } from './search-settings'
import { useSearchEntries } from './search-entries'

const resultRoute = ({ section, id, route }: SearchEntry): [Route, ...string[]] => route ?? ['settings', section, id ?? '']

function useResults(sections: readonly SearchEntry[], connected: boolean, query: string) {
  const rows = useSearchEntries()
  const { shown, variables } = usePrinterSettingRows()
  const lang = useStore(languageStore, (state) => state.lang)
  if (!query.trim()) return []
  const available = new Set(sections.map((section) => section.section))
  const entries = connected ? [...rows.filter((row) => row.dialog || available.has(row.section)), ...shown.map((row) => printerSearchEntry(row, variables))] : []
  return searchSettings([...sections, ...entries], query, lang)
}

export function SettingsSearch({ sections, connected, children }: {
  sections: readonly SearchEntry[]
  connected: boolean
  children: ReactNode
}) {
  const [query, setQuery] = useState('')
  const [currentSection, currentRow] = useSubPath()
  const results = useResults(sections, connected, query)
  const searching = !!query.trim()
  const [dialog, setDialog] = useState<SearchEntry | null>(null)
  const labels = new Map([
    ...sections.map(({ section, title }) => [section, title] as const),
    ['toolhead', t('settings.toolhead.options')],
    ['gcode-preview', t('settings.gcode_preview.options')],
    ['motion', `${t('app.nav.tune')} · ${t('motion.title')}`],
    ['diagnostics', `${t('app.nav.system')} · ${t('system.tabs.diagnostics')}`],
  ])
  const follow = (result: SearchEntry) => {
    setQuery('')
    if (result.dialog) return setDialog(result)
    if (result.id && result.id === currentRow && result.section === currentSection) focusSetting(result.id)
  }

  return (
    <>
      <form role="search" className="relative" onSubmit={(e) => {
        e.preventDefault()
        const first = results[0]
        if (!first) return
        follow(first)
        if (!first.dialog) navigate(...resultRoute(first))
      }}>
        <Search size={15} aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-3" />
        <input
          type="search"
          className="field w-full pl-8!"
          value={query}
          maxLength={100}
          autoComplete="off"
          aria-label={t('settings.search.label')}
          placeholder={t('settings.search.label')}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Escape' || e.nativeEvent.isComposing || !query) return
            e.preventDefault()
            e.stopPropagation()
            setQuery('')
          }}
        />
      </form>
      {searching ? (
        results.length ? (
          <ul className="m-0 grid list-none gap-1 p-0">
            {results.map((result) => {
              const to = href(...resultRoute(result))
              const text = (
                <>
                  <span className="block font-semibold">{result.title}</span>
                  {result.id && <span className="block text-[12px] text-ink-3">{labels.get(result.section)}</span>}
                </>
              )
              if (result.dialog)
                return (
                  <li key={`${to} ${result.title}`}>
                    <button type="button" className="link-row block! w-full py-2! text-left" onClick={() => follow(result)}>
                      {text}
                    </button>
                  </li>
                )
              return (
                <li key={`${to} ${result.title}`}>
                  <a href={to} className="link-row block! py-2!" onClick={(e) => {
                    if (e.button === 0 && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) follow(result)
                  }}>
                    {text}
                  </a>
                </li>
              )
            })}
          </ul>
        ) : <p role="status" className="m-0 px-2.5 py-2 text-ink-3">{t('settings.search.no_match')}</p>
      ) : children}
      {dialog?.dialog === 'toolhead' && <ToolheadOptions row={dialog.id} onClose={() => setDialog(null)} />}
      {dialog?.dialog === 'camera' && <CameraPicture row={dialog.id} onClose={() => setDialog(null)} />}
      {dialog?.dialog === 'preview' && <PreviewOptions row={dialog.id} onClose={() => setDialog(null)} />}
    </>
  )
}
