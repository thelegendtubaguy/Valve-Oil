import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import {
  Cpu,
  Disc3,
  Ellipsis,
  ExternalLink,
  Folder,
  Grid3x3,
  History,
  House,
  LoaderCircle,
  MonitorSmartphone,
  Moon,
  Move,
  Printer3d,
  SlidersHorizontal,
  SquareTerminal,
  Sun,
  TriangleAlert,
} from 'lucide-react'
import { href, useOnUpdates, useRoute, useSubPath, type Route } from './lib/router'
import { homeEditing } from './lib/home-interaction'
import type { DashboardRoutes } from './dashboard/model'
import { client, usePrinter } from './state/printer'
import { overviewHref, useAwayPrinter, useHasOverview, useMenu, usePrinterOrigin } from './state/peers'
import { useJobActive, useResuming, jobProgress } from './state/job'
import { blankTagKey, useBlankTagQuestion, useBoxBusy, useRunOutQuestion } from './state/box'
import { dismissReinstall, useWarnings } from './state/warnings'
import type { VoPrinterWarning } from './qidi/vo-printer-warnings'
import { shaperWarning, supportsCalibration } from './components/tune/full-calibration'
import { Toasts, attempt } from './components/toast'
import { UploadsPanel } from './components/Upload'
import { PrinterAlerts } from './components/printers/Alerts'
import { OtherPrinters, PrinterMenu } from './components/printers/PrinterMenu'
import { PairingHost } from './components/printers/PairingHost'
import { OfferStrip, SameItemsStrip } from './components/printers/Strips'
import { BedScrewsDialog, ManualProbeDialog } from './components/tune/HelperDialogs'
import { AskHost, Loading, Notice, Strip, confirm, useModalFocus } from './components/ui'
import { NoPrinter } from './components/printers/NoPrinter'
import { PrinterLogo } from './components/PrinterLogo'
import { NotificationsButton } from './components/Notifications'
import { ProbeOffsetNoticeDialog } from './components/ProbeOffsetNotice'
import { CaseLightButton } from './components/CaseLightButton'
import { HealthButton } from './components/Panels'
import { useUiSetting } from './components/settings/fluidd'

import { useUpdateRunning, useValveOilView, valveOil } from './state/valve-oil'
import { useUninstallShown } from './state/uninstall'
import { UninstallScreen } from './components/updates/Uninstall'
import { useMedia } from './lib/browser'
import { useResize } from './lib/resize'
import { useStore } from './lib/store'
import { useSpoolPlace } from './components/spoolman/library-store'
import { installStepText, installTitle } from './components/updates/Install'
import { fluiddUrl } from './lib/links'
import { useTheme } from './lib/theme'
import { useApplyIdentity } from './state/identity'
import { t, type MessageKey } from './i18n'
import { confirmAndSaveConfig } from './components/save-config'
import { launcher, togglePopOut } from './components/ssh-console/launcher'
import { screenWindow, toggleScreenWindow } from './components/system/screen-window'
import { openJob } from './components/lubricate/open'
import { LoadBoundary } from './lib/load-recovery'

// Every route loads its own screen when first opened.
const HomeScreen = lazy(() => import('./screens/Home').then((m) => ({ default: m.HomeScreen })))
const PrintersScreen = lazy(() => import('./screens/Printers').then((m) => ({ default: m.PrintersScreen })))
const FilesScreen = lazy(() => import('./screens/Files').then((m) => ({ default: m.FilesScreen })))
const ControlScreen = lazy(() => import('./screens/Control').then((m) => ({ default: m.ControlScreen })))
const ConsoleScreen = lazy(() => import('./screens/Console').then((m) => ({ default: m.ConsoleScreen })))
const TuneScreen = lazy(() => import('./screens/Tune').then((m) => ({ default: m.TuneScreen })))
const HistoryScreen = lazy(() => import('./screens/History').then((m) => ({ default: m.HistoryScreen })))
const SystemScreen = lazy(() => import('./screens/System').then((m) => ({ default: m.SystemScreen })))
const FilamentsScreen = lazy(() => import('./screens/Filaments').then((m) => ({ default: m.FilamentsScreen })))
const SettingsScreen = lazy(() => import('./screens/Settings').then((m) => ({ default: m.SettingsScreen })))
// The SSH console's pop-out window and questions, once the console has opened on this page.
const ConsoleHost = lazy(() => import('./components/ssh-console/Host'))
const ScreenWindowHost = lazy(() => import('./components/system/ScreenWindow'))
// The dialog of a lubrication job, once one is opened.
const LubricateHost = lazy(() => import('./components/lubricate/Lubricate').then((m) => ({ default: m.LubricateHost })))
// The question about a QIDI Box spool with a blank tag, once there is one.
const RunOutDialog = lazy(() => import('./components/box/RunOutDialog').then((m) => ({ default: m.RunOutDialog })))
const BlankTagDialog = lazy(() => import('./components/box/BlankTagDialog').then((m) => ({ default: m.BlankTagDialog })))

