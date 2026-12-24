import { useEffect, useEffectEvent, useState } from 'react'
import type { Panel } from './Drawer'

export function useScreen(
  panel: Panel | null,
  change: (p: Panel | null) => void,
  command: (key: string) => void
) {
  const [full, setFull] = useState(false)
  const [awake, setAwake] = useState(false)
  const [error, setError] = useState(false)
  function toggle(p: Panel) {
    change(
      p === panel || (p === 'Queue' && ['Requests', 'Playlist', 'Favourites'].includes(panel ?? ''))
        ? null
        : p
    )
  }
  function fullscreen() {
    change(null)
    setError(false)
    setFull(!full)
    setAwake(false)
    function failed() {
      setFull(!!document.fullscreenElement)
      setError(true)
    }
    if (full) {
      if (document.fullscreenElement) void document.exitFullscreen().catch(failed)
    } else void document.documentElement.requestFullscreen?.().catch(failed)
  }
  useEffect(() => {
    function sync() {
      setFull(!!document.fullscreenElement)
    }
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  useEffect(() => {
    if (!full || panel) return
    let timeout: number
    function scheduleHide() {
      clearTimeout(timeout)
      timeout = window.setTimeout(() => {
        if (!document.querySelector('dialog[open], :focus-visible')) setAwake(false)
      }, 3000)
    }
    function wake() {
      setAwake(true)
      scheduleHide()
    }
    scheduleHide()
    window.addEventListener('mousemove', wake)
    window.addEventListener('pointerdown', wake)
    window.addEventListener('focusin', wake)
    return () => {
      clearTimeout(timeout)
      window.removeEventListener('mousemove', wake)
      window.removeEventListener('pointerdown', wake)
      window.removeEventListener('focusin', wake)
    }
  }, [full, panel])
  // Keep a single subscription. A second shortcut can arrive as soon as a command completes.
  const shortcut = useEffectEvent((e: KeyboardEvent) => {
    if (
      e.defaultPrevented ||
      e.isComposing ||
      e.ctrlKey ||
      e.metaKey ||
      e.altKey ||
      e.shiftKey ||
      document.querySelector('dialog[open]')
    )
      return
    const el = e.target instanceof HTMLElement ? e.target : null
    const key = e.key.toLowerCase()
    if (key === 'escape' && panel && el?.matches('input[type="search"]')) {
      e.preventDefault()
      change(null)
      return
    }
    if (
      el?.closest(
        'input:not([type="checkbox"],[type="radio"],[type="range"],[type="button"]),textarea,[contenteditable]:not([contenteditable="false"]),[role="textbox"]'
      ) ||
      el?.isContentEditable
    )
      return
    if (key === 'tab' && full) setAwake(true)
    if (key === ' ' && el?.closest('button,select,input:not([type="range"])')) return
    // Letters pick an option while a select has focus.
    if ((key === 'escape' || /^[a-z]$/.test(key)) && el?.closest('select')) return
    if (![' ', 'n', 'l', '0', '1', '2', '3', 'g', 'q', 'f', 'escape'].includes(key)) return
    e.preventDefault()
    if (e.repeat) return
    if (key === 'q') toggle('Queue')
    else if (key === 'f') fullscreen()
    else if (key === 'escape') {
      if (full) fullscreen()
      else change(null)
    } else command(key)
  })
  useEffect(() => {
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])
  return { full, hidden: full && !awake && !panel, toggle, fullscreen, error, clear: () => setError(false) }
}
