import { readFileSync } from 'node:fs'
import { privateDecrypt } from 'node:crypto'
import { join } from 'node:path'

try {
  const folder = process.env.FISHUT_CONFIG || 'data/camera_check'
  const { host, sealed } = JSON.parse(readFileSync(join(folder, 'relay.json'), 'utf8'))
  if (!/^[a-z0-9-]+\.trycloudflare\.com$/.test(host)) throw new Error('Invalid relay hostname')
  const { token, device } = JSON.parse(privateDecrypt({
    key: readFileSync(join(folder, 'relay.pem')), oaepHash: 'sha256',
  }, Buffer.from(sealed, 'base64')).toString())
  if (!token || !device) throw new Error('Incomplete relay configuration')
  const health = await fetch(`https://${host}/health`, {
    headers: { 'x-fishut-tunnel': token }, redirect: 'error', signal: AbortSignal.timeout(15000),
  })
  if (!health.ok || (await health.json()).app !== 'FISHUT') throw new Error(`Fedora returned HTTP ${health.status}`)
  console.log('Fedora relay: connected')
  try {
    const live = await fetch('https://fishut-one.vercel.app/api/health', { signal: AbortSignal.timeout(12000) })
    if (!live.ok || (await live.json()).app !== 'FISHUT') throw new Error(`HTTP ${live.status}`)
    console.log('Vercel dashboard API: connected')
  } catch (error) {
    console.warn('Vercel dashboard API: unavailable. The sensor node can still upload to Fedora.')
  }
} catch (error) {
  console.error(`Connection check failed: ${error.cause?.code || error.message}`)
  process.exitCode = 1
}
