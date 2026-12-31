import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import { App } from './App'
import { startPrinterConnection } from './state/printer'
import { startUpdateCheck } from './lib/update-check'
import { startValveOilStatus } from './state/valve-oil'
import { startPeers } from './state/peers'
import { startPrinterClock } from './state/printer-clock'
import { clockStore, initLanguage, languageStore } from './i18n'
import { useStore } from './lib/store'
import { startLoadRecovery } from './lib/load-recovery'

startPrinterConnection()
startUpdateCheck()
startValveOilStatus()
startPrinterClock()
startPeers()
startLoadRecovery()

/**
 * Remounts the app when the language or the printer's clock changes, so every message and time is made again. Printer state lives in
 * stores.
 */
function Root() {
  const lang = useStore(languageStore, (s) => s.lang)
  const clock = useStore(clockStore, (s) => s)
  return <App key={`${lang} ${clock}`} />
}

/**
 * A browser that has never seen the printer's clock waits up to a second for it before the first draw, so the app isn't
 * drawn on the browser's clock and then remounted, restarting the camera and every screen's first requests.
 */
function printerClockKnown(waitMs: number): Promise<void> {
  if (clockStore.get() != null) return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => {
      stop()
      clearTimeout(timer)
      resolve()
    }
    const stop = clockStore.subscribe(done)
    const timer = setTimeout(done, waitMs)
  })
}

void Promise.all([initLanguage(), printerClockKnown(1000)]).then(() =>
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <Root />
    </StrictMode>,
  ),
)
