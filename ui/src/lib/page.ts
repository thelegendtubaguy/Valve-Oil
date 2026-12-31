// Where this page is, and what this browser keeps for it. A printer's page is at its own address, or at
// /printer/<id>/valve-oil/ on a paired printer's address, which passes everything under /printer/<id>/ on to it. So
// nothing else reads the page's origin or the browser's storage (eslint.config.js refuses it): an address or a key made
// without this file would be the other printer's.

/** The ID of the printer shown when its page comes through a paired printer, or null at the printer's own address. */
export function throughId(): string | null {
  if (typeof location === 'undefined') return null
  return /^\/printer\/([^/]+)\//.exec(location.pathname ?? '')?.[1] ?? null
}

/** The address in the browser, which is the first printer's when another one is shown through it. */
export const pageOrigin = () => location.origin

/** The host in the browser's address, for a printer shown at its own. */
export const pageHostname = () => location.hostname

/** This page at another address of the same printer, once it has moved there. */
export const movedHref = (host: string) => `${location.protocol}//${host}${location.pathname}`

/** Where the shown printer's web server starts: the page's origin, or its folder on the printer in between. */
export function printerBase(): string {
  const id = throughId()
  return id ? `${pageOrigin()}/printer/${id}` : pageOrigin()
}

/** An address the printer gives, such as a camera's, as this page reaches it. One without a host is on the web server at `base`. */
export function resolveAddress(address: string, base: string): string {
  return /^\s*\/(?!\/)/.test(address) ? new URL(`${base}${address.trim()}`).toString() : new URL(address, `${base}/`).toString()
}

// ---- leaving the page ----

let leaving = false

/** Has the browser ask before the page goes away while something on it is `unsaved`. Returns how to stop that. */
export function askBeforeUnload(unsaved: () => boolean) {
  const ask = (e: BeforeUnloadEvent) => {
    if (!leaving && unsaved()) e.preventDefault()
  }
  window.addEventListener('beforeunload', ask)
  return () => window.removeEventListener('beforeunload', ask)
}

/** Goes to `address` in this page's place, whatever is unsaved on it. */
export function leaveFor(address: string) {
  leaving = true
  location.replace(address)
}

// ---- browser storage ----

// What belongs to the browser and is the same for every printer shown in it. Everything else is a printer's own: under
// its key at the printer's own address, and with the printer's ID in front through another one.
const BROWSERS_OWN = new Set([
  'vo-language',
  'vo-theme',
  // An earlier build's clock, only ever removed.
  'vo-clock',
  'vo-ssh-console-font',
  // Where the windows sit, which depends on the browser's own size.
  'vo-ssh-console-window',
  'vo-remote-screen-window',
  // The dev server's Moonraker address.
  'vo-moonraker',
  // The first printer's paired printers, as the menu last showed them, and the alerts closed in this tab.
  'vo-printers',
  'vo-alerts-closed',
  'vo-alerts-seen',
])

const stored = (key: string) => {
  const id = throughId()
  return id && !BROWSERS_OWN.has(key) ? `${id}:${key}` : key
}

/** One of the browser's storages with each printer's keys apart. Its calls throw when the browser refuses, as the browser's do. */
const kept = (storage: () => Storage) => ({
  getItem: (key: string) => storage().getItem(stored(key)),
  setItem: (key: string, value: string) => storage().setItem(stored(key), value),
  removeItem: (key: string) => storage().removeItem(stored(key)),
  /** The keys of the printer shown and the browser's own. */
  keys(): string[] {
    const id = throughId()
    const all = Object.keys(storage())
    return id ? all.flatMap((key) => (key.startsWith(`${id}:`) ? [key.slice(id.length + 1)] : BROWSERS_OWN.has(key) ? [key] : [])) : all
  },
})
export type KeptStorage = ReturnType<typeof kept>

/** Kept in this browser. */
export const local = kept(() => localStorage)
/** Kept in this tab. */
export const session = kept(() => sessionStorage)

/** A value kept in this browser, or null when there's none or the browser refuses storage. */
export function readLocal(key: string): string | null {
  try {
    return local.getItem(key)
  } catch {
    return null
  }
}

/** Keeps a value in this browser; callers that need durable saves can check the result. */
export function saveLocal(key: string, value: string): boolean {
  try {
    local.setItem(key, value)
    return true
  } catch {
    return false
  }
}
