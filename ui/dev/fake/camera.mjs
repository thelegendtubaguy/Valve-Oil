// The camera's service (vo-services camera) at /vo-camera/api, as Settings → Camera and timelapse → Picture uses it: GET
// state, and POST control, reset, stream, and zoom, each with `X-Valve-Oil: camera`. /webcam/ shows the zoom, brightness,
// contrast, and saturation. A new resolution takes 4 seconds, and 1280x960 fails and goes back.
//
// Pick its state with `--camera <state>`, or switch at runtime with `VO_CAMERA NAME=<state>`:
// - `max4` (the default): the Max 4's camera
// - `smart5`: the Smart 5's, with two sizes and only automatic exposure
// - `timelapse`: as while a print with a timelapse runs, which keeps the zoom
// - `none`: no camera connected
// - `absent`: 502, as while the service isn't running

const range = (id, min, max, value) => ({ id, kind: 'range', min, max, step: 1, value })
const CONTROLS = [
  range('brightness', -128, 127, 4),
  range('contrast', 0, 63, 28),
  range('saturation', 0, 128, 38),
  range('sharpness', 0, 31, 7),
  range('hue', -180, 180, 0),
  { id: 'white_balance_auto', kind: 'switch', value: true },
  range('white_balance', 2800, 6500, 5600),
  { id: 'exposure_auto', kind: 'switch', value: true },
  range('exposure', 1, 5000, 313),
  range('gain', 1, 8, 1),
  range('gamma', 1, 500, 100),
  range('backlight', 0, 1, 0),
  { id: 'power_line', kind: 'choice', choices: [0, 1, 2], value: 1 },
]
const SIZES = ['1920x1080', '1280x960', '1280x720', '640x480'].map((size) => ({ size, fps: size === '1920x1080' ? 25 : 30 }))
const WHOLE = { factor: 1, x: 0.5, y: 0.5 }

export function install(fake) {
  const { json: send, printing: busy, sleep: wait } = fake
  let name, controls, changed, zoom, camera

  function apply(next) {
    name = next
    controls = structuredClone(CONTROLS).filter((c) => name !== 'smart5' || !c.id.startsWith('exposure'))
    changed = false
    zoom = { ...WHOLE }
    camera = name === 'none' ? null : { size: name === 'smart5' ? '1280x720' : '1920x1080', fps: 15, sizes: name === 'smart5' ? SIZES.slice(2) : SIZES, rates: [5, 10, 15, 20, 30] }
    return `Camera: ${name}`
  }
  const state = () => (camera ? { camera, controls, changed, zoom, busy: busy(), zoom_locked: name === 'timelapse' } : { camera: null })
  const refuse = (res, status, code) => send(res, status, { error: code, code })

  fake.cameraView = () => {
    const of = (id) => controls.find((c) => c.id === id).value - CONTROLS.find((c) => c.id === id).value
    const [width, height] = [1280 / zoom.factor, 720 / zoom.factor]
    return {
      box: `${1280 * zoom.x - width / 2} ${720 * zoom.y - height / 2} ${width} ${height}`,
      filter: `brightness(${1 + of('brightness') / 128}) contrast(${1 + of('contrast') / 40}) saturate(${1 + of('saturation') / 40})`,
    }
  }

  fake.http(async (req, res, path) => {
    if (!path.startsWith('/vo-camera/api/')) return false
    if (name === 'absent') return send(res, 502, { error: 'Bad Gateway' })
    const route = path.slice('/vo-camera/api/'.length)
    if (req.method === 'GET') return route === 'state' ? send(res, 200, state()) : send(res, 404, { error: 'Not found.' })
    if (req.headers['x-valve-oil'] !== 'camera') return send(res, 403, { error: 'Missing X-Valve-Oil header.' })
    let raw = ''
    for await (const chunk of req) raw += chunk
    const body = JSON.parse(raw || '{}')
    if (!camera) return refuse(res, 404, 'camera')
    if (route === 'control') {
      const control = controls.find((c) => c.id === body.id)
      if (!control) return refuse(res, 400, 'value')
      await wait(60)
      control.value = body.value
      changed = true
    } else if (route === 'reset') {
      controls = structuredClone(CONTROLS).filter((c) => controls.some((had) => had.id === c.id))
      changed = false
    } else if (route === 'zoom') {
      if (name === 'timelapse') return refuse(res, 409, 'timelapse')
      zoom = { factor: body.factor, x: body.x, y: body.y }
    } else if (route === 'stream') {
      if (busy()) return refuse(res, 409, 'busy')
      await wait(4000)
      if (body.size === '1280x960') return refuse(res, 503, 'restart')
      Object.assign(camera, { size: body.size, fps: body.fps })
    } else return send(res, 404, { error: 'Not found.' })
    return send(res, 200, state())
  })

  apply((fake.args.camera ?? 'max4').toLowerCase())
  fake.scenarioCommand('VO_CAMERA', 'Fake: switch the camera to a scenario (NAME=max4|smart5|timelapse|none|absent)', 'max4', apply)
}