// Labels are message keys, looked up while rendering.
type NavItem = { route: Route; path?: string; labelKey: MessageKey; icon: ReactNode; mobile?: boolean }
const I = 22
const NAV: NavItem[] = [
  { route: 'home', labelKey: 'app.nav.home', icon: <House size={I} />, mobile: true },
  { route: 'printers', labelKey: 'app.nav.printers', icon: <Printer3d size={I} /> },
  { route: 'files', labelKey: 'app.nav.files', icon: <Folder size={I} />, mobile: true },
  { route: 'filaments', labelKey: 'app.nav.library', icon: <Disc3 size={I} /> },
  { route: 'control', labelKey: 'app.nav.control', icon: <Move size={I} />, mobile: true },
  { route: 'console', labelKey: 'app.nav.console', icon: <SquareTerminal size={I} /> },
  { route: 'tune', labelKey: 'app.nav.tune', icon: <Grid3x3 size={I} /> },
  { route: 'history', labelKey: 'app.nav.history', icon: <History size={I} /> },
  { route: 'system', labelKey: 'app.nav.system', icon: <Cpu size={I} /> },
]
const NAV_END: NavItem[] = [
  { route: 'settings', labelKey: 'app.nav.settings', icon: <SlidersHorizontal size={I} /> },
]

const SCREENS: DashboardRoutes = {
  home: HomeScreen, printers: PrintersScreen, files: FilesScreen, filaments: FilamentsScreen,
  control: ControlScreen, console: ConsoleScreen, tune: TuneScreen,
  history: HistoryScreen, system: SystemScreen, settings: SettingsScreen,
}

/** Where an entry leads. Printers is the first printer's page, whichever printer is shown. */
const navHref = (n: NavItem) => (n.route === 'printers' ? overviewHref() : href(n.route, n.path ?? ''))

/** The navigation's entries that this printer has, but for those at its end. */
export function useNav() {
  const overview = useHasOverview()
  // Library opens on the spools, and has only the filament library while they're kept nowhere.
  const spoolPlace = useSpoolPlace()
  return NAV.filter((n) => n.route !== 'printers' || overview).map((n) => (n.route === 'filaments' && spoolPlace ? { ...n, path: 'spools' } : n))
}

export function App() {
  const route = useRoute()
  const conn = usePrinter((s) => s.conn)
  const klippy = usePrinter((s) => s.klippy)
  // Klipper has answered on this page before, or on the last one in this browser (its saved state), with its objects
  // and the commands it knows, which decide some buttons (Cut, In and Out). Both stay through a restart.
  const hadKlipper = usePrinter((s) => s.objects.length > 0 && s.commands.length > 0)
  const connLost = usePrinter((s) => s.connLost)
  // Screens draw from the printer's last state while the first connection opens, and stay up when a connection that
  // was open drops (with the strip above), so a phone waking or a Wi-Fi blip doesn't rebuild every screen.
  const wasOpen = usePrinter((s) => s.wasOpen)
  const keepScreens = hadKlipper && (wasOpen || (conn === 'connecting' && !connLost))
  // Uninstalling removes Valve Oil UI itself, so nothing else on the page is used until it ends.
  const uninstalling = useUninstallShown()
  useApplyIdentity()
  const railRef = useMoreBelow<HTMLElement>()
  const nav = useNav()
  const stripsRef = useMoreBelow<HTMLDivElement>()

  const Screen = SCREENS[route]
  let body: ReactNode
  // Updates talks to Valve Oil's status service, not Moonraker, so it stays up while an update restarts Moonraker.
  // Printers is about all the paired printers, so it stays up whatever the shown one does.
  const onUpdates = useOnUpdates()
  const waits = !onUpdates && route !== 'printers'
  if (waits && conn !== 'open' && !keepScreens) body = <NotReady connecting={conn === 'connecting'} />
  // On a fresh page, wait for Klipper's first answer, so the screen doesn't draw empty and then rearrange itself.
  else if (waits && klippy === 'unknown' && !hadKlipper) body = <Loading className="py-16" size={24} />
  // Every other screen stays up while Klipper restarts or is stopped, as in Fluidd: it shows what Klipper last
  // reported, the camera keeps running, and the strip above says what Klipper is doing.
  else body = <Suspense fallback={<Loading className="py-16" size={24} />}><Screen /></Suspense>
  if (uninstalling) return <UninstallScreen />
  return (
    <div className="relative flex h-full">
      <aside ref={railRef} className="rail hidden md:flex">
        <a href={href('home')} className="rail-logo" title="Valve Oil" aria-label={t('app.nav.home')}>
          <PrinterLogo height={40} />
        </a>
        {nav.map((n) => (
          <RailItem key={n.route} item={n} on={route === n.route} />
        ))}
        <div className="mt-auto" />
        {NAV_END.map((n) => (
          <RailItem key={n.route} item={n} on={route === n.route} />
        ))}
      </aside>
      <main className="flex min-w-0 flex-1 flex-col">
        <TopBar />
        {/* On a phone or in a short window these scroll in at most part of the page's height, which leaves the page usable. */}
        <div ref={stripsRef} className="strips">
          <div>
            <UpdateBanner />
            <Warnings />
            {klippy !== 'ready' && klippy !== 'unknown' && conn === 'open' && !onUpdates && <KlippyStrip />}
            {conn !== 'open' && connLost && (keepScreens || route === 'printers') && !onUpdates && <ConnStrip />}
            <OfferStrip />
            <SameItemsStrip />
          </div>
        </div>
        <PageScroller>
          {/* A screen that can't load, as after an update under this tab, doesn't take the rest of the page with it. */}
          <LoadBoundary key={route}>{body}</LoadBoundary>
        </PageScroller>
        <MobileNav nav={nav} route={route} />
      </main>
      {/* Alerts, toasts, uploads, and the minimized SSH console stack up from the page's bottom, so none covers another. */}
      <div className="page-foot">
        <PrinterAlerts />
        <Toasts />
        {/* Uploads started on any screen keep showing their progress here. */}
        <UploadsPanel />
        <SshConsoleHost />
      </div>
      {/* Klipper's manual probe and bed screws helpers wait for the operator wherever they started from, as in Fluidd. */}
      {conn === 'open' && (
        <>
          <ManualProbeDialog />
          <BedScrewsDialog />
        </>
      )}
      {/* A probe Z offset reset holds prints until someone acknowledges it, so it covers every screen. */}
      <ProbeOffsetNoticeDialog />
      {/* A spool with a blank tag asks which filament it is wherever the operator is. */}
      <LubricateJobHost />
      <BlankTagHost />
      <RunOutHost />
      {/* So does another printer that wants to pair. */}
      <PairingHost />
      <AskHost />
      <ScreenHost />
    </div>
  )
}

