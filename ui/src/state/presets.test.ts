import { beforeEach, expect, it, vi } from 'vitest'
import { RpcError } from '../moonraker/client'
import { fake, resetFake, sent } from './test-moonraker'
import { changePresets } from './presets'
import type { TemperaturePreset } from './preset-gcode'

vi.mock('./printer', async () => ({ ...(await import('./test-moonraker')).printerMock, runGcode: () => {} }))

const preset = (id: string): TemperaturePreset => ({ id, name: id, values: {} })
const saved = () => sent('server.database.post_item').map((c) => (c.params.value as TemperaturePreset[]).map((p) => p.id))
beforeEach(resetFake)

it("changes the list as it is now, so a paired printer's change that arrived meanwhile stays", async () => {
  fake.answer = (method) => (method === 'server.database.get_item' ? { value: [preset('pla'), preset('arrived')] } : {})
  await changePresets((held) => held.filter((p) => p.id !== 'pla'))
  expect(saved()).toEqual([['arrived']])
})

it('starts a list where there is none, and saves nothing when the list cannot be read', async () => {
  fake.answer = (method) => {
    if (method === 'server.database.get_item') throw new RpcError(-32601, 'Key not found')
    return {}
  }
  await changePresets((held) => [...held, preset('pla')])
  expect(saved()).toEqual([['pla']])
  fake.answer = () => {
    throw new RpcError(500, 'Timed out')
  }
  await expect(changePresets(() => [])).rejects.toThrow('Timed out')
  expect(saved()).toHaveLength(1)
})
