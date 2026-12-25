let songs = []      // static build: GET ./songs.json -> [{file: "..."}]
                    // titles/artists come from the audio tags at play time.

let currentIndex = 0
let playMode = 'random'
const PLAY_MODES = ['list', 'random', 'single']
const MODE_LABELS = { list: '列表循环', random: '随机播放', single: '单曲循环' }
let lyricsData = []
let saveTimer = null
let tagToken = 0
let lyricToken = 0

const audio = document.getElementById('audioPlayer')
const coverImg = document.getElementById('coverImg')
const bgLayer = document.getElementById('bgLayer')
const songNameEl = document.getElementById('currentSongName')
const artistEl = document.getElementById('currentArtist')
const lyricsContainer = document.getElementById('lyricsContainer')
const lyricsWin = document.getElementById('lyricsWin')
const progressFill = document.getElementById('progressFill')
const currentTimeEl = document.getElementById('currentTime')
const totalTimeEl = document.getElementById('totalTime')
const playIcon = document.getElementById('playIcon')
const playlistPopup = document.getElementById('playlistPopup')
const listContent = document.getElementById('listContent')
const searchPopup = document.getElementById('searchPopup')
const searchInput = document.getElementById('searchInput')
const searchResults = document.getElementById('searchResults')
const modeBtn = document.getElementById('modeBtn')
const infoBtn = document.getElementById('infoBtn')
const infoPopup = document.getElementById('infoPopup')
const infoContent = document.getElementById('infoContent')

// Fit the design canvas into any viewport (width AND height) so phones,
// tablets and desktops all show exactly one page with no scrolling.
// Canvas sizes must match style.css: landscape 1400x800, portrait 800x1400.
const playerEl = document.querySelector('.glass-player')
function fitStage() {
  const portrait = window.innerHeight > window.innerWidth
  const designW = portrait ? 800 : 1400
  const designH = portrait ? 1400 : 800
  const scale = Math.min(
    window.innerWidth / designW,
    window.innerHeight / designH
  ) * 0.98
  playerEl.style.setProperty('--fit-scale', scale)
}
let resizeTimer = null
window.addEventListener('resize', () => {
  fitStage()
  // Canvas width changes on rotation, so re-measure after the resize settles.
  clearTimeout(resizeTimer)
  resizeTimer = setTimeout(refreshMarquee, 150)
})
fitStage()

// ===== Keep the screen awake (standard Screen Wake Lock API) =====
// Requires a secure context (HTTPS or localhost). If the API is missing or
// the request is rejected, just ignore it - no fallback needed.
let wakeLock = null

async function requestWakeLock() {
  if (!('wakeLock' in navigator)) return
  try {
    wakeLock = await navigator.wakeLock.request('screen')
    wakeLock.addEventListener('release', () => { wakeLock = null })
  } catch {}
}

requestWakeLock()
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') requestWakeLock()
})
document.addEventListener('click', requestWakeLock, { passive: true })

// Clear cookies
document.cookie.split(';').forEach(c => {
  document.cookie = c.trim().split('=')[0] + '=;expires=Thu, 01 Jan 1970 00:00:00 GMT;path=/'
})

// Playback state lives only in memory: nothing is written to the client's disk/flash.
// Discard the key left behind by older versions that used localStorage.
try { localStorage.removeItem('ciallo_state') } catch {}
let memoryState = null

function saveState() {
  memoryState = {
    index: currentIndex,
    time: audio.currentTime,
    mode: playMode,
  }
}

function loadState() {
  return memoryState
}

// Replace the old ellipsis behaviour: wrap the text in a span and pan it back
// and forth only when it actually overflows. scrollWidth/clientWidth are
// layout sizes, so the CSS scale transform on the player does not affect them.
function setMarqueeText(el, text) {
  el.classList.remove('marquee')
  el.style.removeProperty('--marquee-distance')
  el.style.removeProperty('--marquee-duration')
  const inner = document.createElement('span')
  inner.className = 'marquee-inner'
  inner.textContent = text
  el.replaceChildren(inner)
  const overflow = inner.scrollWidth - el.clientWidth
  if (overflow > 2) {
    el.style.setProperty('--marquee-distance', `-${overflow}px`)
    el.style.setProperty('--marquee-duration',
      `${Math.min(10, Math.max(3, overflow / 60)).toFixed(1)}s`)
    el.classList.add('marquee')
  }
}