/** Marks a scroller with `data-more-below` while there is more under what it shows, which fades its bottom edge (styles.css). */
function useMoreBelow<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  // The uninstall screen takes the whole page, so the scroller can come and go.
  const uninstalling = useUninstallShown()
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const mark = () => el.toggleAttribute('data-more-below', el.scrollTop + el.clientHeight < el.scrollHeight - 1)
    const observer = new ResizeObserver(mark)
    observer.observe(el)
    for (const child of el.children) observer.observe(child)
    el.addEventListener('scroll', mark, { passive: true })
    return () => (observer.disconnect(), el.removeEventListener('scroll', mark))
  }, [uninstalling])
  return ref
}

/** What scrolls under the top bar. Every screen, tab, and section opens at its top. */
function PageScroller({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  const place = [useRoute(), ...useSubPath()].join('/')
  useLayoutEffect(() => {
    if (ref.current) ref.current.scrollTop = 0
  }, [place])
  return (
    <div ref={ref} className="min-h-0 flex-1 overflow-auto">
      <div className="flex min-h-full flex-col p-3.5 md:p-[18px]">{children}</div>
    </div>
  )
}

/** A part of the page loaded on its own, which shows nothing while it loads or when it can't. */
function Quiet({ children }: { children: ReactNode }) {
  return (
    <LoadBoundary quiet>
      <Suspense fallback={null}>{children}</Suspense>
    </LoadBoundary>
  )
}

/** The SSH console's window and questions, loaded the first time the console opens; Ctrl+` opens or closes the window. */
function SshConsoleHost() {
  const loaded = useStore(launcher, (l) => l.loaded)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!homeEditing() && e.ctrlKey && !e.altKey && !e.metaKey && (e.key === '`' || e.code === 'Backquote')) {
        e.preventDefault()
        e.stopPropagation()
        togglePopOut()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [])
  if (!loaded) return null
  return (
    <Quiet>
      <ConsoleHost />
    </Quiet>
  )
}

/** The open lubrication job, on whichever page opened it. */
function LubricateJobHost() {
  if (!useStore(openJob, (job) => job)) return null
  return (
    <Quiet>
      <LubricateHost />
    </Quiet>
  )
}

/** The question about a Box spool with a blank tag, one slot at a time; each spool's starts fresh. */
function BlankTagHost() {
  const question = useBlankTagQuestion()
  if (!question) return null
  return (
    <Quiet>
      <BlankTagDialog key={blankTagKey(question)} question={question} />
    </Quiet>
  )
}

