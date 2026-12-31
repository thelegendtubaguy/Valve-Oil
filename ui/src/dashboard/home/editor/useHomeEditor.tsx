import { useLayoutEffect, useState, useSyncExternalStore } from 'react'
import type { DashboardEditor } from '../../model'
import { askBeforeUnload } from '../../../lib/page'
import { HomeEditorController, type HomeEditorOptions } from './controller'
import { HomeGridGuides, HomeEditorControls, HomeLayoutMenu, HomePanelDecoration, HomeTabDetachTarget } from './components'
import './editor.css'

const inputTarget = (target: EventTarget | null) => target instanceof HTMLElement && !!target.closest('input, textarea, select, [contenteditable="true"]')

export function useHomeEditor(options: HomeEditorOptions) {
  const [controller] = useState(() => new HomeEditorController(options))
  useSyncExternalStore(controller.subscribe, controller.snapshot, controller.snapshot)
  useLayoutEffect(() => { controller.configure(options); controller.syncFrames() })
  useLayoutEffect(() => () => controller.dispose(), [controller])
  const editing = controller.editing
  useLayoutEffect(() => {
    if (!editing) return
    if (!document.querySelector('[role="dialog"]') && !document.querySelector('[data-home-editor-controls]')?.contains(document.activeElement)) {
      document.querySelector<HTMLElement>('[data-home-editor-controls] button')?.focus({ preventScroll: true })
    }
    const key = (event: KeyboardEvent) => {
      if (event.defaultPrevented || inputTarget(event.target) || (event.target instanceof Element && event.target.closest('[role="menu"]'))) return
      // The shared Dialog owns its innermost Escape/Tab handling, including portals outside the page.
      if (controller.surface) return
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); controller.escape(); return }
      const target = event.target instanceof HTMLElement ? event.target : null
      const owned = target?.closest('[data-home-editor-controls], .home-editor-grid, [data-home-editor-panel]')
      if (!owned || controller.preview) return
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') { event.preventDefault(); event.stopPropagation(); controller.selectAll(); return }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') { event.preventDefault(); event.stopPropagation(); event.shiftKey ? controller.redo() : controller.undo(); return }
      if (!target?.closest('[data-home-selector], [data-home-handle]') || event.altKey || event.ctrlKey || event.metaKey) return
      const directions: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }
      const delta = directions[event.key]
      if (!delta || (options.size === 'phone' && delta[0])) return
      event.preventDefault(); event.stopPropagation()
      const id = target.closest<HTMLElement>('[data-home-editor-panel]')?.dataset.homeEditorPanel
      if (id && !controller.selection.includes(id)) controller.select(id)
      event.shiftKey ? controller.resize(...delta) : controller.move(...delta)
    }
    const drop = (event: DragEvent) => {
      // Internal tab operations carry no Files. All external drops stay blocked even in Preview.
      if (!controller.tabDrag || event.dataTransfer?.types.includes('Files')) { event.preventDefault(); event.stopImmediatePropagation() }
      else if (event.target instanceof HTMLElement && event.target.closest('.home-editor-grid') && !event.target.closest('[data-dashboard-id]')) {
        event.preventDefault()
        if (event.type === 'drop') { event.stopPropagation(); controller.dropTabOutside() }
      }
    }
    const cancel = () => { controller.cancelTransient(); controller.notify() }
    window.addEventListener('keydown', key)
    window.addEventListener('drop', drop, true)
    window.addEventListener('dragover', drop, true)
    window.addEventListener('blur', cancel)
    window.addEventListener('orientationchange', cancel)
    return () => {
      window.removeEventListener('keydown', key)
      window.removeEventListener('drop', drop, true)
      window.removeEventListener('dragover', drop, true)
      window.removeEventListener('blur', cancel)
      window.removeEventListener('orientationchange', cancel)
    }
  }, [editing, controller, options.size])
  // Do not install on any other route. The route owner must call requestLeave before unmounting Home.
  useLayoutEffect(() => askBeforeUnload(() => controller.session.dirty), [controller])

  const controls = <><HomeEditorControls controller={controller} /><HomeTabDetachTarget controller={controller} /></>
  const editor: DashboardEditor | undefined = editing ? {
    toolbar: controls,
    guides: !controller.preview && <HomeGridGuides controller={controller} />,
    panelRef: controller.panelRef,
    panelStyle: controller.panelStyle,
    panelOrder: controller.gestureOrder,
    decoratePanel: controller.preview ? undefined : (block) => <HomePanelDecoration controller={controller} id={block.id} />,
  } : undefined
  return {
    controller, view: controller.view, resolved: controller.resolved,
    activeView: controller.session.active, editing,
    controls: editing || controller.inPage ? controls : null, menu: <HomeLayoutMenu controller={controller} />,
    editor, activeTabs: controller.activeTabs, requestLeave: controller.requestLeave,
  }
}
