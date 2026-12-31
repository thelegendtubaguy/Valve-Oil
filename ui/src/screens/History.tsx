import type { ReactNode } from 'react'
import { Empty, Segmented } from '../components/ui'
import { DashboardPage, regionPage, stack } from '../dashboard'
import { href, useSubPath } from '../lib/router'
import { useWide } from '../lib/browser'
import { useComponent, useHistoryFeed } from '../state/history'
import { usePrintQueue } from '../state/print-queue'
import { useBoxPresent } from '../state/box'
import { useFlows, useFlowsFeed } from '../state/box-flows'
import { StatsCard } from '../components/history/StatsCard'
import { JobsCard } from '../components/history/JobsCard'
import { QueueTab } from '../components/history/QueueTab'
import { FlowsTab } from '../components/box/flows/FlowsTab'
import { TimelapseTab } from '../components/history/TimelapseTab'
import { t } from '../i18n'

type Tab = 'jobs' | 'queue' | 'timelapse' | 'box'

/** Print history and stats, the queued prints, timelapses, and what the QIDI Box's flows did. */
export function HistoryScreen() {
  useHistoryFeed()
  const [sub] = useSubPath()
  const hasHistory = useComponent('history')
  const queue = usePrintQueue()
  const hasTimelapse = useComponent('timelapse')
  // A printer whose Box was taken off still lists what it did.
  const recorded = useFlows((s) => s.recorded)
  const hasBox = useBoxPresent() || recorded === true
  const queued = queue?.entries.reduce((sum, e) => sum + e.copies, 0) ?? 0
  const tabs: { value: Tab; label: ReactNode; href: string }[] = [
    { value: 'jobs', label: t('history.tab_jobs'), href: href('history') },
    ...(queue ? [{ value: 'queue' as const, label: <>{t('history.tab_queue')}{queued > 0 && <span className="pill tone-accent px-1.5 py-0 text-[11px]">{queued}</span>}</>, href: href('history', 'queue') }] : []),
    ...(hasTimelapse ? [{ value: 'timelapse' as const, label: t('settings.sections.timelapse.label'), href: href('history', 'timelapse') }] : []),
    ...(hasBox ? [{ value: 'box' as const, label: t('flows.tab'), href: href('history', 'box') }] : []),
  ]
  const tab: Tab = sub === 'queue' && !!queue ? 'queue' : sub === 'timelapse' && hasTimelapse === true ? 'timelapse' : sub === 'box' && (hasBox || recorded == null) ? 'box' : 'jobs'
  useFlowsFeed(tab === 'box')
  // On a phone the stats fill most of the screen, so they follow the jobs.
  const wide = useWide()
  const ids = tab === 'jobs' ? (hasHistory === false ? ['unavailable'] : wide ? ['stats', 'jobs'] : ['jobs', 'stats']) : [tab]
  const definition = regionPage({
    route: 'history', title: t('app.nav.history'),
    actions: tabs.length > 1 && <Segmented value={tab} options={tabs} label={t('history.sections')} />,
    regions: {
      stats: () => <StatsCard />,
      jobs: () => <JobsCard />,
      queue: { available: !!queue, render: () => <QueueTab /> },
      timelapse: { available: hasTimelapse === true, render: () => <TimelapseTab /> },
      box: () => <FlowsTab />,
      unavailable: () => <Empty>{t('history.no_component')}</Empty>,
    },
    grid: stack(ids),
  })
  return <DashboardPage definition={definition} />
}