/** The question about a Box slot that ran out, its rest still in the toolhead once the print has ended. */
function RunOutHost() {
  const slot = useRunOutQuestion()
  if (slot == null) return null
  return (
    <Quiet>
      <RunOutDialog slot={slot} />
    </Quiet>
  )
}

/** The Printer screen's window, loaded the first time it opens. */
function ScreenHost() {
  const popped = useStore(screenWindow, (s) => s.popped)
  const [loaded, setLoaded] = useState(popped)
  if (popped && !loaded) setLoaded(true)
  if (!loaded) return null
  return (
    <Quiet>
      <ScreenWindowHost />
    </Quiet>
  )
}

/** The top bar's button for a pop-out window, which a phone has under More. */
function WindowButton({ popped, label, icon, onClick }: { popped: boolean; label: string; icon: ReactNode; onClick: () => void }) {
  return (
    <button className={`iconbtn max-md:hidden ${popped ? 'window-on' : ''}`} onClick={onClick} aria-label={label} title={label} aria-pressed={popped}>
      {icon}
    </button>
  )
}

export function RailItem({ item, on }: { item: NavItem; on: boolean }) {
  return (
    <a href={navHref(item)} className={`rail-item ${on ? 'on' : ''}`} aria-current={on ? 'page' : undefined}>
      {item.icon}
      {t(item.labelKey)}
      {item.route === 'system' && <UpdatingBadge />}
    </a>
  )
}

function MobileNav({ nav, route }: { nav: NavItem[]; route: Route }) {
  const [more, setMore] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  const screenOpen = useStore(screenWindow, (s) => s.popped)
  const consoleOpen = useStore(launcher, (l) => l.popped)
  const origin = usePrinterOrigin()
  const main = nav.filter((n) => n.mobile)
  const rest = [...nav.filter((n) => !n.mobile), ...NAV_END]
  const inRest = rest.some((n) => n.route === route)
  const cls = (on: boolean) => `grid justify-items-center gap-1 px-2 text-[10.5px] font-semibold ${on ? 'text-accent-ink' : 'text-ink-3'}`
  // The More panel is modal for the keyboard, as a dialog is; focus goes back to More when it closes.
  useModalFocus(more, panelRef, () => setMore(false), triggerRef)
  return (
    <>
      {more && (
        <div className="fixed inset-0 z-40 md:hidden" onClick={() => setMore(false)}>
          <div
            ref={panelRef}
            role="dialog"
            aria-modal="true"
            aria-label={t('app.nav.more')}
            className="absolute inset-x-2 bottom-[72px] grid grid-cols-3 gap-1 rounded-2xl bg-surface p-2 sm:grid-cols-5 [&>*]:min-w-0"
            style={{ boxShadow: 'var(--shadow-overlay)' }}
            onClick={(e) => e.stopPropagation()}
          >
            {rest.map((n) => (
              <a key={n.route} href={navHref(n)} className={`rail-item ${route === n.route ? 'on' : ''}`} onClick={() => setMore(false)}>
                {n.icon}
                {t(n.labelKey)}
                {n.route === 'system' && <UpdatingBadge />}
              </a>
            ))}
            <button className={`rail-item ${screenOpen ? 'on' : ''}`} aria-pressed={screenOpen} onClick={() => (setMore(false), toggleScreenWindow())}>
              <MonitorSmartphone size={I} />
              {t('app.topbar.printer_screen')}
            </button>
            <button className={`rail-item ${consoleOpen ? 'on' : ''}`} aria-pressed={consoleOpen} onClick={() => (setMore(false), togglePopOut())}>
              <SquareTerminal size={I} />
              {t('app.topbar.ssh_console')}
            </button>
            {origin && (
              <a href={fluiddUrl(origin)} className="rail-item" onClick={() => setMore(false)}>
                <ExternalLink size={20} />
                Fluidd
              </a>
            )}
          </div>
        </div>
      )}
      <nav className="flex justify-around border-t border-line px-1.5 pt-2 pb-[max(10px,env(safe-area-inset-bottom))] md:hidden" style={{ background: 'var(--rail)' }}>
        {main.map((n) => (
          <a key={n.route} href={href(n.route)} className={cls(route === n.route)} onClick={() => setMore(false)}>
            {n.icon}
            {t(n.labelKey)}
          </a>
        ))}
        <button
          ref={triggerRef}
          className={`border-0 bg-transparent ${cls(inRest || more)}`}
          onClick={() => setMore(!more)}
          aria-expanded={more}
          aria-haspopup="dialog"
        >
          <Ellipsis size={I} />
          {t('app.nav.more')}
        </button>
      </nav>
    </>
  )
}

function UpdatingBadge() {
  const running = useUpdateRunning()
  const waiting = (useValveOilView()?.waiting.length ?? 0) > 0
  return running || waiting ? <span className="badge" title={t(running ? 'app.nav.updating' : 'updates.card.waiting')} /> : null
}

