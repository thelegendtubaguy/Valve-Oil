// A request to one of Valve Oil's services on the printer (status, add-ons, filaments), which answer in JSON.
import { isRecord } from './json'

export type ServiceRequestOptions = {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  signal?: AbortSignal
  /** The JSON body of a request that changes something, such as {"enabled": true}. */
  body?: Record<string, unknown>
}

/** Each service's own errors: the printer not reached, an error status with the JSON object it answered, and an answer that isn't JSON. */
export type ServiceErrors = {
  unreachable: (message: string) => Error
  refused: (response: Response, body: Record<string, unknown> | null) => Error
  invalid: (response: Response) => Error
}

/** The status line, for an error the service didn't explain: "503 Service Unavailable". */
export const statusLine = (response: Response) => `${response.status} ${response.statusText}`.trim()

/**
 * Calls a service and returns its JSON body, throwing the service's errors otherwise. An aborted request throws the
 * abort as it is. All but GETs carry `X-Valve-Oil: <service>` and a JSON body, as the services require of them.
 */
export async function serviceRequest(base: string, path: string, service: string, errors: ServiceErrors, options: ServiceRequestOptions = {}): Promise<unknown> {
  const method = options.method ?? 'GET'
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'GET') {
    headers['X-Valve-Oil'] = service
    headers['Content-Type'] = 'application/json'
  }
  let response: Response
  try {
    response = await fetch(`${base}${path}`, {
      method,
      headers,
      body: method !== 'GET' ? JSON.stringify(options.body ?? {}) : undefined,
      cache: 'no-store',
      credentials: 'same-origin',
      signal: options.signal,
    })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw errors.unreachable(e instanceof Error ? e.message : String(e))
  }
  // Done, with nothing to say.
  if (response.status === 204) return null
  let body: unknown = null
  try {
    body = await response.json()
  } catch {
    body = null
  }
  if (!response.ok) throw errors.refused(response, isRecord(body) ? body : null)
  if (body === null) throw errors.invalid(response)
  return body
}
