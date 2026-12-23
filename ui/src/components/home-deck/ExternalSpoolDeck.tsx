// Home's card for the external spool on a printer with no QIDI Box: what it holds, editing it, and loading and
// unloading it, as the touchscreen does. With a Box, the Box card shows the external spool with the slots.
import { CircleDot } from 'lucide-react'
import { Operation } from '../box/Operation'
import { SlotPanel } from '../box/SlotPanel'
import { slotByIndex, useBox, QIDI_BOX_EXTERNAL_SLOT } from '../../state/box'
import { t } from '../../i18n'
import { Card } from '../ui'
import { usePhoneFold } from './fold'
import { FilamentLibraryLink } from './BoxDeck'

export function ExternalSpoolDeck() {
  const box = useBox()
  const slot = slotByIndex(box, QIDI_BOX_EXTERNAL_SLOT)
  const fold = usePhoneFold('external-spool')
  if (!box.hasController || !slot) return null
  return (
    <Card
      fold={fold}
      icon={<CircleDot size={14} />}
      title={t('box.external_spool')}
      asideClassName="flex items-center gap-0.5"
      aside={<FilamentLibraryLink />}
    >
      <div className="grid gap-3">
        {(box.task || box.sent) && <Operation box={box} />}
        <SlotPanel box={box} slot={slot} />
      </div>
    </Card>
  )
}