/** While Valve Oil updates the printer, on every screen, and through Moonraker and Klipper restarting for it. */
function UpdateBanner() {
  const running = useUpdateRunning()
  const onUpdates = useOnUpdates()
  const install = useStore(valveOil, (s) => (s.status?.progress?.state === 'running' ? s.status.progress : null))
  // System → Updates says the same in its own card.
  if (!running || onUpdates) return null
  return (
    <Strip>
      <Notice
        tone="warn"
        icon={<LoaderCircle size={16} className="spin" />}
        action={
          <a href={href('system', 'updates')} className="flex-none font-semibold text-accent-ink">
            {t('app.details')}
          </a>
        }
      >
        <b>{install ? `${installTitle(install)}.` : t('app.update_banner.updating')}</b>{' '}
        {install && <span className="text-ink-2">{installStepText(install)}. </span>}
        <span className="text-ink-2">{t('updates.dont_power_off')}</span>
      </Notice>
    </Strip>
  )
}

function StatusPill() {
  // Only the state and whole percent: the job's times change with every status update while printing.
  const [jobState, pct] = usePrinter((s) => {
    const state = s.status.print_stats?.state ?? 'standby'
    const displayProgress = (s.status.display_status?.progress ?? 0) as number
    const fileProgress = (s.status.virtual_sdcard?.progress ?? 0) as number
    return [state, state === 'printing' ? Math.floor(jobProgress({ displayProgress, fileProgress }) * 100) : 0] as const
  })
  const resuming = useResuming()
  const conn = usePrinter((s) => s.conn)
  const klippy = usePrinter((s) => s.klippy)
  const busy = useBoxBusy()
  const connLost = usePrinter((s) => s.connLost)
  const idle = usePrinter((s) => s.status.idle_timeout?.state as string | undefined)
  // Reconnect attempts after a drop stay Offline until one succeeds; only the first connection is loading.
  if ((conn === 'connecting' && !connLost) || (conn === 'open' && klippy === 'unknown')) return <span className="pill">{t('common.loading')}</span>
  if (conn !== 'open') return <span className="pill tone-bad">{t('app.status.offline')}</span>
  if (klippy !== 'ready') return <span className="pill tone-bad">{klippyPill(klippy)}</span>
  if (jobState === 'printing') return <span className="pill tone-accent">{t('app.status.printing', { pct })}</span>
  if (resuming) return <span className="pill tone-accent">{t('app.status.resuming')}</span>
  if (jobState === 'paused') return <span className="pill tone-warn">{t('common.paused')}</span>
  if (busy) return <span className="pill tone-warn">{t('app.status.box_busy')}</span>
  if (idle === 'Printing') return <span className="pill tone-accent">{t('app.status.busy')}</span>
  return null
}

/** Klipper's state in the top bar's pill. */
function klippyPill(klippy: string) {
  const known: Record<string, string> = { startup: t('app.status.klipper_startup'), error: t('app.status.klipper_error'), shutdown: t('app.status.klipper_shutdown'), disconnected: t('app.status.klipper_disconnected'), unknown: t('app.status.klipper_unknown') }
  return known[klippy] ?? t('app.status.klipper_state', { state: klippy })
}

/**
 * Nozzle, bed, and chamber at a glance, amber while heating, as across the top of the touchscreen. They show where the
 * bar has room for all of them. Where it doesn't, they wrap onto a line that the box's height hides.
 */
function MiniTemps() {
  const temps = usePrinter((s) =>
    (
      [
        ['nozzle', s.status.extruder],
        ['bed', s.status.heater_bed],
        ['chamber', s.status['heater_generic chamber']],
      ] as const
    )
      .flatMap(([label, o]) => (typeof o?.temperature === 'number' ? [`${label}:${Math.round(o.temperature)}:${typeof o.target === 'number' && o.target > 0 ? 1 : 0}`] : []))
      .join('|'),
  )
  if (!temps) return null
  return (
    <div className="hidden h-8 min-w-0 flex-1 flex-wrap justify-end overflow-hidden lg:flex">
      <span className="h-8" />
      <div className="flex h-8 flex-none items-center gap-3.5">
        {temps.split('|').map((entry) => {
          const [id, v, hot] = entry.split(':')
          const label = t(`app.heaters.${id}` as MessageKey)
          return (
            <span key={id} className={`num flex items-baseline gap-1 text-[13px] font-semibold ${hot === '1' ? 'text-accent-ink' : 'text-ink-2'}`} title={label}>
              <span className="text-[11px] font-semibold text-ink-3">{label}</span>
              {v}°
            </span>
          )
        })}
      </div>
    </div>
  )
}

/**
 * Klipper holds changes (a calibration, a saved mesh) until SAVE_CONFIG writes them to printer.cfg and restarts it.
 * Fluidd shows a save button whenever that's pending; so does this.
 */
