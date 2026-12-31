// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { button, click, render } from '../../test/dom'
import { printer } from '../../state/printer'
import { FeedStoppedNotice } from './FeedStoppedNotice'

const sent = vi.hoisted(() => [] as string[])
vi.mock('../control/common', () => ({ send: (gcode: string) => sent.push(gcode) }))

const show = (feedStopped: number | null, klippy: 'ready' | 'shutdown' = 'ready') => {
  printer.set({ ...printer.get(), conn: 'open', klippy, status: { vo_box_motion: { feed_stopped: feedStopped } } })
  return render(createElement(FeedStoppedNotice)).container
}

describe('FeedStoppedNotice', () => {
  beforeEach(() => void sent.splice(0))

  it('names the slot the Box stopped feeding and has it try again', async () => {
    const el = show(2)
    expect(el.textContent).toContain('The Box stopped feeding 1C')
    await click(button(el, 'Try again')!)
    expect(sent).toEqual(['VO_BOX_FEED_RETRY'])
  })

  it('shows nothing while the Box feeds', () => {
    expect(show(null).textContent).toBe('')
  })

  it('waits for Klipper', () => {
    expect(button(show(2, 'shutdown'), 'Try again')!.disabled).toBe(true)
  })
})
