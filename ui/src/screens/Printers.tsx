import { Empty, Loading } from '../components/ui'
import { PrinterCard } from '../components/printers/PrinterCard'
import { PrintStats } from '../components/printers/PrintStats'
import { DashboardPage, regionPage, stack } from '../dashboard'
import { href } from '../lib/router'
import { useMenu, usePeersAway } from '../state/peers'
import { t } from '../i18n'

/** Every paired printer at a glance, and what they printed. */
export function PrintersScreen() {
  const { printers } = useMenu()
  const away = usePeersAway()
  const definition = regionPage({
    route: 'printers', title: t('app.nav.printers'),
    regions: {
      cards: () => (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,320px),1fr))] gap-3.5 sm:auto-rows-fr">
          {printers.map((p) => <PrinterCard key={p.id} printer={p} printers={printers} />)}
        </div>
      ),
      stats: () => <PrintStats />,
      none: () => away == null ? <Loading /> : (
        <Empty>
          {away ? t('printers.no_answer') : t('printers.overview.none')}{' '}
          <a className="font-semibold text-accent-ink" href={href('settings', 'printers')}>{t('settings.sections.printers.label')}</a>
        </Empty>
      ),
    },
    grid: stack(printers.length ? ['cards', 'stats'] : ['none']),
  })
  return <DashboardPage definition={definition} />
}
