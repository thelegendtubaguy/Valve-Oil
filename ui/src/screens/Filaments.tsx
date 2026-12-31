import { useEffect, useState } from 'react'
import { Card, Segmented } from '../components/ui'
import { FilamentLibrary } from '../components/box/filaments/FilamentsRegions'
import { useFilamentEditing } from '../components/box/filaments/editing'
import { useSpoolPlace } from '../components/spoolman/library-store'
import { ServerSpoolPage } from '../components/spoolman/ServerSpoolPage'
import { SpoolList } from '../components/spoolman/SpoolList'
import { SpoolmanList } from '../components/spoolman/SpoolmanList'
import { SpoolPage } from '../components/spoolman/SpoolPage'
import type { Spool } from '../components/spoolman/spoolman'
import { startCatalog } from '../components/spoolman/store'
import { DashboardPage, regionPage, stack } from '../dashboard'
import { href, useSubPath } from '../lib/router'
import { t } from '../i18n'

/** The spools the printer or a Spoolman server keeps, and the printer's filament library, which `#/filaments` alone opens. */
export function FilamentsScreen() {
  const [sub] = useSubPath()
  const place = useSpoolPlace()
  const editing = useFilamentEditing()
  const tab = place && sub === 'spools' ? 'spools' : 'library'
  const definition = regionPage({
    route: 'filaments',
    title: t('app.nav.library'),
    actions: (
      <>
        {place && (
          <Segmented
            value={tab}
            label={t('box.filaments.sections')}
            options={[
              { value: 'spools', label: t('printers.share.spools'), href: href('filaments', 'spools') },
              { value: 'library', label: t('box.filaments.title'), href: href('filaments') },
            ]}
          />
        )}
        {tab === 'library' && editing.buttons}
      </>
    ),
    regions: {
      spools: () => (place === 'spoolman' ? <ServerSpools /> : <Spools />),
      library: () => <FilamentLibrary editing={editing} />,
    },
    grid: stack([tab]),
  })
  return <DashboardPage definition={definition} />
}

function Spools() {
  const [open, setOpen] = useState<Spool | null>(null)
  return (
    <Card>
      <SpoolList onPick={setOpen} toolsClassName="[@media(height>=36rem)]:top-0" none={t('spoolman.library.none')} />
      {open && <SpoolPage key={open.id} spool={open} onClose={() => setOpen(null)} />}
    </Card>
  )
}

/** Spoolman's spools, read while the page shows. */
function ServerSpools() {
  const [open, setOpen] = useState<Spool | null>(null)
  useEffect(startCatalog, [])
  return (
    <Card>
      <SpoolmanList onPick={setOpen} toolsClassName="[@media(height>=36rem)]:top-0" />
      {open && <ServerSpoolPage key={open.id} spool={open} onClose={() => setOpen(null)} />}
    </Card>
  )
}
