// Windows sensor node. Keep the Quick Tunnel token out of Vite and browser requests.
import { existsSync, readFileSync } from 'node:fs'
import { privateDecrypt } from 'node:crypto'
import http from 'node:http'
import https from 'node:https'
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

process.chdir(fileURLToPath(new URL('.', import.meta.url)))
const folder = process.env.FISHUT_CONFIG || 'data/camera_check'
const { host, sealed } = JSON.parse(readFileSync(folder + '/relay.json', 'utf8'))
if (!/^[a-z0-9-]+\.trycloudflare\.com$/.test(host)) throw Error('Invalid Quick Tunnel host')
const { token, device } = JSON.parse(privateDecrypt({
  key: readFileSync(folder + '/relay.pem'), oaepHash: 'sha256'
}, Buffer.from(sealed, 'base64')).toString())
if (!token || !device) throw Error('Missing server credentials')

const headers = { 'x-fishut-tunnel': token }
let connected = false
async function checkHealth() {
  try {
    const health = await fetch('https://' + host + '/health', {
      headers, redirect: 'error', signal: AbortSignal.timeout(10000)
    })
    if (!health.ok || (await health.json()).app !== 'FISHUT') throw Error('HTTP ' + health.status)
    if (!connected) console.log('Fedora connected', new Date().toISOString())
    connected = true
  } catch (e) {
    if (connected || !checkHealth.warned) console.error('Fedora unavailable, retrying', e.cause?.code || e.message)
    checkHealth.warned = true
    connected = false
  }
  setTimeout(checkHealth, connected ? 60000 : 10000)
}

const server = http.createServer((req, res) => {
  const origin = req.headers.origin
  if (!['127.0.0.1:8000', 'localhost:8000'].includes(req.headers.host) ||
      (origin && !['http://127.0.0.1:5173', 'http://localhost:5173'].includes(origin)) ||
      !req.url.startsWith('/') || req.url.startsWith('//')) {
    res.writeHead(403).end()
    return
  }
  const outgoing = { ...headers }
  if (!connected) {
    res.writeHead(503, { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': origin || '',
      'Access-Control-Allow-Credentials': 'true' })
    res.end(JSON.stringify({ detail: 'Fedora tunnel offline. Reconnecting.' }))
    return
  }
  for (const key of ['accept', 'content-type', 'content-length', 'cookie', 'origin',
    'access-control-request-method', 'access-control-request-headers', 'x-device-key']) {
    if (req.headers[key]) outgoing[key] = req.headers[key]
  }
  const upstream = https.request({ hostname: host, method: req.method, path: req.url,
    headers: outgoing, timeout: 30000 }, response => {
    res.writeHead(response.statusCode, response.headers)
    response.pipe(res)
  })
  upstream.on('timeout', () => upstream.destroy())
  upstream.on('error', () => {
    if (!res.headersSent) res.writeHead(502)
    res.end()
  })
  req.on('aborted', () => upstream.destroy())
  req.pipe(upstream)
})

const children = []
let stopping = false
function start(command, args, cwd = '.', env = {}, restart = false) {
  const child = spawn(command, args, {
    cwd, stdio: 'inherit', windowsHide: true, env: { ...process.env, ...env }
  })
  children.push(child)
  console.log(args[0], child.pid)
  child.on('error', error => console.error(args[0], error.message))
  child.on('close', code => {
    const index = children.indexOf(child)
    if (index >= 0) children.splice(index, 1)
    console.log(args[0], 'stopped', code)
    if (restart && !stopping) setTimeout(() => {
      if (!stopping) start(command, args, cwd, env, restart)
    }, 5000)
  })
}
process.on('exit', () => { stopping = true; children.forEach(child => child.kill()) })
process.on('SIGINT', () => process.exit())
process.on('SIGTERM', () => process.exit())
function startTracker() {
  const calibrated = existsSync('ml/models/top_background.npz')
  if (!calibrated) console.warn('Overhead calibration missing. Starting preview without position uploads.')
  start('python', ['ml/track_fish.py', '--source', 'http://127.0.0.1:8081/tank-1.mjpg',
    '--tank', 'tank-1', ...(calibrated ? ['--api', 'http://127.0.0.1:8000'] : []),
    '--overhead', '--max-fish', '4',
    '--preview-port', '8082'], '.', { DEVICE_API_KEY: device, PYTHONUNBUFFERED: '1' }, true)
}
function startSensors() {
  const port = process.env.FISHUT_PORT
  if (!/^COM\d+$/i.test(port || '')) throw Error('Set FISHUT_PORT to the ESP32 serial port')
  start('python', ['scripts/serial_bridge.py', '--port', port, '--tank', 'tank-1'],
    'backend', { DEVICE_API_KEY: device, API_URL: 'http://127.0.0.1:8000', PYTHONUNBUFFERED: '1' }, true)
}
if (process.argv.includes('--sensors-only')) {
  startSensors()
} else if (process.argv.includes('--tracker-only')) {
  startTracker()
} else server.listen(8000, '127.0.0.1', () => {
  checkHealth()
  const api = 'http://127.0.0.1:8000'
  start(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--strictPort'],
    'frontend', { VITE_API_BASE: api, VITE_CAMERA_URL: 'http://127.0.0.1:8082' })
  if (!process.argv.includes('--dashboard-only')) {
    start('python', ['ml/camera_stream.py', '--source', process.env.FISHUT_CAMERA || '1', '--tank', 'tank-1'], '.', {}, true)
    startTracker()
  }
  if (!process.argv.includes('--dashboard-only') && /^COM\d+$/i.test(process.env.FISHUT_PORT || '')) {
    startSensors()
  }
})