// songs.json only carries the file name. Derive the stem for the same-named
// lyrics file (r/<stem>.lrc) and a display fallback until tags arrive.
function songStem(file) { return String(file || '').replace(/\.[^./\\]+$/, '') }
function songTitle(s) { return s.title || songStem(s.file) }
function songArtist(s) { return s.artist || '' }

function refreshMarquee() {
  const s = songs[currentIndex]
  if (s) {
    setMarqueeText(songNameEl, songTitle(s))
    setMarqueeText(artistEl, songArtist(s))
  }
}

// Album art is parsed in the browser from the picture embedded in the music
// file itself (see cover.js), so the server stores no separate cover files.
// Blob URLs live only in memory and are released when the song changes.
let coverToken = 0
let coverObjectUrl = null

function setCoverSrc(src) {
  const prev = coverObjectUrl
  coverObjectUrl = src.indexOf('blob:') === 0 ? src : null
  let released = false
  const release = () => {
    if (released) return
    released = true
    if (prev) URL.revokeObjectURL(prev)
  }
  coverImg.onload = release
  coverImg.onerror = () => {
    release()
    if (coverObjectUrl) { URL.revokeObjectURL(coverObjectUrl); coverObjectUrl = null }
    coverImg.onerror = null
    coverImg.src = './i/default.png'
    bgLayer.style.backgroundImage = `url('./i/default.png')`
  }
  coverImg.src = src
  bgLayer.style.backgroundImage = `url('${src}')`
}

function applyEmbeddedCover(music) {
  const token = ++coverToken
  EmbeddedCover.extractCoverUrl(music)
    .then(url => {
      if (token !== coverToken) {   // a newer song won while we were reading
        if (url) URL.revokeObjectURL(url)
        return
      }
      if (url) setCoverSrc(url)
      else setCoverSrc('./i/default.png')
    })
    .catch(() => {
      if (token === coverToken) setCoverSrc('./i/default.png')
    })
}

// Lyrics must be named exactly like the audio file (r/<stem>.lrc). A missing
// file falls back to i/default.lrc which shows "暂无歌词".
function loadLyrics(music, token) {
  const url = './r/' + encodeURIComponent(songStem(music) + '.lrc')
  const apply = text => {
    if (token !== lyricToken) return
    lyricsData = text.split('\n')
      .map(l => {
        // 同时兼容 [mm:ss.xx] 与 [mm:ss:xx]（三段冒号，如首行文件名 [00:00:00]）
        const m = l.match(/\[(\d+):(\d+)[.:](\d+)\](.*)/)
        return m ? { time: parseInt(m[1]) * 60 + parseInt(m[2]) + parseFloat('0.' + m[3]), text: m[4].trim() } : null
      })
      .filter(x => x && x.text)
    renderLyrics()
  }
  fetch(url)
    .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.text() })
    .then(apply)
    .catch(() => {
      fetch('./i/default.lrc')
        .then(r => r.text())
        .then(apply)
        .catch(() => {
          if (token === lyricToken) { lyricsData = []; renderLyrics() }
        })
    })
}

