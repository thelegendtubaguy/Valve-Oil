import { useState, type ReactNode } from 'react'
import { Search } from 'lucide-react'
import { t, languageStore } from '../../i18n'
import { href, navigate, useSubPath, type Route } from '../../lib/router'
import { useStore } from '../../lib/store'
import { focusSetting } from './common'
import { printerSearchEntry, usePrinterSettingRows } from './printer-setting-rows'
import { searchSettings, type SearchEntry } from './search-settings'
import { useSearchEntries } from './search-entries'

function resultRoute({ section, id }: SearchEntry): [Route, ...string[]] {
  return section === 'updates' ? ['updates'] : ['settings', section, id ?? '']
}

function useResults(sections: readonly SearchEntry[], connected: boolean, query: string) {
  const rows = useSearchEntries()
  const { shown } = usePrinterSettingRows()
  const lang = useStore(languageStore, (state) => state.lang)
  if (!query.trim()) return []
  const available = new Set(sections.map((section) => section.section))
  const entries = connected ? [...rows.filter((row) => available.has(row.section)), ...shown.map(printerSearchEntry)] : []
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
  const labels = new Map(sections.map(({ section, title }) => [section, title]))
  const follow = (result: SearchEntry) => {
    setQuery('')
    if (result.id && result.id === currentRow && result.section === currentSection) focusSetting(result.id)
  }

  return (
    <>
      <form role="search" className="relative" onSubmit={(e) => {
        e.preventDefault()
        const first = results[0]
        if (!first) return
        follow(first)
        navigate(...resultRoute(first))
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
              return (
                <li key={to}>
                  <a href={to} className="link-row block! py-2!" onClick={(e) => {
                    if (e.button === 0 && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) follow(result)
                  }}>
                    <span className="block font-semibold">{result.title}</span>
                    {result.id && <span className="block text-[12px] text-ink-3">{labels.get(result.section)}</span>}
                  </a>
                </li>
              )
            })}
          </ul>
        ) : <p role="status" className="m-0 px-2.5 py-2 text-ink-3">{t('settings.search.no_match')}</p>
      ) : children}
    </>
  )
}
