import { useEffect, useRef, useState } from 'react'
import { t } from '../../i18n'
import { errorText } from '../../lib/browser'
import { isRecord } from '../../lib/json'
import { VoAddonsRequestError } from '../../qidi/vo-addons'
import { addonsRequest } from '../../state/addons'
import { client, printer } from '../../state/printer'
import { Choices, Notice } from '../ui'
import { onPageShown } from '../visibility'

const PATH = '/addons/spoolman'
// The service answers a save within about a minute, refusing it or with Moonraker restarted. Waiting longer means the
// page never reports a failure for a save that then goes through.
const SAVE_TIMEOUT_MS = 90_000
// Each read makes the printer read Moonraker's whole configuration, so the card reads once when it opens, and again
// when Moonraker says its Spoolman connection changed, when Moonraker reconnects, when a print starts or ends, and when
// the tab is shown again. Only for a minute after a save, while Moonraker connects to the new address, it asks often.
const FAST_POLL_MS = 3000
const FAST_POLL_FOR_MS = 60_000
const EXAMPLE_ADDRESS = 'http://spoolman.local:7912'
// Where spools are kept: in the printer's library, on a Spoolman server, or nowhere.
type Keeps = 'printer' | 'spoolman' | 'off'
type SpoolmanStatus = { keeps: Keeps; server: string | null; connected: boolean; printer_busy: boolean }

/** The choice as the service takes it: the server's address, `printer`, or null for Off. */
const choice = (keeps: Keeps, server: string | null) => (keeps === 'spoolman' ? server : keeps === 'printer' ? 'printer' : null)

function isStatus(value: unknown): value is SpoolmanStatus {
  return isRecord(value) && ['printer', 'spoolman', 'off'].includes(String(value.keeps)) && (value.server === null || typeof value.server === 'string') &&
    typeof value.connected === 'boolean' && typeof value.printer_busy === 'boolean'
}

