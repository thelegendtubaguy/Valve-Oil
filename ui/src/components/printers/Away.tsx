// A paired printer's page while it isn't answering, from the printer in between (away.html).
import { useEffect } from 'react'
import { useAwayPrinter, useMissingName } from '../../state/peers'
import { isRecord } from '../../lib/json'
import { printerBase } from '../../lib/page'
import { t } from '../../i18n'
import { NoPrinter } from './NoPrinter'
import { OtherPrinters } from './PrinterMenu'

const ASK_MS = 5000

/** Whether the printer serves Valve Oil UI again. */
async function answers(): Promise<boolean> {
  try {
    const response = await fetch(`${printerBase()}/valve-oil/version.json`, { cache: 'no-store', signal: AbortSignal.timeout(ASK_MS) })
    return response.ok && isRecord(await response.json())
  } catch {
    return false
  }
}

export function Away() {
  const name = useMissingName()
  const first = useAwayPrinter()?.first ?? false
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let left = false
    const ask = async () => {
      if (await answers()) location.reload()
      else if (!left) timer = setTimeout(ask, ASK_MS)
    }
    timer = setTimeout(ask, ASK_MS)
    return () => {
      left = true
      clearTimeout(timer)
    }
  }, [])
  return (
    <div className="h-full overflow-auto">
      <NoPrinter title={name ? t('printers.away', { name }) : t('app.conn.unreachable')}>
        {!first && <OtherPrinters />}
      </NoPrinter>
    </div>
  )
}
