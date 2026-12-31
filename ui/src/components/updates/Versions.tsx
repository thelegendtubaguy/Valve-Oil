import { useEffect, useState } from 'react'
import { ChevronDown, ExternalLink } from 'lucide-react'
import { KV } from '../ui'
import { client, useConnected } from '../../state/printer'
import { t } from '../../i18n'
import { klipperVersion, moonrakerVersion } from '../settings/versions'

type Found = { klipper?: string; moonraker?: string; fluidd?: string }

function useVersions(): Found {
  const open = useConnected()
  const [v, setV] = useState<Found>({})
  useEffect(() => {
    if (!open) return
    client
      .call<{ software_version?: string; klipper_path?: string }>('printer.info')
      .then((r) => setV((x) => ({ ...x, klipper: klipperVersion(r) })))
      .catch(() => {})
    client
      .call<{ moonraker_version?: string; api_version_string?: string }>('server.info')
      .then((r) => setV((x) => ({ ...x, moonraker: moonrakerVersion(r) })))
      .catch(() => {})
  }, [open])
  // Fluidd's build writes release_info.json beside its index; Valve Oil installs its fork's build at the web root.
  useEffect(() => {
    fetch(`${client.httpBase}/fluidd/release_info.json`, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((r: { version?: unknown } | null) => typeof r?.version === 'string' && setV((x) => ({ ...x, fluidd: r.version as string })))
      .catch(() => {})
  }, [])
  return v
}

/** The versions of everything else on the printer, under Valve Oil's and the firmware's, once asked for. */
export function OtherVersions() {
  const [open, setOpen] = useState(false)
  return (
    <div className="border-t border-line py-1.5">
      <button type="button" className="flex w-full items-center gap-1.5 border-0 bg-transparent p-0 text-left text-[12.5px] font-medium text-ink-2 hover:text-ink" aria-expanded={open} onClick={() => setOpen(!open)}>
        <ChevronDown size={14} className={open ? 'rotate-180' : ''} /> {t('updates.card.other_versions')}
      </button>
      {open && <Versions />}
    </div>
  )
}

function Versions() {
  const v = useVersions()
  const rows: [string, string, string | undefined][] = [
    ['ui', 'Valve Oil UI', __APP_VERSION__],
    ['klipper', 'Klipper', v.klipper === 'qidi' ? t('settings.about.qidi_klipper') : v.klipper],
    ['moonraker', 'Moonraker', v.moonraker],
    ...(v.fluidd ? [['fluidd', 'Fluidd', v.fluidd] as [string, string, string]] : []),
  ]
  return (
    <div className="mt-1 grid grid-cols-1">
      {rows.map(([id, name, value]) => (
        <KV key={id} k={name} vClassName="[overflow-wrap:anywhere]">
          {value || <span className="font-normal text-ink-3">{t('common.unknown')}</span>}
        </KV>
      ))}
      <a className="btn btn-sm mt-2 w-fit" href="https://github.com/thelegendtubaguy/Valve-Oil" target="_blank" rel="noopener noreferrer">
        {t('settings.about.github')} <ExternalLink size={13} />
      </a>
    </div>
  )
}
