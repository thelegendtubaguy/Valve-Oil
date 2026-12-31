/** A service's WebSocket address on the printer's web server at `base`, with the one-shot token when Moonraker gives one. */
export function socketUrl(path: string, base: string, token: string) {
  const url = new URL(`${base}${path}`)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  if (token) url.search = `?token=${encodeURIComponent(token)}`
  return url.toString()
}