function SaveConfigButton() {
  const pending = usePrinter((s) => !!s.status.configfile?.save_config_pending && s.klippy === 'ready')
  const items = usePrinter((s) => s.status.configfile?.save_config_pending_items as Record<string, unknown> | undefined)
  const printing = useJobActive()
  // Tune has it in its own notice, which says what changed.
  const onTune = useRoute() === 'tune'
  if (!pending || onTune) return null
  const sections = Object.keys(items ?? {})
  return (
    <button
      className="btn btn-sm btn-primary max-w-full whitespace-normal"
      disabled={printing}
      title={printing ? t('app.save_config.waits') : undefined}
      onClick={() =>
        confirmAndSaveConfig({
          title: t('app.save_config.confirm_title'),
          body: (
            <>
              {t('app.save_config.confirm_body')}
              {sections.length > 0 && <div className="mt-2">{t('app.save_config.changed', { sections: sections.join(', ') })}</div>}
            </>
          ),
          confirm: t('common.save_and_restart'),
        })
      }
    >
      {t('app.save_config.button')}
    </button>
  )
}

function TopBar() {
  const [theme, toggleTheme] = useTheme()
  const [confirmEstop] = useUiSetting('general.confirmOnEstop')
  const conn = usePrinter((s) => s.conn)
  // The operator's name for this printer, set in Settings, or else the model the installer detected (QIDI Max 4,
  // Plus 5, or Smart 5) from Valve Oil's status service.
  const [own] = useUiSetting('general.instanceName')
  const model = useStore(valveOil, (s) => s.status?.printer.name ?? null)
  const screenPopped = useStore(screenWindow, (s) => s.popped)
  const consolePopped = useStore(launcher, (l) => l.popped)
  const menu = useMenu()
  // With paired printers the name is the menu of them, so it's always there.
  const paired = menu.printers.length > 0
  const name = own.trim() || (paired ? (menu.printers.find((p) => p.id === menu.shown)?.name ?? model ?? t('printers.this_printer')) : '')
  // The buttons end the first row with the emergency stop, whatever the printer is doing. What doesn't fit beside them
  // goes on lines under the printer's name, and a phone has the name and state in a row of their own.
  return (
    <div className="topbar flex items-start gap-x-2 gap-y-1.5 border-b border-line px-3.5 py-2.5 pt-[max(10px,env(safe-area-inset-top))] max-sm:flex-wrap md:px-[18px] lg:gap-x-3" style={{ background: 'var(--page)' }}>
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 max-sm:contents lg:gap-x-3">
        <a href={href('home')} className="-mx-2 flex h-8 flex-none items-center px-2 md:hidden" aria-label={t('app.nav.home')}>
          <PrinterLogo height={30} />
        </a>
        {/* i18n-ignore: the product's wordmark */}
        <span className={`wordmark hidden h-8 items-center ${name ? 'xl:flex' : 'md:flex'}`}>VALVE OIL</span>
        {name && <span className="hidden text-ink-3 xl:inline">|</span>}
        {!name && model && (
          <>
            <span className="hidden text-ink-3 xl:inline">|</span>
            <span className="hidden min-w-0 truncate font-semibold text-ink-2 xl:inline">{model}</span>
          </>
        )}
        <div className="topbar-state max-sm:order-1 max-sm:flex max-sm:w-full max-sm:flex-wrap max-sm:items-center max-sm:gap-2 max-sm:empty:hidden sm:contents [&_.pill]:max-w-full [&_.pill]:[overflow-wrap:anywhere] [&_.pill]:whitespace-normal">
          {paired ? (
            <PrinterMenu name={name} printers={menu.printers} shown={menu.shown} />
          ) : name && (
            // Shrinks no further than its first letters, which tell printers apart.
            <span className="max-w-max flex-[1000_1_0%] truncate leading-8 font-semibold text-ink-2 max-sm:leading-6" style={{ minWidth: `${Math.min(name.length, 10)}ch` }} title={name}>
              {name}
            </span>
          )}
          <StatusPill />
          <SaveConfigButton />
        </div>
      </div>
      <MiniTemps />
      <div className="ml-auto flex flex-none items-center gap-2 lg:gap-3">
        <CaseLightButton />
        <WindowButton popped={screenPopped} label={t('app.topbar.printer_screen')} icon={<MonitorSmartphone size={17} />} onClick={toggleScreenWindow} />
        <WindowButton popped={consolePopped} label={t('app.topbar.ssh_console')} icon={<SquareTerminal size={17} />} onClick={togglePopOut} />
        <HealthButton />
        <NotificationsButton />
        {/* Home puts its view menu here while it is open (HomeLayoutMenu). */}
        <span id="vo-topbar-home" className="contents" />
        {/* A phone's row has no room for it beside the case light; Settings has the theme too. */}
        <button className="iconbtn max-md:hidden" onClick={toggleTheme} aria-label={t('app.topbar.switch_theme')} title={t('app.topbar.switch_theme')}>
          {theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}
        </button>
        <button
          className="estop flex-none max-[374px]:gap-1! max-[374px]:px-2!"
          disabled={conn !== 'open'}
          onClick={async () => {
            // Fluidd's "Confirm emergency stop" setting, shared with it.
            if (confirmEstop && !(await confirm({ title: t('app.topbar.estop_confirm_title'), body: t('app.topbar.estop_confirm_body'), confirm: t('app.topbar.estop'), danger: true }))) return
            attempt(() => client.call('printer.emergency_stop'))
          }}
          title={t('app.topbar.estop_title')}
        >
          <TriangleAlert size={14} /> <span className="hidden xl:inline">{t('app.topbar.estop')}</span>
          <span className="xl:hidden">{t('app.topbar.estop_short')}</span>
        </button>
      </div>
    </div>
  )
}