function loadSong(index) {
  currentIndex = parseInt(index)
  const s = songs[currentIndex]
  if (!s) return
  const tagT = ++tagToken
  const lyricT = ++lyricToken

  setMarqueeText(songNameEl, songTitle(s))
  setMarqueeText(artistEl, songArtist(s))
  applyEmbeddedCover(s.file)
  audio.src = './m/' + encodeURIComponent(s.file)
  lyricsContainer.style.transform = 'translateY(0px)'
  saveState()
  // Keep the short link in the address bar in sync with the current song.
  try { history.replaceState(null, '', `?song=${currentIndex + 1}`) } catch {}

  // Read all text tags once per song (cached afterwards) for the info panel.
  if (!s._tagged) {
    s._tagged = true
    EmbeddedCover.extractTags(s.file)
      .then(tags => {
        if (tagT !== tagToken) return
        s.tags = tags || {}
        s.title = s.tags.title || ''
        s.artist = s.tags.artist || ''
        setMarqueeText(songNameEl, songTitle(s))
        setMarqueeText(artistEl, songArtist(s))
        updateListUI()
        if (searchPopup.classList.contains('show')) renderSearchResults()
        if (infoPopup.classList.contains('show')) renderInfo()
      })
      .catch(() => {})
  }

  if (infoPopup.classList.contains('show')) renderInfo()
  loadLyrics(s.file, lyricT)
  updateListUI()
}

function renderLyrics() {
  lyricsContainer.innerHTML = lyricsData.map(l => `<div class="lyric-line">${l.text}</div>`).join('')
}

function updateLyrics(time) {
  const idx = lyricsData.findIndex((l, i) =>
    time >= l.time && (!lyricsData[i + 1] || time < lyricsData[i + 1].time)
  )
  if (idx === -1) return

  const lines = lyricsContainer.querySelectorAll('.lyric-line')
  if (!lines[idx]) return

  lines.forEach(l => l.classList.remove('active'))
  lines[idx].classList.add('active')

  const winH = lyricsWin.offsetHeight
  const offset = lines[idx].offsetTop - winH * 0.2
  lyricsContainer.style.transform = `translateY(-${Math.max(0, offset)}px)`
}

function nextSong() {
  let nextIdx
  if (playMode === 'random' && songs.length > 1) {
    do { nextIdx = Math.floor(Math.random() * songs.length) } while (nextIdx === currentIndex)
  } else {
    nextIdx = (currentIndex + 1) % songs.length
  }
  loadSong(nextIdx)
  audio.play()
}

function prevSong() {
  let nextIdx
  if (playMode === 'random' && songs.length > 1) {
    do { nextIdx = Math.floor(Math.random() * songs.length) } while (nextIdx === currentIndex)
  } else {
    nextIdx = (currentIndex - 1 + songs.length) % songs.length
  }
  loadSong(nextIdx)
  audio.play()
}

function formatTime(s) {
  return `${Math.floor(s / 60).toString().padStart(2, '0')}:${Math.floor(s % 60).toString().padStart(2, '0')}`
}

function updatePlayIcons(playing) {
  playIcon.className = playing ? 'fas fa-pause' : 'fas fa-play'
}

function updateProgress() {
  if (isNaN(audio.duration)) return
  const per = (audio.currentTime / audio.duration) * 100
  progressFill.style.width = per + '%'
  currentTimeEl.textContent = formatTime(audio.currentTime)
  totalTimeEl.textContent = formatTime(audio.duration)
  updateLyrics(audio.currentTime)
}

function togglePlay() {
  audio.paused ? audio.play() : audio.pause()
}

function setPlayMode(mode) {
  playMode = mode
  modeBtn.textContent = MODE_LABELS[mode] || MODE_LABELS.list
  saveState()
}

function songEntry(s, i) {
  const artist = songArtist(s)
  return `<div class="song-item ${i === currentIndex ? 'active' : ''}" data-index="${i}"><span class="song-index">${i + 1}</span>${songTitle(s)}${artist ? ' - ' + artist : ''}</div>`
}

function updateListUI() {
  listContent.innerHTML = songs.map(songEntry).join('')
}

// ===== Track information panel =====
// Full tags are cached on the song object (s.tags) when it first plays.
const INFO_FIELDS = [
  ['title', '歌名'], ['artist', '歌手'], ['album', '专辑'], ['genre', '流派'],
  ['year', '年份'], ['comment', '备注'], ['tracknumber', '音轨'],
  ['discnumber', '碟号'], ['albumartist', '专辑歌手'], ['composer', '作曲'],
  ['lyricist', '作词'], ['copyright', '版权'], ['publisher', '出版'],
  ['encoder', '编码器'], ['encodedby', '编码者'], ['language', '语言'],
  ['bpm', '节拍'], ['subtitle', '副标题'], ['grouping', '分组']
]

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
}

