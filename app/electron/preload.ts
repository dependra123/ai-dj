import { contextBridge, ipcRenderer } from 'electron'
import type { DjBridge } from '../src/shared/bridge'

const { port, token } = ipcRenderer.sendSync('dj:connection') as { port: number; token: string }

const bridge: DjBridge = {
  port,
  token,
  getGpuStatus: () => ipcRenderer.invoke('dj:gpu-status'),
  pickFolder: () => ipcRenderer.invoke('dj:pick-folder')
}
contextBridge.exposeInMainWorld('dj', bridge)