/** The warnings about a waiting release, QIDI firmware, or board firmware. */
const UPDATE_WAITING = /^valve_oil_(release|firmware|board)_waiting$/

/**
 * The printer's warnings. A phone or a short window shows the start of the most serious one, with a button for the rest,
 * so they leave room for the page.
 */
export function Warnings() {
  const small = useMedia('(max-width: 767px), (max-height: 640px)')
  const [all, setAll] = useState(false)
  // While an update runs, Klipper's word that it does repeats the update banner, or on Updates its card, and what's
  // waiting is being installed.
  const running = useUpdateRunning()
  const reported = useWarnings().filter((w) => !(running && (w.id === 'valve_oil_update_running' || UPDATE_WAITING.test(w.id))))
  const warnings = small ? [...reported].sort((a, b) => Number(b.level === 'error') - Number(a.level === 'error')) : reported
  const folded = small && !all
  const [clipped, setClipped] = useState(false)
  const first = warnings[0]
  const text = useResize<HTMLDivElement>((el) => setClipped(el.scrollHeight > el.clientHeight + 1), [folded, first?.id, first?.message], true)
  if (!first) return null
  const toggle = (label: string) => (
    <button className="border-0 bg-transparent p-0 font-semibold whitespace-nowrap text-ink underline" onClick={() => setAll(!all)} aria-expanded={all}>
      {label}
    </button>
  )
  const onClose = ({ reinstall }: VoPrinterWarning) => (reinstall ? () => dismissReinstall(reinstall) : undefined)
  const shown = (w: VoPrinterWarning) => (
    <>
      <b>{w.title}</b>
      {w.message && <span className="text-ink-2"> {warningText(w)}</span>}
    </>
  )
  if (folded)
    return (
      <Strip>
        <Notice tone={first.level === 'error' ? 'bad' : 'warn'} icon={<TriangleAlert size={16} />} onClose={onClose(first)}>
          <div className="sm:flex sm:items-end sm:gap-4">
            <div ref={text} className="line-clamp-2 min-w-0 sm:flex-1">
              {shown(first)}
            </div>
            <div className="flex flex-wrap gap-x-4 sm:flex-nowrap">
              <WarningLinks warning={first} />
              {warnings.length > 1 ? toggle(t('app.warnings.more', { n: warnings.length - 1 })) : clipped && toggle(t('app.klippy.message_all'))}
            </div>
          </div>
        </Notice>
      </Strip>
    )
  return (
    <Strip className="grid gap-1.5">
      {warnings.map((w) => (
        <Notice key={w.id} tone={w.level === 'error' ? 'bad' : 'warn'} icon={<TriangleAlert size={16} />} onClose={onClose(w)}>
          {shown(w)} <WarningLinks warning={w} />
        </Notice>
      ))}
      {small && <div className="text-right">{toggle(t('app.klippy.message_less'))}</div>}
    </Strip>
  )
}

/** A warning's message. A board's says where to report it, which its link does too, so the address reads as GitHub. */
const warningText = (w: VoPrinterWarning) => (w.url ? w.message.replace(/https:\/\/github\.com\/\S+/, 'GitHub') : w.message)

/** Where a warning sends the operator. */
function WarningLinks({ warning: w }: { warning: VoPrinterWarning }) {
  const route = useRoute()
  const sub = useSubPath()[0]
  const canCalibrate = usePrinter(supportsCalibration)
  return (
    <>
      {/* A board's issue link (checked by voPrinterWarnings). */}
      {w.url && more(w.url, t('app.warnings.support_issue'), true)}
      {canCalibrate && shaperWarning(w.id) && (route !== 'tune' || (sub && sub !== 'full')) && more(href('tune', 'full'), t('app.warnings.calibrate'))}
      {/* Valve Oil's update warnings, and a board it can't support yet, whose Boards entry says what to report. */}
      {(w.id.startsWith('valve_oil_') || w.id.includes('_firmware_unsupported')) && !(route === 'system' && sub === 'updates') && more(href('system', 'updates'), t('app.details'))}
    </>
  )
}

