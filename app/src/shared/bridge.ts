/** What the preload script exposes as window.dj. */
export interface DjBridge {
  port: number
  token: string
  getGpuStatus(): Promise<Record<string, string>>
  /** The chosen folder, or null when the dialog is cancelled. */
  pickFolder(): Promise<string | null>
}

declare global {
  interface Window {
    dj: DjBridge
  }
}
