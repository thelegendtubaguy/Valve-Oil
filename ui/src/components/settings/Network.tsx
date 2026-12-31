// Settings → Network: how the printer is connected, turning Wi-Fi on and off, the Wi-Fi networks it sees, and joining
// one, from Valve Oil's status service (GET api/wifi, POST api/wifi-scan, POST api/wifi-join, POST api/wifi-power). The
// scan, the join, and the switch go through the wpa_supplicant QIDI's firmware runs and QIDI's own Wi-Fi switch, so they
// agree with QIDI's Wi-Fi page, and are refused during a print. Wi-Fi is offered off only while the printer is on
// Ethernet, so the switch can't take it off the network. A join keeps the printer on its network until the new one
// works, and the page may lose the printer meanwhile. It keeps asking, and shows the outcome once the printer answers
// again. The password stays in the form until it's sent, and is cleared after.
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { EthernetPort, Lock, RefreshCw, Wifi, WifiHigh, WifiLow, WifiOff, WifiZero } from 'lucide-react'
import { Card, Empty, ErrorNotice, Loading, Notice, Spinner, Toggle } from '../ui'
import { usePageVisible } from '../visibility'
import { statusRequest } from '../../state/valve-oil'
import { errorText, useBusy } from '../../lib/browser'
import { movedHref, pageHostname } from '../../lib/page'
import { VoStatusRequestError } from '../../qidi/vo-status'
import { joinable, parseWifi, showWifiSwitch, WIFI_BLOCKERS, WIFI_CONNECT_MS, WIFI_POLL_MS, wifiBand, wifiBars, wifiPasswordProblem, type NetworkLink, type WifiBlocker, type WifiJoin, type WifiNetwork, type WifiStatus } from './wifi'
import { CardFooter, Row, SettingsCard, WaitingCard } from './common'
import { useStatusRead } from './status-read'
import { t, type MessageKey } from '../../i18n'
import { tr } from '../../i18n/rich'

// After this many failed asks in a row while a join runs (two minutes), the printer is asked less often.
const LOST_SLOW_AFTER = 60
const LOST_POLL_MS = 10_000

const BAR_ICONS = [WifiZero, WifiLow, WifiHigh, Wifi, Wifi]

function blockedText(blockedBy: WifiBlocker[]) {
  return blockedBy.map((b) => (WIFI_BLOCKERS.includes(b.code) ? t(`settings.network.blocked.${b.code}` as MessageKey) : t('settings.network.blocked.other', { message: b.message }))).join(' ')
}

