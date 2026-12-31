// The printer's camera service, vo-services camera at /vo-camera/api (camera-model.ts has its data). It is asked when
// the camera settings or a settings search open and when something changes, never on a timer.
import { useEffect } from 'react'
import { serviceRequest } from '../lib/service-request'
import { createStore, useStore } from '../lib/store'
import { cameraRefusal, noCameraService, type CameraState, type ControlId, type Zoom } from './camera-model'
import { serviceOrigin } from './printer'

/** Null until the service answered. */
export const cameraStore = createStore<CameraState | null>(null)

const request = (path: string, body?: Record<string, unknown>) =>
  serviceRequest(`${serviceOrigin()}/vo-camera/api`, path, 'camera', {
    unreachable: noCameraService,
    refused: (_response, answer) => cameraRefusal(answer),
    invalid: noCameraService,
  }, body ? { method: 'POST', body } : {}) as Promise<CameraState>

export const readCamera = () => request('/state').then((state) => void cameraStore.set(state))
export const postControl = (id: ControlId, value: number | boolean) => request('/control', { id, value })
export const postZoom = (zoom: Zoom) => request('/zoom', zoom)
/** Answers once the camera streams again. */
export const postStream = (size: string, fps: number) => request('/stream', { size, fps })
export const postReset = () => request('/reset', {})

/** The printer's camera, null while it isn't known or there is none. A printer without the service has none to set. */
export function useCamera(): (CameraState & { camera: NonNullable<CameraState['camera']> }) | null {
  useEffect(() => void readCamera().catch(() => {}), [])
  return useStore(cameraStore, (s) => (s?.camera ? (s as CameraState & { camera: NonNullable<CameraState['camera']> }) : null))
}
