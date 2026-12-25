import re
import traceback
from pathlib import Path

OFFSET_RE = re.compile(r'^(\s*\[offset:)\s*([+-]?\d+)\s*(\]\s*)$')
TIME_RE = re.compile(r'\[(?:(\d{1,3}):)?(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]')

def read_text(path):
    data = path.read_bytes()
    if data.startswith(b'\xef\xbb\xbf'):
        return data.decode('utf-8-sig'), 'utf-8-sig'
    for enc in ('utf-8', 'gb18030', 'big5', 'cp950'):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            pass
    raise UnicodeDecodeError('lrc', data, 0, len(data), '无法用 utf-8/gb18030/big5/cp950 解码')

def fmt(ms_total, has_hour, frac_len):
    ms_total = max(ms_total, 0)
    ms = ms_total % 1000
    t = ms_total // 1000
    s, m, h = t % 60, (t // 60) % 60, t // 3600
    tail = f"{s:02d}.{str(ms).zfill(3)[:frac_len]}" if frac_len else f"{s:02d}"
    return f"[{h:02d}:{m:02d}:{tail}]" if has_hour else f"[{m:02d}:{tail}]"

def shift(mt, offset):
    h, mn, sec, frac = mt.groups()
    frac_ms = int((frac or '0').ljust(3, '0')[:3])
    total = ((int(h or 0) * 60 + int(mn)) * 60 + int(sec)) * 1000 + frac_ms + offset
    return fmt(total, h is not None, len(frac) if frac else 0)

def process(path):
    text, enc = read_text(path)
    lines = text.splitlines(keepends=True)

    offset = 0
    for line in lines:
        m = OFFSET_RE.match(line.rstrip('\r\n'))
        if m and int(m.group(2)) != 0:
            offset = int(m.group(2))
            break
    if offset == 0:
        return False

    out = []
    for line in lines:
        body = line.rstrip('\r\n')
        nl = line[len(body):]
        m = OFFSET_RE.match(body)
        if m:
            out.append(f"{m.group(1)}0{m.group(3)}" + nl)
        else:
            out.append(TIME_RE.sub(lambda t: shift(t, offset), body) + nl)

    path.write_bytes(''.join(out).encode(enc))
    return True

r_dir = Path(__file__).resolve().parent.parent / 'r'
changed = skipped = failed = 0

for p in r_dir.glob('*.lrc'):
    try:
        if process(p):
            changed += 1
        else:
            skipped += 1
    except Exception as e:
        failed += 1
        print(f"[失败] {p}")
        print(f"  原因: {type(e).__name__}: {e}")
        traceback.print_exc()

print(f"完成：修改 {changed}，跳过 {skipped}，失败 {failed}")