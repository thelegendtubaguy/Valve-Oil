// The Diagnostics tab's stored driver faults: what the Max 4's closed-loop X and Y drivers keep in their own memory
// through a power cut, as Klipper's closed_loop objects report it. Other printers have no such objects and no card.
import { useEffect, useState } from 'react'
import { Cpu } from 'lucide-react'
import { Card } from '../ui'
import { client, usePrinter, type Status } from '../../state/printer'
import { t, type MessageKey } from '../../i18n'

const KNOWN = ['overcurrent', 'phase_loss', 'overvoltage', 'undervoltage', 'out_of_tolerance', 'encoder_alarm', 'high_temp_alarm']

const faultName = (fault: string) => (KNOWN.includes(fault) ? t(`system.diagnostics.stored.fault.${fault}` as MessageKey) : t('system.diagnostics.stored.fault.unknown', { n: fault.replace('unknown_', '') }))

type Driver = Status[string] | undefined
/** What Klipper answered for one driver, which is empty for one it doesn't have, or else the page's last status. */
const known = (answer: Driver, last: Driver) => (answer && Object.keys(answer).length ? answer : last)

export function StoredFaultsCard() {
  const x: Driver = usePrinter((s) => s.status['closed_loop x'])
  const y: Driver = usePrinter((s) => s.status['closed_loop y'])
  // A stopped Klipper still answers a query, and the page subscribes to nothing until it's ready.
  const stopped = usePrinter((s) => s.conn === 'open' && (s.klippy === 'shutdown' || s.klippy === 'error'))
  const [asked, setAsked] = useState<Status>({})
  useEffect(() => {
    if (!stopped) return
    let left = false
    client
      .call<{ status: Status }>('printer.objects.query', { objects: { 'closed_loop x': null, 'closed_loop y': null } })
      .then((r) => !left && setAsked(r.status))
      .catch(() => {})
    return () => {
      left = true
      setAsked({})
    }
  }, [stopped])

  const drivers = [
    { axis: 'X', driver: known(asked['closed_loop x'], x) },
    { axis: 'Y', driver: known(asked['closed_loop y'], y) },
  ].flatMap(({ axis, driver }) => (driver ? [{ axis, faults: Array.isArray(driver.stored_faults) ? (driver.stored_faults as string[]) : null }] : []))
  if (!drivers.length) return null
  return (
    <Card title={t('system.diagnostics.stored.title')} icon={<Cpu size={15} />}>
      <p className="m-0 mb-2 text-ink-2">{t('system.diagnostics.stored.about')}</p>
      {drivers.map(({ axis, faults }) => (
        // The faults wrap rather than the driver's name.
        <div key={axis} className="row-k grid-cols-[auto_minmax(0,1fr)]">
          <span className="k">{t('home.temps.motor_driver', { axis })}</span>
          <span className="v">
            {faults == null ? (
              <span className="text-warn">{t('system.diagnostics.stored.unread')}</span>
            ) : faults.length === 0 ? (
              t('system.diagnostics.stored.none')
            ) : (
              <span className="flex flex-wrap justify-end gap-1.5">
                {faults.map((fault) => (
                  <span key={fault} className="pill tone-muted pill-sm">
                    {faultName(fault)}
                  </span>
                ))}
              </span>
            )}
          </span>
        </div>
      ))}
      {drivers.some(({ faults }) => faults?.includes('undervoltage')) && <p className="mb-0 mt-2 text-[13px] text-ink-3">{t('system.diagnostics.stored.undervoltage_normal')}</p>}
    </Card>
  )
}
