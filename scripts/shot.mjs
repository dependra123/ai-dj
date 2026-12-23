// Screenshot a running app and read its GPU status.
// Start it with `npm run dev:mock -- --remote-debugging-port=9333`, then:
//   node scripts/shot.mjs --port 9333 --out out/shots --at 1,3,22 [--size 1100x700] [--eval "js"]
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { parseArgs } from 'node:util'

const { values: args } = parseArgs({
  options: {
    port: { type: 'string', default: '9333' },
    out: { type: 'string', default: 'out/shots' },
    at: { type: 'string', default: '1' },
    size: { type: 'string' },
    eval: { type: 'string' }
  }
})
const sleep = (ms) => new Promise((done) => setTimeout(done, ms))

let page
for (let tries = 0; !page && tries < 60; tries++) {
  try {
    const targets = await (await fetch(`http://127.0.0.1:${args.port}/json`)).json()
    page = targets.find((t) => t.type === 'page' && !t.url.startsWith('devtools'))
  } catch {
    // The app is still starting.
  }
  if (!page) await sleep(500)
}
if (!page) throw new Error(`No app window on port ${args.port}`)

const socket = new WebSocket(page.webSocketDebuggerUrl)
await new Promise((done, fail) => ((socket.onopen = done), (socket.onerror = fail)))
let id = 0
const waiting = new Map()
socket.onmessage = ({ data }) => {
  const message = JSON.parse(data)
  waiting.get(message.id)?.(message)
  waiting.delete(message.id)
}
const send = (method, params = {}) =>
  new Promise((done, fail) => {
    waiting.set(++id, (m) => (m.error ? fail(new Error(m.error.message)) : done(m.result)))
    socket.send(JSON.stringify({ id, method, params }))
  })
const evaluate = async (expression) => {
  const { result, exceptionDetails } = await send('Runtime.evaluate', {
    expression,
    awaitPromise: true,
    returnByValue: true
  })
  if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? exceptionDetails.text)
  return result.value
}

if (args.size) {
  const [width, height] = args.size.split('x').map(Number)
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })
}
mkdirSync(args.out, { recursive: true })
console.log('gpu', JSON.stringify(await evaluate('window.dj.getGpuStatus()')))
const start = performance.now()
for (const at of args.at.split(',').map(Number)) {
  await sleep(Math.max(0, at * 1000 - (performance.now() - start)))
  const { data } = await send('Page.captureScreenshot', { format: 'png' })
  const file = join(args.out, `shot-${at}s.png`)
  writeFileSync(file, Buffer.from(data, 'base64'))
  console.log(file)
}
if (args.eval) console.log(JSON.stringify(await evaluate(args.eval)))
socket.close()