/** A link after a warning's text; an external one opens in a new tab. */
const more = (to: string, text: string, external?: boolean) => (
  <>
    {' '}
    <a href={to} target={external ? '_blank' : undefined} rel={external ? 'noopener noreferrer' : undefined} className="font-semibold whitespace-nowrap text-accent-ink underline">
      {text}
    </a>
  </>
)

function NotReady({ connecting }: { connecting: boolean }) {
  const away = useAwayPrinter()
  return (
    <NoPrinter title={away ? t('printers.away', { name: away.name }) : connecting ? t('app.conn.connecting') : t('app.conn.unreachable')} detail={away ? undefined : t('app.conn.trying', { url: client.wsUrl })}>
      {away && !away.first && <OtherPrinters />}
    </NoPrinter>
  )
}

function klippyTitle(klippy: string) {
  return klippy === 'startup' ? t('app.klippy.starting') : klippy === 'shutdown' ? t('app.klippy.stopped') : klippy === 'error' ? t('app.klippy.error') : t('app.klippy.not_running')
}

/** Above every screen but Updates while the connection is lost: the screens show the printer as it last was. */
function ConnStrip() {
  const away = useAwayPrinter()
  return (
    <Strip role="status">
      <Notice tone="bad" icon={<LoaderCircle size={16} className="spin" />}>
        <b>{away ? t('printers.away', { name: away.name }) : t('app.conn.unreachable')}</b> {!away && <span className="text-ink-2">{t('app.conn.trying', { url: client.wsUrl })}</span>}
      </Notice>
    </Strip>
  )
}

/** Above every screen but Updates while Klipper isn't ready: what it's doing and why, with the restarts. */
export function KlippyStrip() {
  const klippy = usePrinter((s) => s.klippy)
  const message = usePrinter((s) => s.klippyMessage)
  const updating = useUpdateRunning()
  const [all, setAll] = useState(false)
  // A reason of one or two lines, as a motor driver's fault has, shows whole. A longer one, such as a configuration
  // error, shows its first line and opens with Show all, so the strip keeps its height through a restart: Klipper's own
  // start message is three lines after a blank one.
  const lines = message.split('\n').map((l) => l.trim()).filter(Boolean)
  const long = lines.length > 2
  return (
    <Strip>
      <div className="tone-bad flex flex-wrap items-center gap-2.5 rounded-lg px-3 py-2">
        <TriangleAlert size={16} className="mt-0.5 flex-none self-start" />
        {/* Two lines even without a reason, so the strip doesn't change height as a restart moves on. */}
        <div className="min-h-[calc(2lh+2px)] min-w-0 flex-[1_1_15rem] text-ink [overflow-wrap:anywhere]">
          <b>{klippyTitle(klippy)}</b>
          {lines.length > 0 && (
            <div className={`mt-0.5 text-ink-2 sm:flex sm:gap-2 ${all ? 'sm:items-end' : 'sm:items-baseline'}`}>
              {/* A phone gives a longer reason's start two lines, with the button under them. */}
              <div className={`min-w-0 ${!long ? 'whitespace-pre-line' : all ? 'whitespace-pre-line sm:max-h-40 sm:overflow-auto' : 'max-sm:line-clamp-2 sm:truncate'}`}>{!long || all ? lines.join('\n') : lines[0]}</div>
              {long && (
                <button className="flex-none border-0 bg-transparent p-0 text-[12.5px] font-semibold whitespace-nowrap text-ink underline" onClick={() => setAll(!all)}>
                  {all ? t('app.klippy.message_less') : t('app.klippy.message_all')}
                </button>
              )}
            </div>
          )}
        </div>
        {klippy !== 'startup' && (
          <div className="flex flex-wrap gap-1.5">
            {/* Valve Oil stops and restarts Klipper itself while it updates; a restart from here could interrupt a board flash. */}
            {!updating && (
              <>
                <button className="btn btn-sm" onClick={() => attempt(() => client.call('printer.restart'))}>
                  {t('app.klippy.restart')}
                </button>
                <button className="btn btn-sm btn-primary" onClick={() => attempt(() => client.call('printer.firmware_restart'))}>
                  {t('app.klippy.firmware_restart')}
                </button>
              </>
            )}
            <a className="btn btn-sm" href={href('files', 'config')}>
              {t('app.klippy.edit_config')}
            </a>
            <a className="btn btn-sm" href={href('system', 'logs')}>
              {t('app.klippy.logs')}
            </a>
          </div>
        )}
      </div>
    </Strip>
  )
}
