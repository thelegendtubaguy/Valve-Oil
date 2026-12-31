// The page the printer in between shows for a paired printer that doesn't answer (away.html). It opens that printer's
// own page, at the address already in the browser, as soon as it answers.
import { StrictMode, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import './lib/theme'
import { Away } from './components/printers/Away'
import { initLanguage, languageStore } from './i18n'
import { followFirst } from './state/peers'
import { useStore } from './lib/store'

function Root() {
  const lang = useStore(languageStore, (s) => s.lang)
  useEffect(() => followFirst(), [])
  return <Away key={lang} />
}

void initLanguage().then(() =>
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <Root />
    </StrictMode>,
  ),
)
