"""The phone request page. Self-contained: the LAN listener serves nothing else."""

from __future__ import annotations

from html import escape

from dj.contracts import RequestItem, Track

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark">
<link rel="icon" href="data:,">
<title>Request a song</title>
<style>
:root{--bg:#07080B;--surface:#0E1015;--surface-2:#151821;--border:#232734;--text:#E8EAF0;
--text-dim:#8B90A0;--danger:#FF4D5E;--ok:#3DDC97;--accent:#5FD6E6;--radius:14px}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.4 Inter,system-ui,sans-serif;
padding:20px 16px 40px;max-width:560px;margin-inline:auto;overflow-wrap:anywhere}
h1{font-size:22px;margin:0 0 16px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--text-dim);margin:28px 0 8px}
input,button{font:inherit;color:var(--text);border:1px solid var(--border);border-radius:var(--radius);
padding:12px 14px;background:var(--surface)}
input{width:100%;margin-bottom:8px}
button{background:var(--surface-2);min-height:46px}
button:disabled{color:var(--text-dim)}
.go{width:100%;background:var(--accent);border-color:var(--accent);color:var(--bg);font-weight:600}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
ul{list-style:none;margin:0;padding:0}
li{display:flex;gap:12px;align-items:center;justify-content:space-between;background:var(--surface);
border:1px solid var(--border);border-radius:var(--radius);padding:10px 12px;margin-bottom:8px}
li div{min-width:0}
small{display:block;color:var(--text-dim)}
li button{flex:none}
#msg{min-height:1.4em;margin:12px 0;color:var(--ok)}
#msg.bad{color:var(--danger)}
a{color:var(--accent)}
</style>
</head>
<body>
<h1>Request a song</h1>
<input id="name" maxlength="40" placeholder="Your name" autocomplete="nickname">
<form id="search">
<input id="q" type="search" maxlength="100" placeholder="Song or artist" autocomplete="off">
<button class="go">Search</button>
</form>
<p id="msg" role="status"></p>
<ul id="results"></ul>
<h2>Waiting requests</h2>
<ul id="waiting">__WAITING__</ul>
<a href="/">Refresh list</a>
<script nonce="__NONCE__">
const $ = (id) => document.getElementById(id)
const name = $('name')
try { name.value = localStorage.getItem('name') || '' } catch {}
name.addEventListener('change', () => { try { localStorage.setItem('name', name.value) } catch {} })

function say(text, bad) {
  $('msg').textContent = text
  $('msg').className = bad ? 'bad' : ''
}

async function call(url, body) {
  let response
  try {
    response = await fetch(url, body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    })
  } catch {
    throw new Error("Can't reach the DJ. Are you on the same Wi-Fi?")
  }
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'That did not work.')
  return data
}

function row(track) {
  const item = document.createElement('li')
  const text = document.createElement('div')
  const by = document.createElement('small')
  const button = document.createElement('button')
  text.textContent = track.title
  by.textContent = track.artist
  text.append(by)
  button.textContent = 'Request'
  button.addEventListener('click', async () => {
    button.disabled = true
    try {
      const result = await call('/api/request', { track_id: track.id, name: name.value.trim().slice(0, 40) })
      say(result.position ? 'Your request is #' + result.position : 'Request received')
      button.textContent = 'Requested'
    } catch (error) {
      say(error.message, true)
      button.disabled = false
    }
  })
  item.append(text, button)
  return item
}

$('search').addEventListener('submit', async (event) => {
  event.preventDefault()
  try {
    const tracks = await call('/api/search?q=' + encodeURIComponent($('q').value))
    $('results').replaceChildren(...tracks.map(row))
    say(tracks.length ? '' : 'Nothing found.')
  } catch (error) {
    say(error.message, true)
  }
})

$('waiting').addEventListener('click', async (event) => {
  const button = event.target.closest('button[data-id]')
  if (!button) return
  button.disabled = true
  try {
    const result = await call('/api/vote', { request_id: button.dataset.id })
    button.textContent = '+ ' + result.votes
    say(result.position ? 'That request is #' + result.position : 'Vote counted')
  } catch (error) {
    say(error.message, true)
    button.disabled = false
  }
})
</script>
</body>
</html>
"""


def _row(item: RequestItem, track: Track) -> str:
    title, artist = escape(track.title), escape(track.artist)
    who, key = escape(item.requested_by), escape(item.id)
    return (
        f"<li><div>{title}<small>{artist} &middot; asked by {who}</small></div>"
        f'<button data-id="{key}" aria-label="Upvote">+ {item.votes}</button></li>'
    )


def render(waiting: list[tuple[RequestItem, Track]], nonce: str) -> str:
    rows = "".join(_row(item, track) for item, track in waiting)
    rows = rows or "<li><div><small>Nothing waiting yet.</small></div></li>"
    # The nonce goes in first, so nothing inside a song title can be replaced.
    return _PAGE.replace("__NONCE__", nonce).replace("__WAITING__", rows)
