import { Disc3 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { EngineClient } from '../shared/engine-client'

export function Media({
  client,
  path,
  qr = false
}: {
  client: EngineClient
  path: string | null
  qr?: boolean
}) {
  const [src, setSrc] = useState<string>()
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!path) return
    let current = true
    let url: string | undefined
    client.imageUrl(path).then(
      (blob) => {
        if (!current) {
          URL.revokeObjectURL(blob)
          return
        }
        url = blob
        setSrc(blob)
      },
      () => {
        if (current) setFailed(true)
      }
    )
    return () => {
      current = false
      if (url) URL.revokeObjectURL(url)
    }
  }, [client, path, attempt])
  if (src && !failed)
    return <img src={src} alt={qr ? 'QR code for song requests' : ''} onError={() => setFailed(true)} />
  if (qr)
    return failed ? (
      <div role="alert">
        Could not load the request code.{' '}
        <button
          onClick={() => {
            setSrc(undefined)
            setFailed(false)
            setAttempt((n) => n + 1)
          }}
        >
          Retry
        </button>
      </div>
    ) : (
      <span role="status">Loading request code…</span>
    )
  return <Disc3 aria-hidden="true" size={32} />
}
