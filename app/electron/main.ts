import { spawn, type ChildProcess } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { app, BrowserWindow, dialog, ipcMain } from 'electron'

const MOCK = process.argv.includes('--mock')
const APP_DIR = resolve(import.meta.dirname, '..', '..')
const ENGINE_DIR = resolve(APP_DIR, '..', 'engine')
const START_TIMEOUT_MS = 60_000

const token = randomBytes(24).toString('hex')
let engine: ChildProcess | null = null
let port = 0
let restarted = false
let quitting = false
let win: BrowserWindow | null = null

app.commandLine.appendSwitch('enable-gpu-rasterization')

/** Start the engine and resolve with its port once it prints READY <port>. */
function startEngine(): Promise<number> {
  const args = ['--port', '0', '--token', token, '--exit-with-parent']
  const child = MOCK
    ? spawn('node', [join(APP_DIR, 'scripts', 'mock-engine.mjs'), ...args], { windowsHide: true })
    : spawn('uv', ['run', 'python', '-m', 'dj', 'serve', ...args], {
        cwd: ENGINE_DIR,
        windowsHide: true
      })
  engine = child
  child.stderr.on('data', (chunk: Buffer) => process.stderr.write(chunk))

  return new Promise((done, fail) => {
    let ready = false
    const timer = setTimeout(() => {
      fail(new Error('The engine did not start within 60 seconds.'))
      stopEngine()
    }, START_TIMEOUT_MS)
    createInterface({ input: child.stdout }).on('line', (line) => {
      const match = ready ? null : /^READY (\d+)$/.exec(line)
      if (match) {
        ready = true
        clearTimeout(timer)
        done(Number(match[1]))
      } else {
        console.log(`[engine] ${line}`)
      }
    })
    child.on('error', (error) => {
      clearTimeout(timer)
      fail(error)
    })
    child.on('exit', (code) => {
      clearTimeout(timer)
      if (engine === child) engine = null
      if (!ready) fail(new Error(`The engine stopped while starting (exit code ${code}).`))
      else if (!quitting) void recover(code)
    })
  })
}

/** One restart per app run. The page reloads because the new engine has a new port. */
async function recover(code: number | null): Promise<void> {
  if (restarted) {
    dialog.showErrorBox('AI DJ', `The engine stopped again (exit code ${code}). Restart the app.`)
    return
  }
  restarted = true
  console.error(`[engine] exited with ${code}, restarting once`)
  try {
    port = await startEngine()
    win?.webContents.reload()
  } catch (error) {
    dialog.showErrorBox('AI DJ', `The engine could not restart.\n\n${String(error)}`)
  }
}

function stopEngine(): void {
  const child = engine
  engine = null
  if (child?.pid === undefined || child.exitCode !== null) return
  // `uv run` has a Python child of its own, so end the whole tree.
  spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
}

function createWindow(): void {
  win = new BrowserWindow({
    width: 1600,
    height: 960,
    minWidth: 1100,
    minHeight: 700,
    backgroundColor: '#07080B',
    titleBarStyle: 'hidden',
    titleBarOverlay: { color: '#07080B', symbolColor: '#8B90A0', height: 36 },
    show: false,
    webPreferences: {
      preload: join(import.meta.dirname, '..', 'preload', 'index.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true
    }
  })
  win.once('ready-to-show', () => win?.show())
  win.on('closed', () => (win = null))
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', (event) => event.preventDefault())

  const devUrl = process.env['ELECTRON_RENDERER_URL']
  if (devUrl) void win.loadURL(devUrl)
  else void win.loadFile(join(import.meta.dirname, '..', 'renderer', 'index.html'))
}

ipcMain.on('dj:connection', (event) => {
  event.returnValue = { port, token }
})
ipcMain.handle('dj:gpu-status', () => app.getGPUFeatureStatus())
ipcMain.handle('dj:pick-folder', async () => {
  if (!win) return null
  const result = await dialog.showOpenDialog(win, {
    title: 'Choose your music folder',
    properties: ['openDirectory']
  })
  return result.canceled ? null : (result.filePaths[0] ?? null)
})

app.on('before-quit', () => {
  quitting = true
  stopEngine()
})
app.on('window-all-closed', () => app.quit())

void app.whenReady().then(async () => {
  try {
    port = await startEngine()
    createWindow()
  } catch (error) {
    dialog.showErrorBox('AI DJ', `The engine could not start.\n\n${String(error)}`)
    app.quit()
  }
})
