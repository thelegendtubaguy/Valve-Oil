// How many cuts the filament cutter has made, which the printer counts (vo_cold_cut), and starting again for a new blade.
import { confirm } from '../ui'
import { boxCommands } from '../../state/box'
import { cutCount } from '../../state/box-model'
import { useKlippyReady, usePrinter } from '../../state/printer'
import { fmtAgo } from '../../lib/format'
import { t } from '../../i18n'
import { send } from '../control/common'

export function CutterBlade() {
  const cuts = cutCount(usePrinter((s) => s.status.vo_cold_cut))
  const ready = useKlippyReady()
  if (!cuts) return null
  const { total, blade, since, replaced } = cuts
  const line = replaced
    ? [t('box.cutter.cuts', { count: blade }), t('box.cutter.replaced', { ago: fmtAgo(replaced) }), t('box.cutter.total', { count: total })]
    : total
      ? [t('box.cutter.cuts', { count: blade }), ...(since ? [t('box.cutter.started', { ago: fmtAgo(since) })] : [])]
      : [t('box.cutter.none')]
  const replace = async () => {
    if (await confirm({ title: t('box.cutter.ask'), body: t('box.cutter.ask_body'), confirm: t('box.cutter.blade_replaced') })) await send(boxCommands.bladeReplaced())
  }
  return (
    <div className="flex items-center gap-4 border-t border-line py-3">
      <div className="min-w-0 flex-1">
        <div className="font-semibold">{t('box.cutter.title')}</div>
        <div className="num text-[12.5px] text-ink-3">{line.join(' · ')}</div>
      </div>
      {blade > 0 && (
        <button className="btn btn-sm" disabled={!ready} onClick={() => void replace()}>
          {t('box.cutter.blade_replaced')}
        </button>
      )}
    </div>
  )
}
