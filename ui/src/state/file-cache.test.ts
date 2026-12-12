import { describe, expect, it, vi } from 'vitest'

vi.mock('./printer', async () => (await import('./test-moonraker')).printerMock)
import { applyToRootList, changedGcodes, changesFolder, type FileChange } from './file-cache'

const f = (path: string, modified = 1) => ({ path, modified, size: 1, permissions: 'rw' })
const list = [f('a.gcode'), f('sub/b.gcode'), f('sub/deep/c.gcode'), f('other/d.gcode')]
const paths = (l: ReturnType<typeof applyToRootList>) => (l === 'reload' ? l : l.map((x) => x.path))

describe("applyToRootList: Moonraker's changes applied to a kept whole-root list", () => {
  it('adds, replaces, and deletes files, leaving other roots and files the gcodes list never has', () => {
    expect(paths(applyToRootList(list, 'gcodes', { action: 'create_file', item: { root: 'gcodes', path: 'new.gcode.3mf', modified: 5 } }))).toContain('new.gcode.3mf')
    const modified = applyToRootList(list, 'gcodes', { action: 'modify_file', item: { root: 'gcodes', path: 'a.gcode', modified: 9, size: 3 } })
    expect(modified !== 'reload' && modified.find((x) => x.path === 'a.gcode')).toMatchObject({ modified: 9, size: 3 })
    expect(paths(applyToRootList(list, 'gcodes', { action: 'delete_file', item: { root: 'gcodes', path: 'a.gcode' } }))).not.toContain('a.gcode')
    expect(applyToRootList(list, 'gcodes', { action: 'create_file', item: { root: 'config', path: 'x.cfg' } })).toBe(list)
    expect(paths(applyToRootList(list, 'gcodes', { action: 'create_file', item: { root: 'gcodes', path: '.thumbs/a-300x300.png' } }))).toEqual(paths(list))
    expect(paths(applyToRootList([], 'config', { action: 'create_file', item: { root: 'config', path: '.git/HEAD' } }))).toEqual([])
    expect(paths(applyToRootList([], 'config', { action: 'create_file', item: { root: 'config', path: 'printer.cfg' } }))).toEqual(['printer.cfg'])
  })

  it('moves files and folders, and drops a deleted folder with everything in it', () => {
    expect(paths(applyToRootList(list, 'gcodes', { action: 'move_file', item: { root: 'gcodes', path: 'other/a.gcode' }, source_item: { root: 'gcodes', path: 'a.gcode' } }))).toEqual(['sub/b.gcode', 'sub/deep/c.gcode', 'other/d.gcode', 'other/a.gcode'])
    expect(paths(applyToRootList(list, 'gcodes', { action: 'move_dir', item: { root: 'gcodes', path: 'moved' }, source_item: { root: 'gcodes', path: 'sub' } }))).toEqual(['a.gcode', 'other/d.gcode', 'moved/b.gcode', 'moved/deep/c.gcode'])
    expect(paths(applyToRootList(list, 'gcodes', { action: 'delete_dir', item: { root: 'gcodes', path: 'sub' } }))).toEqual(['a.gcode', 'other/d.gcode'])
    // A folder named like the start of another isn't inside it.
    expect(paths(applyToRootList([f('sub2/x.gcode')], 'gcodes', { action: 'delete_dir', item: { root: 'gcodes', path: 'sub' } }))).toEqual(['sub2/x.gcode'])
  })

  it('reads again what it cannot apply: a new folder (moved in, or a USB drive), a folder moved in from another root, a whole-root update', () => {
    expect(applyToRootList(list, 'gcodes', { action: 'create_dir', item: { root: 'gcodes', path: 'USB' } })).toBe('reload')
    expect(applyToRootList(list, 'gcodes', { action: 'move_dir', item: { root: 'gcodes', path: 'in' }, source_item: { root: 'config', path: 'x' } })).toBe('reload')
    expect(applyToRootList(list, 'gcodes', { action: 'root_update', item: { root: 'gcodes', path: '' } })).toBe('reload')
  })
})

describe('changesFolder and changedGcodes', () => {
  const c = (action: string, path: string, source?: string): FileChange => ({ action, item: { root: 'gcodes', path }, ...(source != null ? { source_item: { root: 'gcodes', path: source } } : {}) })

  it("re-reads a folder for its own entries and its sub-folders' entries, not for deeper or other folders", () => {
    expect(changesFolder('gcodes', 'sub', c('create_file', 'sub/x.gcode'))).toBe(true)
    expect(changesFolder('gcodes', 'sub', c('create_file', 'sub/deep/x.gcode'))).toBe(true)
    expect(changesFolder('gcodes', 'sub', c('create_file', 'sub/deep/deeper/x.gcode'))).toBe(false)
    expect(changesFolder('gcodes', 'sub', c('create_file', 'other/x.gcode'))).toBe(false)
    expect(changesFolder('gcodes', '', c('create_file', 'x.gcode'))).toBe(true)
    expect(changesFolder('gcodes', '', c('create_file', 'sub/x.gcode'))).toBe(true)
    expect(changesFolder('gcodes', '', c('create_file', 'sub/deep/x.gcode'))).toBe(false)
    expect(changesFolder('config', '', c('create_file', 'x.gcode'))).toBe(false)
    expect(changesFolder('gcodes', 'sub', c('move_file', 'other/x.gcode', 'sub/x.gcode'))).toBe(true)
  })

  it('re-reads a folder that was deleted or moved, or is inside one that was', () => {
    expect(changesFolder('gcodes', 'sub/deep', c('delete_dir', 'sub'))).toBe(true)
    expect(changesFolder('gcodes', 'sub/deep', c('move_dir', 'x', 'sub'))).toBe(true)
    expect(changesFolder('gcodes', 'sub/deep', c('root_update', ''))).toBe(true)
  })

  it('names the files whose metadata is stale, and the folders everything under is stale for', () => {
    expect(changedGcodes(c('modify_file', 'a.gcode'))).toEqual({ exact: ['a.gcode'], under: [] })
    expect(changedGcodes(c('move_file', 'b.gcode', 'a.gcode'))).toEqual({ exact: ['b.gcode', 'a.gcode'], under: [] })
    expect(changedGcodes(c('move_dir', 'new', 'old'))).toEqual({ exact: [], under: ['new', 'old'] })
    expect(changedGcodes({ action: 'create_file', item: { root: 'config', path: 'x' } })).toEqual({ exact: [], under: [] })
  })
})
