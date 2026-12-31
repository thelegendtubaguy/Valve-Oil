import { client } from '../../state/printer'
import { t } from '../../i18n'
import { record } from '../../lib/json'
import { unwrapProxy } from './spoolman'

type Method = 'GET' | 'PATCH' | 'DELETE'
type More = { query?: string; body?: Record<string, unknown> }

const ask = (method: Method, path: string, more: More) => client.call('server.spoolman.proxy', { request_method: method, path, ...more, use_v2_response: true })

/** Asks a Spoolman server through Moonraker. Null when it has no such spool, and its message is thrown when it refuses or can't answer. */
export async function spoolsProxy(method: Method, path: string, more: More = {}) {
  return unwrapProxy(await ask(method, path, more))
}

/** The same for the printer's library. Moonraker words a library that isn't running as a Spoolman server. */
export async function libraryProxy(method: Method, path: string, more: More = {}) {
  const answer = await ask(method, path, more)
  if (record(record(answer).error).status_code === 503) throw new Error(t('spoolman.library.unavailable'))
  return unwrapProxy(answer)
}
