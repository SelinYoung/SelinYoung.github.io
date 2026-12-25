/* Embedded album art + text tags for the static-only player.
 *
 * The picture and the title/artist live inside the music file (ID3v2
 * APIC/PIC + TIT2/TPE1, FLAC/Ogg METADATA_BLOCK_PICTURE + Vorbis comments).
 * Only the tag region is fetched with HTTP Range requests, parsed in the
 * browser, and exposed as in-memory values / blob URLs. No cover files are
 * stored on the server and nothing is written to disk.
 */
;(function (root) {
  'use strict'

  const MAX_TAG = 32 * 1024 * 1024  // 8 MiB skipped 9-10 MiB covers; still far below a whole song
  const HEAD_BYTES = 16 * 1024      // first Range request (tag headers only)
  const OGG_BYTES = 256 * 1024
  const OGG_PREFIX = 'METADATA_BLOCK_PICTURE='

  function latin1(b, s, e) {
    let out = ''
    for (let i = s; i < e && i < b.length; i++) out += String.fromCharCode(b[i])
    return out
  }
  function u16(b, p) { return (b[p] << 8) | b[p + 1] }
  function u24(b, p) { return (b[p] << 16) | (b[p + 1] << 8) | b[p + 2] }
  function u32(b, p) { return ((b[p] << 24) | (b[p + 1] << 16) | (b[p + 2] << 8) | b[p + 3]) >>> 0 }
  function u32le(b, p) { return ((b[p + 3] << 24) | (b[p + 2] << 16) | (b[p + 1] << 8) | b[p]) >>> 0 }
  function synchsafe(b, p) { return ((b[p] << 21) | (b[p + 1] << 14) | (b[p + 2] << 7) | b[p + 3]) >>> 0 }
  function starts(b, p, str) { return latin1(b, p, p + str.length) === str }
  function deunsync(b) {
    const out = []
    for (let i = 0; i < b.length; i++) {
      out.push(b[i])
      if (b[i] === 0xff && b[i + 1] === 0x00) i++
    }
    return new Uint8Array(out)
  }
  function zeroPair(b, from) {
    // UTF-16 NUL is 2 bytes. Scan on 2-byte boundaries: an ASCII character
    // ends with 0x00, so a byte-wise find() can match one byte too early and
    // leave a stray NUL in front of the image data.
    for (let i = from; i + 1 < b.length; i += 2) {
      if (b[i] === 0 && b[i + 1] === 0) return i
    }
    return -1
  }

  // Decode an ID3 text-frame payload. enc: 0=ISO-8859-1, 1=UTF-16 with BOM,
  // 2=UTF-16BE, 3=UTF-8 (mirrors mutagen's easy=True tag reading).
  function decodeText(bytes, enc) {
    if (!bytes || !bytes.length) return ''
    try {
      if (enc === 1) {
        if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes.subarray(2))
        if (bytes[0] === 0xfe && bytes[1] === 0xff) return new TextDecoder('utf-16be').decode(bytes.subarray(2))
        return new TextDecoder('utf-16le').decode(bytes)
      }
      if (enc === 2) return new TextDecoder('utf-16be').decode(bytes)
      if (enc === 3) return new TextDecoder('utf-8').decode(bytes)
      return new TextDecoder('iso-8859-1').decode(bytes)
    } catch {
      return latin1(bytes, 0, bytes.length)
    }
  }

  // Trim trailing NULs that some taggers leave in text frames.
  function cleanText(s) { return s.replace(/\x00+$/, '').trim() }

  // Trust magic bytes first: some taggers declare JPEG while embedding PNG.
  function imageMime(d, hint) {
    if (d[0] === 0xff && d[1] === 0xd8 && d[2] === 0xff) return 'image/jpeg'
    if (starts(d, 0, '\x89PNG\r\n\x1a\n')) return 'image/png'
    if (starts(d, 0, 'GIF87a') || starts(d, 0, 'GIF89a')) return 'image/gif'
    if (starts(d, 0, 'RIFF') && starts(d, 8, 'WEBP')) return 'image/webp'
    if (d[0] === 0x42 && d[1] === 0x4d) return 'image/bmp'
    if (hint && hint.indexOf('/') >= 0 && hint !== 'image/') return hint.toLowerCase()
    return 'image/jpeg'
  }

  function parseApic(body, version) {
    if (body.length < 4) return null
    const enc = body[0]
    let mime = '', pos
    if (version === 2) {
      // PIC: encoding + 3-char format + NUL + picture type + desc + NUL + data
      const fmt = latin1(body, 1, 4).toLowerCase()
      mime = fmt.indexOf('jpg') === 0 ? 'image/jpeg' : (fmt === 'png' ? 'image/png' : '')
      if (body[4] !== 0) return null
      pos = 6
    } else {
      // APIC: encoding + MIME + NUL + picture type + desc + NUL + data
      const nul = body.indexOf(0, 1)
      if (nul < 0) return null
      mime = latin1(body, 1, nul)
      pos = nul + 2
    }
    if (pos >= body.length) return null
    if (enc === 1 || enc === 2) {          // UTF-16 description terminator
      const end = zeroPair(body, pos)
      if (end < 0) return null
      pos = end + 2
    } else {
      const end = body.indexOf(0, pos)
      if (end < 0) return null
      pos = end + 1
    }
    const data = body.subarray(pos)
    return data.length ? { mime: imageMime(data, mime), data } : null
  }

  function id3Body(tag) {
    if (tag.length < 10) return null
    const ver = tag[3], flags = tag[4], size = synchsafe(tag, 6)
    if (size <= 0 || size > MAX_TAG || tag.length < 10 + size) return null
    let body = tag.subarray(10, 10 + size)
    if (ver === 3 && (flags & 0x80)) body = deunsync(body)
    else if (ver === 4 && (flags & 0x40)) {
      if (body.length < 4) return null
      body = body.subarray(Math.min(synchsafe(body, 0), body.length))
    }
    return { ver, body }
  }

  // Walk ID3 frames, calling cb(fid, payload) until it returns true.
  function eachId3Frame(tag, cb) {
    const parsed = id3Body(tag)
    if (!parsed) return
    const { ver, body } = parsed
    const n = body.length
    let pos = 0
    while (pos + 10 <= n) {
      const v2 = ver === 2
      const fid = latin1(body, pos, pos + (v2 ? 3 : 4))
      if (!/^[A-Z0-9]{3,4}$/.test(fid)) break
      let fsize, fhead, fflags = 0
      if (v2) {
        fsize = u24(body, pos + 3)
        fhead = 6
      } else {
        fsize = ver === 4 ? synchsafe(body, pos + 4) : u32(body, pos + 4)
        fhead = 10
        fflags = u16(body, pos + 8)
      }
      if (fsize <= 0 || pos + fhead + fsize > n) break
      let payload = body.subarray(pos + fhead, pos + fhead + fsize)
      if (ver === 4 && (fflags & 0x02)) payload = deunsync(payload)
      if (cb(fid, payload, fflags)) return
      pos += fhead + fsize
    }
  }

  function parseId3Tag(tag) {
    let found = null
    eachId3Frame(tag, (fid, payload, fflags) => {
      if ((fid === 'APIC' || fid === 'PIC') && !(fflags & 0xc0)) {
        found = parseApic(payload, tag[3] === 2 ? 2 : tag[3])
        return !!found
      }
      return false
    })
    return found
  }

  // ID3 text frames -> canonical keys (v2.3/2.4 4-char, v2.2 3-char).
  const ID3_TEXT = {
    TIT2: 'title', TT2: 'title',
    TPE1: 'artist', TP1: 'artist',
    TALB: 'album', TAL: 'album',
    TCON: 'genre', TCO: 'genre',
    TYER: 'year', TYE: 'year', TDRC: 'year', TDR: 'year',
    TRCK: 'tracknumber', TRK: 'tracknumber',
    TPE2: 'albumartist', TP2: 'albumartist',
    TPOS: 'discnumber', TPA: 'discnumber',
    TCOM: 'composer', TCM: 'composer',
    TLYR: 'lyricist', TEXT: 'lyricist', TXT: 'lyricist',
    TCOP: 'copyright', TCP: 'copyright',
    TENC: 'encodedby', TEN: 'encodedby',
    TSSE: 'encoder', TSS: 'encoder',
    TBPM: 'bpm', TBP: 'bpm',
    TLAN: 'language', TLA: 'language',
    TPUB: 'publisher', TPB: 'publisher',
    TIT1: 'grouping', TT1: 'grouping',
    TIT3: 'subtitle', TT3: 'subtitle'
  }

  // COMM/COM: encoding(1) + language(3) + short description + NUL + text.
  function parseCommPayload(payload) {
    if (payload.length < 5) return ''
    const enc = payload[0]
    let p = 4                                   // skip encoding + language
    if (enc === 1 || enc === 2) {
      const end = zeroPair(payload, p)
      if (end < 0) return ''
      p = end + 2
    } else {
      const end = payload.indexOf(0, p)
      if (end < 0) return ''
      p = end + 1
    }
    return cleanText(decodeText(payload.subarray(p), enc))
  }

  function parseId3TextTag(tag) {
    const out = {}
    eachId3Frame(tag, (fid, payload, fflags) => {
      if (fflags & 0xc0) return false
      const key = ID3_TEXT[fid]
      if (key && !out[key] && payload.length) {
        out[key] = cleanText(decodeText(payload.subarray(1), payload[0]))
      } else if ((fid === 'COMM' || fid === 'COM') && !out.comment) {
        out.comment = parseCommPayload(payload)
      }
      return false
    })
    return out
  }

  // uint32 picture type | uint32 mime_len | mime | uint32 desc_len | desc |
  // width | height | depth | indexed_colours | uint32 data_len | image bytes
  function parseFlacPicture(data) {
    if (data.length < 32) return null
    let p = 4                                     // picture type comes FIRST
    const mimeLen = u32(data, p); p += 4
    if (mimeLen > 1024 || p + mimeLen > data.length) return null
    const mime = latin1(data, p, p + mimeLen); p += mimeLen
    if (p + 4 > data.length) return null
    const descLen = u32(data, p); p += 4 + descLen + 16
    if (p + 4 > data.length) return null
    const dataLen = u32(data, p); p += 4
    const img = data.subarray(p, p + dataLen)
    return img.length ? { mime: imageMime(img, mime), data: img } : null
  }

  // Walk FLAC metadata blocks, returning the first block of `type`.
  async function flacBlock(readAt, type) {
    let pos = 4                                   // skip "fLaC"
    for (let i = 0; i < 64; i++) {
      const h = await readAt(pos, 4)
      if (!h || h.length < 4) return null
      const last = h[0] & 0x80, btype = h[0] & 0x7f, len = u24(h, 1)
      if (btype === type) {
        if (len > MAX_TAG) return null
        const d = await readAt(pos + 4, len)
        return d ? { data: d, last } : null
      }
      pos += 4 + len
      if (last) return null
    }
    return null
  }

  async function parseFlacMetadata(readAt) {
    const block = await flacBlock(readAt, 6)
    return block ? parseFlacPicture(block.data) : null
  }

  // Vorbis comment block: vendor length + vendor + count + [len + comment]...
  function vorbisComments(data) {
    if (data.length < 4) return []
    let q = 4 + u32le(data, 0)
    if (q + 4 > data.length) return []
    const count = u32le(data, q); q += 4
    const out = []
    for (let k = 0; k < Math.min(count, 512); k++) {
      if (q + 4 > data.length) break
      const clen = u32le(data, q); q += 4
      if (q + clen > data.length) break
      out.push(data.subarray(q, q + clen)); q += clen
    }
    return out
  }

  // Handle both bare Vorbis comments (FLAC) and a full Ogg packet.
  function commentsFromPacket(packet) {
    if (starts(packet, 0, '\x03vorbis') || starts(packet, 0, 'OpusTags')) {
      return vorbisComments(packet.subarray(starts(packet, 0, '\x03vorbis') ? 7 : 8))
    }
    return []
  }

  // Vorbis comment names -> the same canonical keys as ID3_TEXT above.
  const VORBIS_KEYS = {
    TITLE: 'title', ARTIST: 'artist', ALBUM: 'album', GENRE: 'genre',
    DATE: 'year', YEAR: 'year',
    COMMENT: 'comment', DESCRIPTION: 'comment',
    TRACKNUMBER: 'tracknumber', TRACK: 'tracknumber',
    ALBUMARTIST: 'albumartist', 'ALBUM ARTIST': 'albumartist',
    DISCNUMBER: 'discnumber', DISC: 'discnumber',
    COMPOSER: 'composer', LYRICIST: 'lyricist',
    COPYRIGHT: 'copyright', ENCODER: 'encoder', ENCODEDBY: 'encodedby',
    BPM: 'bpm', LANGUAGE: 'language', ORGANIZATION: 'publisher',
    LABEL: 'publisher', SUBTITLE: 'subtitle', GROUPING: 'grouping'
  }

  function vorbisTags(comments) {
    const out = {}
    for (const c of comments) {
      const eq = c.indexOf(0x3d)  // '='
      if (eq < 0) continue
      const key = VORBIS_KEYS[latin1(c, 0, eq).toUpperCase()]
      if (!key) continue
      let val = ''
      try { val = cleanText(new TextDecoder('utf-8').decode(c.subarray(eq + 1))) } catch { val = latin1(c, eq + 1, c.length) }
      if (val && !out[key]) out[key] = val
    }
    return out
  }

  async function parseFlacTags(readAt) {
    const block = await flacBlock(readAt, 4)
    return block ? vorbisTags(vorbisComments(block.data)) : {}
  }

  // Yield comment lists from every Ogg page in the buffer.
  function oggCommentLists(buf) {
    const lists = []
    let pos = 0
    for (let tries = 0; tries < 64; tries++) {
      let i = -1
      for (let k = pos; k + 4 <= buf.length; k++) {
        if (buf[k] === 0x4f && buf[k + 1] === 0x67 &&
            buf[k + 2] === 0x67 && buf[k + 3] === 0x53) { i = k; break }
      }
      if (i < 0 || i + 27 > buf.length) break
      const nseg = buf[i + 26], p = i + 27
      if (p + nseg > buf.length) break
      let total = 0
      for (let k = 0; k < nseg; k++) total += buf[p + k]
      const packet = buf.subarray(p + nseg, Math.min(p + nseg + total, buf.length))
      const comments = commentsFromPacket(packet)
      if (comments.length) lists.push(comments)
      const next = p + nseg + total
      if (next <= i) break
      pos = next
    }
    return lists
  }

  function parseOggMetadata(buf) {
    for (const comments of oggCommentLists(buf)) {
      for (const c of comments) {
        const s = latin1(c, 0, c.length)
        if (s.slice(0, OGG_PREFIX.length).toUpperCase() === OGG_PREFIX) {
          try {
            const found = parseFlacPicture(fromBase64(s.slice(OGG_PREFIX.length)))
            if (found) return found
          } catch {}
        }
      }
    }
    return null
  }

  function parseOggTags(buf) {
    for (const comments of oggCommentLists(buf)) {
      const tags = vorbisTags(comments)
      if (tags.title || tags.artist) return tags
    }
    return {}
  }

  function fromBase64(s) {
    const bin = atob(s)
    const out = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
    return out
  }

  async function readRange(url, start, end) {
    if (end < start || end - start > MAX_TAG) return null
    const res = await fetch(url, {
      headers: { Range: `bytes=${start}-${end}` },
      cache: 'no-store'
    })
    if (res.status === 206) return new Uint8Array(await res.arrayBuffer())
    if (!res.ok || start !== 0 || !res.body) return null
    // Server ignored Range: keep only the requested prefix, then cancel the
    // stream so a whole 50 MB song is never downloaded for its cover.
    const want = end - start + 1
    const reader = res.body.getReader()
    const parts = []
    let got = 0
    while (got < want) {
      const { done, value } = await reader.read()
      if (done) break
      const take = Math.min(value.length, want - got)
      parts.push(value.subarray(0, take))
      got += take
    }
    try { await reader.cancel() } catch {}
    const out = new Uint8Array(got)
    let p = 0
    for (const part of parts) { out.set(part, p); p += part.length }
    return out.length ? out : null
  }

  // Fetch the tag prefix and return a lazy reader that extends it on demand.
  async function openAudio(url, headBytes) {
    let head = await readRange(url, 0, (headBytes || HEAD_BYTES) - 1)
    if (!head || head.length < 10) return null
    const readAt = async (off, len) => {
      if (len <= 0) return new Uint8Array(0)
      if (len > MAX_TAG) return null
      if (off + len <= head.length) return head.subarray(off, off + len)
      if (off < head.length) {
        // Extend the prefix we already have instead of downloading it twice.
        const more = await readRange(url, head.length, off + len - 1)
        if (!more) return null
        const merged = new Uint8Array(head.length + more.length)
        merged.set(head)
        merged.set(more, head.length)
        head = merged
        return head.subarray(off, Math.min(off + len, head.length))
      }
      return readRange(url, off, off + len - 1)
    }
    return { head, readAt }
  }

  async function extractCoverUrl(music) {
    const opened = await openAudio('./m/' + encodeURIComponent(music))
    if (!opened) return null
    const { head, readAt } = opened
    let found = null
    if (starts(head, 0, 'ID3')) {
      const size = synchsafe(head, 6)
      if (size > 0 && size <= MAX_TAG) {
        const tag = await readAt(0, 10 + size)
        found = tag ? parseId3Tag(tag) : null
      }
    } else if (starts(head, 0, 'fLaC')) {
      found = await parseFlacMetadata(readAt)
    } else if (starts(head, 0, 'OggS')) {
      const buf = head.length >= OGG_BYTES ? head : await readAt(0, OGG_BYTES)
      found = buf ? parseOggMetadata(buf) : null
    }
    if (!found) return null
    return URL.createObjectURL(new Blob([found.data], { type: found.mime }))
  }

  // Read all text tags from the audio file; empty object when unavailable.
  async function extractTags(music) {
    try {
      const opened = await openAudio('./m/' + encodeURIComponent(music))
      if (!opened) return {}
      const { head, readAt } = opened
      let tags = {}
      if (starts(head, 0, 'ID3')) {
        const size = synchsafe(head, 6)
        if (size > 0 && size <= MAX_TAG) {
          const tag = await readAt(0, 10 + size)
          tags = tag ? parseId3TextTag(tag) : {}
        }
      } else if (starts(head, 0, 'fLaC')) {
        tags = await parseFlacTags(readAt)
      } else if (starts(head, 0, 'OggS')) {
        const buf = head.length >= OGG_BYTES ? head : await readAt(0, OGG_BYTES)
        tags = buf ? parseOggTags(buf) : {}
      }
      return tags
    } catch {
      return {}
    }
  }

  const api = {
    extractCoverUrl,
    extractTags,
    // Pure parsers, also used by build-time / offline verification.
    parseId3Tag, parseId3TextTag, parseFlacPicture, parseFlacMetadata,
    parseFlacTags, parseOggMetadata, parseOggTags, vorbisComments, vorbisTags,
    imageMime
  }
  root.EmbeddedCover = api
  if (typeof module !== 'undefined' && module.exports) module.exports = api
})(typeof window !== 'undefined' ? window : globalThis)