export function NetworkSettings() {
  const [starting, setStarting] = useState(false)
  // The network whose join form is open.
  const [choosing, setChoosing] = useState<string | null>(null)
  // The page couldn't reach the printer while a join it started was running.
  const [lost, setLost] = useState(false)
  // The finished join whose outcome was closed.
  const [dismissed, setDismissed] = useState<string | null>(null)
  const scannedOnOpen = useRef(false)
  // absent: an older Valve Oil, whose status service doesn't list networks.
  const { value: wifi, setValue: setWifi, loaded, absent, error, setError, failures, load } = useStatusRead('/wifi', parseWifi, { onAnswer: () => setLost(false) })
  // Wi-Fi is being turned on or off.
  const [switching, setSwitching] = useState(false)
  // When Wi-Fi was turned on, until it connects or WIFI_CONNECT_MS passes.
  const [connectingSince, setConnectingSince] = useState<number | null>(null)
  // The printer's Ethernet address, after Wi-Fi was turned off under a page that reached it over Wi-Fi.
  const [movedTo, setMovedTo] = useState<string | null>(null)

  const joining = wifi?.join.state === 'joining'

  const scan = useCallback(async () => {
    setStarting(true)
    setError('')
    try {
      const parsed = parseWifi(await statusRequest('/wifi-scan', 'POST'))
      if (parsed) setWifi(parsed)
    } catch (e) {
      // The printer's reason, such as a print having started.
      setError(errorText(e))
      if (e instanceof VoStatusRequestError && e.status === 409) load()
    } finally {
      setStarting(false)
    }
  }, [load, setError, setWifi])

  /** Starts joining; the printer's reason when it refuses, or '' once it's joining. */
  const join = async (ssid: string, password: string | null) => {
    setError('')
    try {
      const parsed = parseWifi(await statusRequest('/wifi-join', 'POST', undefined, { ssid, password }))
      if (parsed) setWifi(parsed)
      setChoosing(null)
      return ''
    } catch (e) {
      if (e instanceof VoStatusRequestError && e.status === 409) load()
      return errorText(e)
    }
  }

  /** Turns Wi-Fi on or off; after turning it on, waits for it to connect before scanning. */
  const power = async (enabled: boolean) => {
    if (!wifi) return
    setError('')
    setSwitching(true)
    // A page that reaches the printer over Wi-Fi loses it when Wi-Fi goes off, maybe before the answer comes.
    const viaWifi = !enabled && wifi.wifi.address != null && pageHostname() === wifi.wifi.address ? wifi.ethernet.address : null
    try {
      const parsed = parseWifi(await statusRequest('/wifi-power', 'POST', undefined, { enabled }))
      if (parsed) setWifi(parsed)
      if (viaWifi) setMovedTo(viaWifi)
      if (enabled) setConnectingSince(Date.now())
    } catch (e) {
      if (viaWifi && e instanceof VoStatusRequestError && e.status === 0) setMovedTo(viaWifi)
      else setError(errorText(e))
      if (e instanceof VoStatusRequestError && e.status === 409) load()
    } finally {
      setSwitching(false)
    }
  }

  // The first time the section opens with Wi-Fi on and no list yet, it scans.
  useEffect(() => {
    if (!wifi || scannedOnOpen.current || wifi.enabled === false || connectingSince != null) return
    scannedOnOpen.current = true
    if (wifi.scan.state === 'idle' && wifi.scanAllowed) scan()
  }, [wifi, scan, connectingSince])

  // Once Wi-Fi turned on has connected, or the wait is over, it scans.
  useEffect(() => {
    if (connectingSince == null || !wifi) return
    const connected = wifi.wifi.up && wifi.wifi.address != null
    if (!connected && Date.now() - connectingSince < WIFI_CONNECT_MS) return
    setConnectingSince(null)
    scannedOnOpen.current = true
    if (wifi.scanAllowed) scan()
  }, [wifi, connectingSince, scan])

  // While a scan or a join runs, ask again every 2 seconds until it finishes, while the tab is shown. A join may take
  // the printer off the network this page reaches it on, so failures then mean it's away, not that something broke;
  // after two minutes away it's asked every 10 seconds.
  const scanning = wifi?.scan.state === 'scanning'
  const shown = usePageVisible()
  const connecting = connectingSince != null
  useEffect(() => {
    if (!scanning && !joining && !connecting) return
    if (joining && failures > 0) setLost(true)
    if (!shown) return
    const controller = new AbortController()
    const timer = setTimeout(() => load(controller.signal), joining && failures >= LOST_SLOW_AFTER ? LOST_POLL_MS : WIFI_POLL_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [scanning, joining, connecting, wifi, failures, load, shown])

  if (absent)
    return (
      <WaitingCard title={t('settings.sections.network.label')} icon={<Wifi size={14} />} waiting={false}>
        {t('settings.network.needs_newer')}
      </WaitingCard>
    )
  if (!loaded)
    return (
      <Card title={t('settings.sections.network.label')} icon={<Wifi size={14} />}>
        <Loading />
      </Card>
    )

  const busy = scanning || starting
  const off = wifi?.enabled === false
  const finished = wifi && (wifi.join.state === 'joined' || wifi.join.state === 'failed') && wifi.join.finished_at !== dismissed ? wifi.join : null
  return (
    <>
      <SettingsCard title={t('settings.network.connection')} icon={<EthernetPort size={14} />}>
        <Row title={t('settings.network.wifi')} sub={wifi ? (connecting && !off ? t('system.ssh.status.connecting') : wifiLinkText(wifi)) : undefined} beside>
          {wifi?.scan.current && !off && <SignalIcon signal={wifi.scan.current.signal} />}
          {switching && <Spinner size={14} />}
          {wifi && showWifiSwitch(wifi) && <Toggle checked={wifi.enabled === true} disabled={switching || !wifi.scanAllowed} label={t('settings.network.wifi')} onChange={power} />}
        </Row>
        {/* A printer with no Ethernet port an operator can reach, such as the Smart 5, shows no Ethernet. */}
        {wifi?.ethernet.present && <Row title={t('settings.network.ethernet')} sub={linkText(wifi.ethernet)} />}
      </SettingsCard>

      <Card
        title={t('settings.network.networks')}
        icon={<Wifi size={14} />}
        aside={
          wifi?.adapter && !off ? (
            <button className="btn btn-sm" disabled={busy || !wifi.scanAllowed} onClick={scan}>
              {busy ? <Spinner size={13} /> : <RefreshCw size={13} />} {t('settings.network.scan')}
            </button>
          ) : undefined
        }
      >
        <div className="grid grid-cols-1 gap-2.5">
          {movedTo && (
            <Notice tone="info" onClose={() => setMovedTo(null)}>
              {tr('settings.network.moved', { address: <a href={movedHref(movedTo)}>{movedTo}</a> })}
            </Notice>
          )}
          {wifi && joining && <JoiningNotice join={wifi.join} lost={lost} />}
          {finished && <JoinOutcome join={finished} onClose={() => setDismissed(finished.finished_at)} />}
          {wifi && !wifi.scanAllowed && !busy && !joining && wifi.blockedBy.length > 0 && <div className="text-[12.5px] text-ink-3">{blockedText(wifi.blockedBy)}</div>}
          <ErrorNotice error={lost ? '' : error} onClose={() => setError('')} />
          {wifi?.scan.state === 'failed' && !off && <Notice tone="warn">{t('settings.network.scan_failed', { error: wifi.scan.error ?? '' })}</Notice>}
          {off ? (
            <Empty>{t('settings.network.wifi_off')}</Empty>
          ) : wifi && wifi.scan.networks.length > 0 ? (
            <ul className="m-0 grid list-none grid-cols-1 divide-y divide-line p-0" aria-busy={busy}>
              {wifi.scan.networks.map((network) => (
                <NetworkRow
                  key={network.ssid}
                  network={network}
                  canJoin={wifi.scanAllowed && !busy && joinable(network)}
                  choosing={choosing === network.ssid}
                  onChoose={() => setChoosing(choosing === network.ssid ? null : network.ssid)}
                  onJoin={join}
                />
              ))}
            </ul>
          ) : busy ? (
            <div className="flex items-center gap-2 text-ink-2">
              <Spinner size={14} /> {t('settings.network.scanning')}
            </div>
          ) : wifi?.adapter ? (
            <Empty>{wifi.scan.state === 'done' ? t('settings.network.none_found') : t('settings.network.not_scanned')}</Empty>
          ) : null}
          {busy && wifi && wifi.scan.networks.length > 0 && <div className="shimmer text-[12px] text-ink-3">{t('settings.network.scanning')}</div>}
        </div>
        {wifi?.adapter && !off && <CardFooter>{t('settings.network.join.footer')}</CardFooter>}
      </Card>
    </>
  )
}

function JoiningNotice({ join, lost }: { join: WifiJoin; lost: boolean }) {
  const ssid = join.ssid ?? ''
  return (
    <Notice tone={lost ? 'warn' : 'info'} icon={<Spinner size={14} />}>
      <div className="font-medium">{t('settings.network.join.joining', { ssid })}</div>
      <div className="mt-1">{lost ? t('settings.network.join.lost', { ssid }) : t('settings.network.join.joining_sub', { ssid })}</div>
    </Notice>
  )
}

function JoinOutcome({ join, onClose }: { join: WifiJoin; onClose: () => void }) {
  const ssid = join.ssid ?? ''
  if (join.state === 'joined')
    return (
      <Notice tone="good" onClose={onClose}>
        {join.address ? t('settings.network.join.joined_at', { ssid, address: join.address }) : t('settings.network.join.joined', { ssid })}
      </Notice>
    )
  const outcome = join.outcome && join.outcome !== 'joined' && join.outcome !== 'failed' ? join.outcome : null
  return (
    <Notice tone="bad" onClose={onClose}>
      {outcome ? t(`settings.network.join.outcome.${outcome}` as MessageKey, { ssid }) : t('settings.network.join.outcome.failed', { ssid, error: join.error ?? '' })}
    </Notice>
  )
}

function wifiLinkText(wifi: WifiStatus) {
  if (!wifi.adapter) return t('settings.network.blocked.no_wifi_adapter')
  if (wifi.enabled === false) return t('settings.network.off')
  const current = wifi.scan.current
  if (current && wifi.wifi.address) return t('settings.network.connected_to_at', { ssid: current.ssid, address: wifi.wifi.address })
  if (current) return t('settings.network.connected_to', { ssid: current.ssid })
  return linkText(wifi.wifi)
}

function linkText(link: NetworkLink) {
  if (!link.present) return t('settings.network.not_present')
  if (!link.up) return t('settings.network.not_connected')
  return link.address ? t('settings.network.connected_at', { address: link.address }) : t('settings.network.connected')
}

function SignalIcon({ signal }: { signal: number | null }) {
  if (signal == null) return <WifiOff size={16} className="text-ink-3" aria-hidden />
  const Icon = BAR_ICONS[wifiBars(signal)]
  // i18n-ignore: a signal level in dBm
  return <Icon size={16} className="text-ink-2" aria-label={`${signal} dBm`} />
}

interface NetworkRowProps {
  network: WifiNetwork
  canJoin: boolean
  choosing: boolean
  onChoose: () => void
  onJoin: (ssid: string, password: string | null) => Promise<string>
}

function NetworkRow({ network, canJoin, choosing, onChoose, onJoin }: NetworkRowProps) {
  const band = wifiBand(network.frequency)
  const security = network.security ? t(`settings.network.security.${network.security}` as MessageKey) : null
  const details = [band ? t('settings.network.band', { band }) : null, security].filter(Boolean).join(' · ')
  return (
    <li className="py-2 first:pt-0 last:pb-0">
      <div className="flex items-center gap-3">
        <SignalIcon signal={network.signal} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{network.ssid}</span>
            {network.current && <span className="pill tone-good pill-sm">{t('settings.network.current')}</span>}
          </div>
          {details && <div className="text-[12.5px] text-ink-3">{details}</div>}
        </div>
        {network.security && network.security !== 'open' && <Lock size={13} className="flex-none text-ink-3" aria-hidden />}
        {joinable(network) && (
          <button className="btn btn-sm flex-none" disabled={!canJoin && !choosing} aria-expanded={choosing} onClick={onChoose}>
            {choosing ? t('common.cancel') : t('settings.network.join.action')}
          </button>
        )}
      </div>
      {choosing && <JoinForm network={network} canJoin={canJoin} onJoin={onJoin} />}
    </li>
  )
}

function JoinForm({ network, canJoin, onJoin }: { network: WifiNetwork; canJoin: boolean; onJoin: NetworkRowProps['onJoin'] }) {
  const open = network.security === 'open'
  const [password, setPassword] = useState('')
  const [tried, setTried] = useState(false)
  const [sending, whileSending] = useBusy()
  const [error, setError] = useState('')
  const problem = open ? null : wifiPasswordProblem(password)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setTried(true)
    setError('')
    if (problem || !canJoin) return
    const refused = await whileSending(() => onJoin(network.ssid, open ? null : password))
    if (refused) setError(refused)
    else setPassword('')
  }

  return (
    <form className="mt-2.5 grid grid-cols-1 gap-2.5 rounded-lg border border-line p-3 [overflow-wrap:anywhere]" onSubmit={submit} noValidate>
      {open ? (
        <p className="m-0 text-[13px] text-ink-2">{t('settings.network.join.open', { ssid: network.ssid })}</p>
      ) : (
        <label className="grid gap-1 text-[13px]">
          <span className="text-ink-2">{t('settings.network.join.password_for', { ssid: network.ssid })}</span>
          <input className="field w-full" type="password" autoComplete="off" autoFocus maxLength={128} value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={tried && problem != null} />
        </label>
      )}
      <p className="m-0 text-[12.5px] text-ink-3">{t('settings.network.join.stays', { ssid: network.ssid })}</p>
      {tried && problem && <Notice tone="warn">{t(`settings.network.join.problem.${problem}` as MessageKey)}</Notice>}
      <ErrorNotice error={error} onClose={() => setError('')} />
      <div className="flex justify-end">
        <button type="submit" className="btn btn-primary btn-sm" disabled={sending || !canJoin}>
          {sending && <Spinner size={13} />} {t('settings.network.join.action')}
        </button>
      </div>
    </form>
  )
}
