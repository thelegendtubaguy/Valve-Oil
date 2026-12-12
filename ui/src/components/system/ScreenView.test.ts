// The remote screen's frames, as vo-remote-screen writes them (rust/vo-services/src/remote_screen/framebuffer.rs),
// read here so the two can't drift.
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../ui', () => ({ confirm: vi.fn() }))
vi.mock('../../state/printer', () => ({ client: { httpBase: 'http://printer', call: vi.fn() } }))

const { frameParts } = await import('./ScreenView')

type Fixture = { hex: string; parts: { x: number; y: number; length: number }[] }

const fixture: Fixture = JSON.parse(
  readFileSync(fileURLToPath(new URL('../../../../rust/vo-services/src/remote_screen/testdata/rects-frame.json', import.meta.url)), 'utf8'),
)

const buffer = (hex: string) => new Uint8Array(hex.match(/../g)!.map((b) => parseInt(b, 16))).buffer

describe('remote screen frames', () => {
  it("reads the service's changed parts with where each goes", () => {
    const frame = frameParts(buffer(fixture.hex))
    expect(frame?.whole).toBe(false)
    expect(frame?.parts.map((p) => ({ x: p.x, y: p.y, length: p.jpeg.length }))).toEqual(fixture.parts)
    for (const part of frame!.parts) expect(Array.from(part.jpeg.subarray(0, 2))).toEqual([0xff, 0xd8])
  })

  it('takes a JPEG as the whole screen', () => {
    const frame = frameParts(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]).buffer)
    expect(frame).toEqual({ whole: true, parts: [{ x: 0, y: 0, jpeg: new Uint8Array([0xff, 0xd8, 0xff, 0xd9]) }] })
  })

  it("drops a frame it can't read", () => {
    expect(frameParts(new Uint8Array([7, 1]).buffer)).toBeNull()
    const cut = buffer(fixture.hex).slice(0, 20)
    expect(frameParts(cut)).toBeNull()
  })
})
