// Asks what to do with the rest of a Box slot that ran out, still in the toolhead once its print has ended
// (vo_box_motion's run_out). Klipper keeps the answer, so it closes here, in other browsers, and on the VO screen.
import { useState } from 'react'
import { Dialog, Spinner } from '../ui'
import { boxCommands, sendBox } from '../../state/box'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { send } from '../control/common'
import { t } from '../../i18n'

export function RunOutDialog({ slot }: { slot: number }) {
  const [running, setRunning] = useState(false)
  const leave = async () => {
    setRunning(true)
    await send(boxCommands.leaveRest())
    setRunning(false)
  }
  return (
    <Dialog
      open
      onClose={leave}
      title={t('box.run_out.title', { slot: qidiBoxSlotLabel(slot) })}
      footer={
        <>
          <button className="btn" disabled={running} onClick={leave}>
            {running && <Spinner size={14} />}
            {t('box.run_out.leave')}
          </button>
          <button className="btn btn-primary" disabled={running} onClick={() => sendBox({ action: 'purge', slot }, () => send(boxCommands.purgeRest()))}>
            {t('box.run_out.purge')}
          </button>
        </>
      }
    >
      <div className="text-ink-2">{t('box.run_out.text')}</div>
    </Dialog>
  )
}
