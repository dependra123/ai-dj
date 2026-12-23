import { FolderOpen } from 'lucide-react'
import { useCallback, useState } from 'react'
import type { LibraryInfo } from '../shared/contracts'
import type { EngineClient } from '../shared/engine-client'
import { useAction, useLoad } from './hooks'

export function useLibrary(client: EngineClient, online: boolean, refresh: () => void) {
  const load = useCallback(() => client.library(), [client])
  const library = useLoad(online ? load : null)
  const picker = useAction()
  const [rejected, setRejected] = useState<LibraryInfo>()
  function choose(recheck?: string) {
    void picker.run(async () => {
      const path = recheck ?? (await window.dj.pickFolder())
      if (!path) {
        setRejected(undefined)
        return
      }
      const info = await client.setLibrary(path)
      if (info.status !== 'ok' && info.status !== 'empty') {
        setRejected({ ...info, path })
        return
      }
      setRejected(undefined)
      library.replace(info)
      refresh()
    })
  }
  function check() {
    picker.clear()
    // Setting the folder again also rescans it. Reading its status doesn't.
    const path = rejected?.path ?? library.data?.path
    if (path) choose(path)
    else library.retry()
  }
  return { library, picker, choose: () => choose(), online, check, rejected }
}

export function Library({ model, empty = false }: { model: ReturnType<typeof useLibrary>; empty?: boolean }) {
  const { library, picker, choose, online, check, rejected } = model
  const info = rejected ?? library.data
  return (
    <div className="stack library">
      {empty ? <h2>Point me at your music folder</h2> : <h3>Music folder</h3>}
      {info?.path && <div className="path wrap">{info.path}</div>}
      {library.loading && <span role="status">Checking your music folder…</span>}
      {library.error && (
        <div role="alert">
          Could not check the folder. {library.error} <button onClick={library.retry}>Retry</button>
        </div>
      )}
      {picker.error ? (
        <p role="alert">{picker.error}</p>
      ) : (
        info && <p role={rejected ? 'alert' : 'status'}>{info.message}</p>
      )}
      {(info?.status === 'missing' || info?.status === 'unreadable') && (
        <button className="surface" disabled={!online || picker.busy || library.pending} onClick={check}>
          {library.pending ? 'Checking folder…' : 'Check again'}
        </button>
      )}
      <button
        className={empty ? 'primary' : 'surface'}
        onClick={choose}
        disabled={!online || picker.busy || library.pending}
      >
        <FolderOpen />
        {picker.busy ? 'Checking folder…' : !empty && info?.path ? 'Change folder' : 'Choose folder'}
      </button>
    </div>
  )
}