function cleanInfoValue(v) {
  if (v == null) return ''
  let s = String(v).trim()
  // NetEase stores an encrypted "163 key(Don't modify):..." blob in the
  // FLAC description tag; it is not a real remark, so hide it entirely.
  if (/^163 key\(Don't modify\)/i.test(s)) return ''
  return s
}

function renderInfo() {
  const s = songs[currentIndex]
  if (!s) return
  const tags = s.tags || {}
  const rows = INFO_FIELDS
    .map(([key, label]) => [label, cleanInfoValue(tags[key])])
    .filter(([, v]) => v)
    .map(([label, v]) =>
      `<div class="info-row"><span class="info-label">${label}</span>` +
      `<span class="info-value">${escapeHtml(v)}</span></div>`)
  const name = String(s.file || '')
  const dot = name.lastIndexOf('.')
  const ext = dot < 0 ? '' : name.slice(dot + 1)
  rows.push(
    `<div class="info-row"><span class="info-label">格式</span>` +
    `<span class="info-value">${escapeHtml(ext)}</span></div>`)
  infoContent.innerHTML = rows.join('')
}

// Filter the in-memory song list by file name or tag-derived name/artist;
// no network request needed.
function renderSearchResults() {
  const q = searchInput.value.trim().toLowerCase()
  const matches = songs
    .map((s, i) => ({ s, i }))
    .filter(({ s }) => !q || `${s.file} ${songTitle(s)} ${songArtist(s)}`.toLowerCase().includes(q))
  searchResults.innerHTML = matches.length
    ? matches.map(({ s, i }) => songEntry(s, i)).join('')
    : '<div class="search-empty">没有匹配的曲目</div>'
  searchResults.scrollTop = 0  // never let the popup scroll the page
}

function selectSong(i) {
  loadSong(i)
  audio.play()
  playlistPopup.classList.remove('show')
  searchPopup.classList.remove('show')
  infoPopup.classList.remove('show')
}

function seekTo(e, container) {
  if (isNaN(audio.duration) || audio.duration <= 0) return
  const rect = container.getBoundingClientRect()
  const ratio = (e.clientX - rect.left) / rect.width
  const targetTime = ratio * audio.duration

  if (audio.readyState >= 1) {
    audio.currentTime = targetTime
    setTimeout(() => {
      if (Math.abs(audio.currentTime - targetTime) > 1 && audio.currentTime < 1) {
        const wasPlaying = !audio.paused
        audio.load()
        audio.addEventListener('canplay', function once() {
          audio.currentTime = targetTime
          if (wasPlaying) audio.play()
          audio.removeEventListener('canplay', once)
        })
      }
    }, 100)
  }
}

// ===== Event Listeners =====

document.getElementById('playPauseBtn').addEventListener('click', togglePlay)
document.getElementById('prevBtn').addEventListener('click', prevSong)
document.getElementById('nextBtn').addEventListener('click', nextSong)
document.getElementById('pContainer').addEventListener('click', e => seekTo(e, e.currentTarget))

document.getElementById('listBtn').addEventListener('click', e => {
  e.stopPropagation()
  searchPopup.classList.remove('show')
  infoPopup.classList.remove('show')
  const showing = playlistPopup.classList.toggle('show')
  if (showing) {
    const active = listContent.querySelector('.song-item.active')
    if (active) {
      // Scroll ONLY inside the popup. scrollIntoView() also scrolls html/body,
      // which shifts the whole scaled canvas up; because the page is
      // overflow:hidden there is no way to scroll back except reloading.
      const target = active.offsetTop - (playlistPopup.clientHeight - active.offsetHeight) / 2
      playlistPopup.scrollTop = Math.max(0, target)
    }
    pinPageToTop()
  }
})

// Keep the single-page layout pinned: the scaled 800x1400 canvas overflows the
// viewport in layout terms, so any document-level scroll would move the page
// with no visible scrollbar to recover. Snap it back if it ever happens.
function pinPageToTop() {
  if (window.scrollY || window.pageYOffset ||
      document.documentElement.scrollTop || document.body.scrollTop) {
    window.scrollTo(0, 0)
    document.documentElement.scrollTop = 0
    document.body.scrollTop = 0
  }
}
window.addEventListener('scroll', pinPageToTop, { passive: true })

listContent.addEventListener('click', e => {
  const item = e.target.closest('.song-item')
  if (item) selectSong(parseInt(item.dataset.index))
})

document.getElementById('searchBtn').addEventListener('click', e => {
  e.stopPropagation()
  playlistPopup.classList.remove('show')
  infoPopup.classList.remove('show')
  const showing = searchPopup.classList.toggle('show')
  if (showing) {
    searchInput.value = ''
    renderSearchResults()
    searchInput.focus()
    pinPageToTop()
  }
})
searchPopup.addEventListener('click', e => e.stopPropagation())
searchInput.addEventListener('input', renderSearchResults)
searchResults.addEventListener('click', e => {
  const item = e.target.closest('.song-item')
  if (item) {
    selectSong(parseInt(item.dataset.index))
    searchPopup.classList.remove('show')
  }
})

infoBtn.addEventListener('click', e => {
  e.stopPropagation()
  playlistPopup.classList.remove('show')
  searchPopup.classList.remove('show')
  renderInfo()
  const showing = infoPopup.classList.toggle('show')
  if (showing) pinPageToTop()
})
infoPopup.addEventListener('click', e => e.stopPropagation())

modeBtn.addEventListener('click', () => {
  setPlayMode(PLAY_MODES[(PLAY_MODES.indexOf(playMode) + 1) % PLAY_MODES.length])
})

audio.addEventListener('play', () => updatePlayIcons(true))
audio.addEventListener('pause', () => updatePlayIcons(false))
audio.addEventListener('timeupdate', () => {
  updateProgress()
  if (!saveTimer) {
    saveTimer = setTimeout(() => { saveState(); saveTimer = null }, 2000)
  }
})
audio.addEventListener('ended', () => {
  if (playMode === 'single') {
    audio.currentTime = 0
    audio.play()
  } else {
    nextSong()
  }
})

window.addEventListener('click', () => {
  playlistPopup.classList.remove('show')
  searchPopup.classList.remove('show')
  infoPopup.classList.remove('show')
})
playlistPopup.addEventListener('click', e => e.stopPropagation())

// Short link: /9, ?song=9, #9 -> playlist song #9 (1-based, the number shown
// in the playlist), e.g. /9 opens 心路. Query wins over hash, hash over path.
function songFromUrl() {
  const params = new URLSearchParams(location.search)
  const raw = params.get('song') || params.get('s') ||
    location.hash.replace(/^#/, '') ||
    location.pathname.replace(/^\/|\/$/g, '')
  if (!/^\d+$/.test(raw)) return null
  const n = parseInt(raw, 10)
  return n >= 1 && n <= songs.length ? n - 1 : null
}

// Restore saved state - now runs after the backend returns the song list
function initPlayer() {
  const saved = loadState()
  const urlIdx = songFromUrl()
  const startIdx = urlIdx !== null ? urlIdx
    : (saved && saved.index >= 0 && saved.index < songs.length ? saved.index : 0)
  loadSong(startIdx)
  if (saved && saved.time > 0) {
    audio.addEventListener('loadedmetadata', () => {
      audio.currentTime = Math.min(saved.time, audio.duration || 0)
    }, { once: true })
  }
  if (saved && saved.mode) {
    setPlayMode(saved.mode)
  }
}

fetch('./songs.json')
  .then(r => r.json())
  .then(data => {
    const list = Array.isArray(data) ? data : (data.songs || [])
    songs = list
      .filter(x => x && x.file)
      .map(x => ({ file: x.file, title: '', artist: '', _tagged: false }))
    initPlayer()
  })
  .catch(err => {
    console.error('Failed to load song list:', err)
    document.getElementById('currentSongName').textContent = '歌曲列表加载失败'
  })
