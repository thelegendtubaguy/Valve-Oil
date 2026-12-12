// A build installed under an open tab gives its scripts new names, and the old ones are gone from the printer, so a
// screen this tab hasn't opened yet can't load. The tab reloads onto the new build once version.json names it.
// Otherwise the screen says it couldn't be shown, with a button to reload, where the whole page used to go blank.
import { Component, type ReactNode } from 'react'
import { t } from '../i18n'
import { check as reloadIfUpdated } from './update-check'

/** Vite reports a script or stylesheet that wouldn't load for a screen opened later. */
export function startLoadRecovery() {
  window.addEventListener('vite:preloadError', () => void reloadIfUpdated())
}

type Props = {
  children: ReactNode
  /** Shows nothing when it fails, for something that isn't a screen of its own. */
  quiet?: boolean
}

/** Holds a screen that failed to load or draw, so the rest of the page stays. */
export class LoadBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch() {
    void reloadIfUpdated()
  }

  render() {
    if (!this.state.failed) return this.props.children
    if (this.props.quiet) return null
    return (
      <div role="alert" className="mx-auto mt-[8vh] grid w-full max-w-[560px] justify-items-center gap-3 p-6 text-center">
        <div className="text-[20px] font-bold">{t('app.load_failed.title')}</div>
        <div className="text-ink-2">{t('app.load_failed.detail')}</div>
        <button className="btn btn-primary mt-2" onClick={() => location.reload()}>
          {t('app.load_failed.reload')}
        </button>
      </div>
    )
  }
}
