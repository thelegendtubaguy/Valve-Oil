// A small ? beside a calibration's title that opens what it does and how to use what it finds. The text is in
// tune.json's `help`, one entry per topic.
import { useEffect } from 'react'
import { CircleHelp } from 'lucide-react'
import { useAnchoredPopup } from '../../lib/anchored'
import { t, type MessageKey } from '../../i18n'

export const HELP_TOPICS = ['mesh', 'leveling', 'soak', 'probe_accuracy', 'load_cell', 'endstops', 'live', 'shake', 'peaks', 'input_shaper', 'belts', 'vibrations', 'axes_map', 'skew', 'pressure_advance', 'max_flow'] as const
export type HelpTopic = (typeof HELP_TOPICS)[number]

export const helpKey = (topic: HelpTopic, part: 'title' | 'what' | 'use') => `tune.help.${topic}.${part}` as MessageKey

export function HelpTip({ topic }: { topic: HelpTopic }) {
  const { open, setOpen, ref, button, popup } = useAnchoredPopup<HTMLSpanElement>('left')
  const title = t(helpKey(topic, 'title'))
  // Scrolling the page closes the panel. Scrolling a panel taller than the room beside its button doesn't.
  useEffect(() => {
    if (!open) return
    const close = (e: Event) => !(e.target instanceof Node && popup.current?.contains(e.target)) && setOpen(false)
    window.addEventListener('scroll', close, true)
    return () => window.removeEventListener('scroll', close, true)
  }, [open, setOpen, popup])
  return (
    <span className="help-tip" ref={ref}>
      <button ref={button} type="button" className={`help-tip-btn ${open ? 'on' : ''}`} aria-expanded={open} aria-label={t('tune.help.about', { topic: title })} title={t('tune.help.about', { topic: title })} onClick={() => setOpen((o) => !o)}>
        <CircleHelp size={15} />
      </button>
      {open && (
        <span ref={popup} popover="manual" role="dialog" aria-label={title} className="help-tip-pop anchored">
          <b>{title}</b>
          <span>{t(helpKey(topic, 'what'))}</span>
          <span className="help-tip-use">{t(helpKey(topic, 'use'))}</span>
        </span>
      )}
    </span>
  )
}
