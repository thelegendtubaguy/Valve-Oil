import { previewColor } from './light-effects'

type PreviewCell = { style: { background: string } }

export function drawLedPreview(
  cells: readonly PreviewCell[],
  shown: string[],
  visible: boolean,
  effect: string,
  time: number,
  rgb: readonly number[],
  brightness: number,
  period: number,
  direction: number,
  progress: number | null,
) {
  if (!visible) return
  for (let i = 0; i < cells.length; i++) {
    const c = previewColor(effect, i, cells.length, time, rgb, brightness, period, direction, progress)
    const css = c ? `rgb(${Math.round(Math.max(c[0], 18))} ${Math.round(Math.max(c[1], 18))} ${Math.round(Math.max(c[2], 18))})` : ''
    if (css !== shown[i]) cells[i].style.background = shown[i] = css
  }
}
