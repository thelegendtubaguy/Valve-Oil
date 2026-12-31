import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Bell, Camera, ChevronLeft, ChevronRight, Disc3, Link2, Play, Puzzle, SlidersHorizontal, Tablet, Wifi, Wrench } from 'lucide-react'
import { Spinner } from '../components/ui'
import { DashboardPage, regionPage, type Placement } from '../dashboard'
import { useMedia } from '../lib/browser'
import { href, navigate, useSubPath } from '../lib/router'
import { useConnected, usePrinter } from '../state/printer'
import { readValveOilOnce } from '../state/valve-oil'
import { VO_SETTING_PAGES } from '../state/vo-settings'
import { locale, t, type MessageKey } from '../i18n'
import { GeneralSettings } from '../components/settings/General'
import { CameraSettings } from '../components/settings/Cameras'
import { PresetSettings } from '../components/settings/Presets'
import { TimelapseSettingsSection } from '../components/settings/Timelapse'
import { NotificationSettings } from '../components/settings/Notifications'
import { NetworkShareSettings } from '../components/settings/NetworkShare'
import { AddonsSettings, SpoolPlaceSettings } from '../components/settings/Addons'
import { TouchscreenSettings } from '../components/settings/Touchscreen'
import { NetworkSettings } from '../components/settings/Network'
import { PairedPrinterSettings } from '../components/settings/PairedPrinters'
import { PasswordSettings } from '../components/settings/Password'
import { VoSettingCards } from '../components/settings/PrinterSettings'
import { SettingsRowTarget } from '../components/settings/common'
import { SettingsSearch } from '../components/settings/SettingsSearch'
import type { SearchEntry } from '../components/settings/search-settings'

// Settings, one section per sub-route (#/settings/cameras). Wide screens show the list of sections beside the open one;
// phones show the list on #/settings and each section on its own page. Updates and
// versions are System's Updates tab.

// `key` names the section's label and description in the settings messages (settings.sections.<key>).
type Section = { id: string; key: string; icon: ReactNode; body: () => ReactNode; alias?: MessageKey }

function CameraAndTimelapse() {
  const timelapse = usePrinter((s) => s.server?.components?.includes('timelapse') === true)
  return (
    <>
      <CameraSettings />
      {timelapse && <TimelapseSettingsSection />}
    </>
  )
}

const I = 17
const SECTIONS: Section[] = [
  { id: 'general', key: 'general', icon: <SlidersHorizontal size={I} />, body: () => <GeneralSettings /> },
  { id: 'touchscreen', key: 'touchscreen', icon: <Tablet size={I} />, body: () => <TouchscreenSettings /> },
  { id: 'printing', key: 'printing', icon: <Play size={I} />, body: () => <VoSettingCards groups={VO_SETTING_PAGES.printing} /> },
  { id: 'filament', key: 'filament', icon: <Disc3 size={I} />, alias: 'settings.search.alias.filament', body: () => (
    <>
      <VoSettingCards groups={['filament', 'humidity']} />
      <PresetSettings />
      <SpoolPlaceSettings />
      <VoSettingCards groups={['box_advanced']} />
    </>
  ) },
  { id: 'hardware', key: 'hardware', icon: <Wrench size={I} />, body: () => <VoSettingCards groups={VO_SETTING_PAGES.hardware} /> },
  { id: 'camera', key: 'camera', icon: <Camera size={I} />, body: () => <CameraAndTimelapse /> },
  { id: 'alerts', key: 'alerts', icon: <Bell size={I} />, alias: 'settings.search.alias.alerts', body: () => (
    <>
      <NotificationSettings />
      <VoSettingCards groups={VO_SETTING_PAGES.alerts} />
    </>
  ) },
  { id: 'network', key: 'network', icon: <Wifi size={I} />, alias: 'settings.search.alias.network', body: () => (
    <>
      <NetworkSettings />
      <NetworkShareSettings />
      <PasswordSettings />
    </>
  ) },
  { id: 'addons', key: 'addons', icon: <Puzzle size={I} />, alias: 'settings.search.alias.addons', body: () => <AddonsSettings /> },
  { id: 'printers', key: 'printers', icon: <Link2 size={I} />, body: () => <PairedPrinterSettings /> },
]
// Where the sections people have links to went.
const MOVED: Record<string, string> = {
  printer: 'printing', presets: 'filament', cameras: 'camera', timelapse: 'camera', notifications: 'alerts',
  share: 'network', password: 'network',
}
/** General first, as the page Settings opens on, then the rest by name in the language shown. */
const inOrder = () => {
  const [general, ...rest] = SECTIONS
  return [general, ...rest.sort((a, b) => sectionLabel(a).localeCompare(sectionLabel(b), locale()))]
}
const sectionLabel = (s: Section) => t(`settings.sections.${s.key}.label` as MessageKey)
const sectionSub = (s: Section) => t(`settings.sections.${s.key}.sub` as MessageKey)
const VALVE_OIL_NAME = 'Valve Oil'