export function SpoolmanSettings({ addonBusy }: { addonBusy: boolean }) {
  const [status, setStatus] = useState<SpoolmanStatus>()
  // What's chosen and typed but not saved, and the choice it would replace.
  const [draft, setDraft] = useState<{ keeps: Keeps; address: string; previous: string | null }>()
  const [saving, setSaving] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const [error, setError] = useState('')
  // Until when reads repeat, after a save, while the saved address isn't connected yet.
  const fastUntil = useRef(0)

  useEffect(() => {
    if (saving) return
    const controller = new AbortController()
    let next: ReturnType<typeof setTimeout> | undefined
    let running = false
    let again = false
    const read = async () => {
      clearTimeout(next)
      if (document.hidden || controller.signal.aborted) return
      if (running) return void (again = true)
      running = true
      let answer: SpoolmanStatus | undefined
      try {
        const value = await addonsRequest(PATH, 'GET', controller.signal)
        if (!isStatus(value)) throw new Error(t('spoolman.setup.unavailable'))
        answer = value
        if (!controller.signal.aborted) {
          setStatus(value)
          setUnavailable(false)
        }
      } catch {
        if (!controller.signal.aborted) setUnavailable(true)
      } finally {
        running = false
        if (!controller.signal.aborted && !document.hidden) {
          if (again) (again = false), void read()
          // Connected, or no server chosen: nothing left to wait for.
          else if (Date.now() < fastUntil.current && !(answer && (answer.keeps !== 'spoolman' || answer.connected))) next = setTimeout(read, FAST_POLL_MS)
        }
      }
    }
    const offShown = onPageShown(() => void read())
    const offSpoolman = client.on('notify_spoolman_status_changed', () => void read())
    const offState = client.onState((st) => { if (st === 'open') void read() })
    let printState = printer.get().status.print_stats?.state
    const offPrinter = printer.subscribe(() => {
      const state = printer.get().status.print_stats?.state
      if (state === printState) return
      printState = state
      void read()
    })
    void read()
    return () => {
      controller.abort()
      clearTimeout(next)
      offShown()
      offSpoolman()
      offState()
      offPrinter()
    }
  }, [saving])

  const saved = status && choice(status.keeps, status.server)
  const wanted = draft && choice(draft.keeps, draft.address.trim())

  // A save the page stopped waiting for, or that Moonraker applied late, can still go through. Once the saved
  // choice is the one made, there is nothing left to save or report.
  if (draft && status && wanted === saved) {
    setDraft(undefined)
    setError('')
  }

  const keeps = draft?.keeps ?? status?.keeps ?? null
  const address = draft?.address ?? status?.server ?? ''
  const stale = draft !== undefined && draft.previous !== saved
  const disabled = !status || unavailable || saving || addonBusy || status.printer_busy

  const change = (part: { keeps?: Keeps; address?: string }) => {
    if (!status) return
    setDraft({ keeps: keeps ?? status.keeps, address, previous: draft ? draft.previous : choice(status.keeps, status.server), ...part })
    setError('')
  }

  const save = async () => {
    if (disabled || stale || wanted === undefined || wanted === '') return
    setSaving(true)
    setError('')
    try {
      const value = await addonsRequest(`${PATH}/configure`, 'POST', AbortSignal.timeout(SAVE_TIMEOUT_MS), { server: wanted, previous: saved })
      if (!isStatus(value)) throw new Error(t('spoolman.setup.unavailable'))
      setStatus(value)
      setDraft(undefined)
    } catch (e) {
      setError(e instanceof VoAddonsRequestError && e.status ? errorText(e) : t('spoolman.setup.unavailable'))
    } finally {
      fastUntil.current = Date.now() + FAST_POLL_FOR_MS
      setSaving(false)
    }
  }

  const state = saving ? t('spoolman.setup.connecting') : unavailable ? t('spoolman.setup.unavailable') : !status ? t('settings.addons.loading') :
    keeps !== 'spoolman' || status.keeps !== 'spoolman' ? null : status.connected ? t('common.connected') : t('spoolman.setup.disconnected')
  const server = keeps === 'spoolman'
  return (
    <section className="card space-y-3" aria-labelledby="spoolman-setup-title">
      <h3 id="spoolman-setup-title" className="text-[15px] font-bold">{t('spoolman.setup.title')}</h3>
      <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); void save() }}>
        <div role="group" aria-labelledby="spoolman-setup-title">
          <Choices<Keeps> value={keeps} disabled={!status || saving} onChange={(v) => change({ keeps: v })}
            options={[{ value: 'printer', label: t('spoolman.setup.printer') }, { value: 'spoolman', label: t('spoolman.setup.server') }, { value: 'off', label: t('common.off') }]} />
        </div>
        {state && <p className="text-[13px] text-ink-2" role="status">{state}</p>}
        {server && <label htmlFor="spoolman-address" className="block text-[13px] font-medium">{t('spoolman.setup.address')}</label>}
        {(server || draft) && (
          <div className="flex flex-wrap gap-2">
            {server && (
              <input id="spoolman-address" className="field min-w-[min(100%,16rem)] flex-1" type="url" maxLength={200} required
                autoComplete="off" spellCheck={false} placeholder={EXAMPLE_ADDRESS}
                value={address} disabled={!status || saving}
                onChange={(event) => change({ address: event.target.value })} />
            )}
            <button type="submit" className="btn btn-primary ml-auto" disabled={disabled || stale || !wanted && wanted !== null}>
              {server ? t('spoolman.setup.save') : t('common.save')}
            </button>
          </div>
        )}
      </form>
      {stale ? <Notice tone="warn">{t('spoolman.setup.stale')}</Notice> :
        error ? <div role="alert"><Notice tone="bad">{error}</Notice></div> :
        !saving && (addonBusy || status?.printer_busy) ? <Notice tone="info">{t('spoolman.setup.busy')}</Notice> :
        server && status?.server && draft && wanted !== status.server ? <Notice tone="info">{t('spoolman.setup.inventory')}</Notice> : null}
    </section>
  )
}
