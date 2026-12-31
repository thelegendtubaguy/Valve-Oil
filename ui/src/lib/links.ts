/**
 * Fluidd is served under /fluidd/ on the same web server; Valve Oil UI is at its root and under /valve-oil/. `origin` is
 * the printer's own address (usePrinterOrigin), as Fluidd doesn't open through a paired printer.
 */
export function fluiddUrl(origin: string): string {
  return `${origin}/fluidd/`
}

/** The web server's root page, where uninstalling Valve Oil puts QIDI's Fluidd back. */
export function rootUrl(origin: string): string {
  return `${origin}/`
}

/** The value when it's an http: or https: address, else null, so a link from the printer can't run script or open data. */
export function webAddress(value: unknown): string | null {
  if (typeof value !== 'string' || value === '') return null
  try {
    const protocol = new URL(value).protocol
    return protocol === 'https:' || protocol === 'http:' ? value : null
  } catch {
    return null
  }
}