export function SettingsScreen() {
  useEffect(readValveOilOnce, [])
  const [sub, setting] = useSubPath()
  const open = useConnected()
  const sections = inOrder()
  const current = sections.find((s) => s.id === (MOVED[sub] ?? sub))
  useEffect(() => {
    if (sub === 'about') navigate('system', 'updates')
    if (sub === 'toolhead') navigate('control', 'move')
  }, [sub])
  const wide = useMedia('(min-width: 1024px)')
  const showNavigation = wide || !current
  const showSection = wide || !!current
  const placements: Placement[] = [
    ...(showNavigation ? [{ id: 'navigation', x: 0, y: 0, width: 1, sizing: 'intrinsic' as const, sticky: wide }] : []),
    ...(showSection ? [{ id: 'section', x: wide ? 1 : 0, y: wide ? 0 : 1, width: wide ? 3 : 1, sizing: 'intrinsic' as const }] : []),
  ]
  const searchSections: SearchEntry[] = [
    ...sections.map((s) => ({
      section: s.id,
      title: sectionLabel(s),
      description: sectionSub(s),
      aliases: s.alias && t(s.alias),
    })),
    { section: 'updates', route: ['system', 'updates'], title: t('updates.title'), description: t('settings.screen.valve_oil_sub'), aliases: `${VALVE_OIL_NAME} ${t('settings.search.alias.updates')}` },
  ]
  const definition = regionPage({
    route: 'settings',
    title: current ? (
      <span className="flex items-center gap-1.5">
        <a href={href('settings')} className="iconbtn -ml-2 lg:hidden" aria-label={t('settings.screen.back')}>
          <ChevronLeft size={20} />
        </a>
        <span className="lg:hidden">{sectionLabel(current)}</span>
        <span className="hidden lg:inline">{t('app.nav.settings')}</span>
      </span>
    ) : t('app.nav.settings'),
    regions: {
      navigation: () => (
        <SectionList beside={wide} open={current?.id}>
          <SettingsSearch sections={searchSections} connected={open}>
            {sections.map((s) => (
              <NavRow key={s.id} href={href('settings', s.id)} icon={s.icon} title={sectionLabel(s)} sub={sectionSub(s)} on={(current ?? (sub ? undefined : sections[0]))?.id === s.id} />
            ))}
          </SettingsSearch>
        </SectionList>
      ),
      section: () => (
        <div className="grid min-w-0 grid-cols-1 content-start gap-3.5">
          {/* The database is read on mount, so the sections wait for Moonraker to answer. */}
          {open ? (
            <SettingsRowTarget.Provider value={current ? setting : undefined}>
              {(current ?? sections[0]).body()}
            </SettingsRowTarget.Provider>
          ) : (
            <div className="card flex items-center gap-2.5 text-ink-2">
              <Spinner size={14} /> {t('settings.screen.waiting')}
            </div>
          )}
        </div>
      ),
    },
    grid: { mode: 'flow', columns: wide ? 4 : 1, gap: 14, placements },
  })
  // On a wide screen the list and section stop growing, so a setting's name and its control stay near each other.
  return (
    <div className="flex max-w-[1240px] flex-1 flex-col">
      <DashboardPage definition={definition} />
    </div>
  )
}

/** The space under the list, as under the page. */
const LIST_MARGIN = 18

/**
 * The list of sections. Beside a section it's no taller than the window shows of the page, scrolling by itself when
 * it's longer, with the open section's row in view.
 */
function SectionList({ beside, open, children }: { beside: boolean; open?: string; children: ReactNode }) {
  const [room, setRoom] = useState<number>()
  const list = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const el = list.current
    if (!beside || !el) return
    let scroller = el.parentElement
    while (scroller && getComputedStyle(scroller).overflowY !== 'auto') scroller = scroller.parentElement
    if (!scroller) return
    const page = scroller
    // The list sticks to the top as the page scrolls, so its own place is the grid's.
    const grid = el.closest('.dashboard-grid') ?? el
    const measure = () => setRoom(page.clientHeight - (grid.getBoundingClientRect().top - page.getBoundingClientRect().top + page.scrollTop) - LIST_MARGIN)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(page)
    return () => observer.disconnect()
  }, [beside])
  useLayoutEffect(() => {
    const el = list.current
    const row = el?.querySelector<HTMLElement>('[aria-current]')
    if (!beside || !el || !row) return
    const top = row.getBoundingClientRect().top - el.getBoundingClientRect().top
    if (top < 0 || top + row.offsetHeight > el.clientHeight) el.scrollTop += top - (el.clientHeight - row.offsetHeight) / 2
  }, [beside, open, room])
  return (
    // The padding leaves room for the rows' outlines, which a scroller would cut off.
    <nav ref={list} className={`grid ${beside ? '-m-1 content-start gap-1 overflow-y-auto p-1' : 'gap-1.5'}`} style={beside ? { maxHeight: room } : undefined} aria-label={t('settings.screen.sections')}>
      {children}
    </nav>
  )
}

/** A link in the list of sections; `on` is given for a section, which is outlined when open and has an arrow only on phones. */
function NavRow({ href, icon, title, sub, subClass = 'text-ink-3', on }: { href: string; icon: ReactNode; title: string; sub?: string; subClass?: string; on?: boolean }) {
  return (
    <a href={href} className={`link-row py-2.5! lg:py-1.5! ${on ? 'lg:shadow-[0_0_0_1px_var(--accent)]!' : ''}`} aria-current={on ? 'page' : undefined}>
      <span className={`ic h-[34px]! w-[34px]! lg:h-7! lg:w-7! ${on ? 'lg:bg-accent-tint!' : ''}`}>{icon}</span>
      <span className="min-w-0 flex-1">
        <span className={`block font-semibold ${on ? 'lg:text-accent-ink' : ''}`}>{title}</span>
        {sub && <span className={`block truncate text-[12px] ${subClass}`}>{sub}</span>}
      </span>
      <ChevronRight size={16} className={`flex-none text-ink-3 ${on == null ? '' : 'lg:hidden'}`} />
    </a>
  )
}
