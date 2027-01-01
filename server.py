"""Single-file Linux/Windows lyrics bridge. Python 3.10+.
Linux: pip install aiohttp dbus-next
Windows: pip install aiohttp winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Media.Control
Run this before overlay.py. Stop the old Rust backend first (it owns port 23560).
"""
import asyncio
import base64
import colorsys
import hashlib
import io
import json
import re
import signal
import sys
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse, unquote, quote, urlencode
from datetime import datetime, timezone
import aiohttp
from aiohttp import web

PREFIX = 'org.mpris.MediaPlayer2.'
ROOT = PREFIX[:-1]
IFACE = ROOT + '.Player'
PATH = '/org/mpris/MediaPlayer2'

MAX_ART_BYTES = 4 * 1024 * 1024

class Linux:
    def __init__(self):
        self.http = None
        self._art_cache = OrderedDict()
        self._art_miss = {}
    async def start(self):
        from dbus_next.aio import MessageBus
        self.bus = await MessageBus().connect()
        self.dbus = self.bus.get_proxy_object('org.freedesktop.DBus', '/org/freedesktop/DBus', await self.bus.introspect('org.freedesktop.DBus', '/org/freedesktop/DBus')).get_interface('org.freedesktop.DBus')
    async def call(self, name, interface, member, signature='', body=None):
        from dbus_next import Message, MessageType
        r = await self.bus.call(Message(destination=name, path=PATH, interface=interface, member=member, signature=signature, body=body or []))
        if r.message_type == MessageType.ERROR:
            raise RuntimeError(str(r.body))
        return r.body
    async def _read_art(self, art_url):
        if not art_url or not isinstance(art_url, str):
            return (None, None, None, [])
        if art_url in self._art_cache:
            self._art_cache.move_to_end(art_url)
            return self._art_cache[art_url]
        last_fail = self._art_miss.get(art_url)
        if last_fail is not None and (time.monotonic() - last_fail) < 15.0:
            return (None, None, None, [])
        raw = None
        try:
            u = urlparse(art_url)
            if u.scheme == 'file':
                fp = Path(unquote(u.path))
                def _load_local():
                    if fp.is_file() and 0 < fp.stat().st_size <= MAX_ART_BYTES:
                        return fp.read_bytes()
                    return None
                raw = await asyncio.to_thread(_load_local)
            elif u.scheme in ('http', 'https') and self.http is not None:
                async with self.http.get(art_url, timeout=aiohttp.ClientTimeout(total=2.5)) as r:
                    if r.status == 200:
                        data = await r.content.read(MAX_ART_BYTES + 1)
                        if 0 < len(data) <= MAX_ART_BYTES:
                            raw = data
            elif u.scheme == 'data' and ';base64,' in art_url:
                b64_part = art_url.split(';base64,', 1)[1]
                data = base64_decode(b64_part)
                if data and len(data) <= MAX_ART_BYTES:
                    raw = data
        except Exception:
            raw = None
        if not raw:
            self._art_miss[art_url] = time.monotonic()
            if len(self._art_miss) > 64:
                self._art_miss.clear()
            return (None, None, None, [])
        result = await asyncio.to_thread(_extract_art_and_accent, raw)
        if result[0] is not None:
            self._art_miss.pop(art_url, None)
            self._art_cache[art_url] = result
            self._art_cache.move_to_end(art_url)
            while len(self._art_cache) > 32:
                self._art_cache.popitem(last=False)
        else:
            self._art_miss[art_url] = time.monotonic()
        return result
    async def player(self, name):
        async def props(interface):
            return {k:v.value for k,v in (await self.call(name,'org.freedesktop.DBus.Properties','GetAll','s',[interface]))[0].items()}
        p, root = await asyncio.gather(props(IFACE), props(ROOT))
        m = {k:v.value for k,v in p.get('Metadata',{}).items() if v.value is not None}
        artists = m.get('xesam:artist',[])
        title = m.get('xesam:title','') or ''
        artist = artists if isinstance(artists,str) else ', '.join(artists or [])
        art_url = m.get('mpris:artUrl','') or ''
        art_hash, cover_b64, accent_rgb, palette_rgb = (None, None, None, [])
        if art_url and (title or artist):
            art_hash, cover_b64, accent_rgb, palette_rgb = await self._read_art(art_url)
        return dict(bus_name=name, identity=root.get('Identity',name) or name, title=title, artist=artist, album=m.get('xesam:album','') or '', duration=int(m.get('mpris:length',0) or 0), position=int(p.get('Position',0) or 0), status=str(p.get('PlaybackStatus','Stopped') or 'Stopped').lower(), url=m.get('xesam:url','') or '', track_id=str(m.get('mpris:trackid','') or ''), art_hash=art_hash, cover_b64=cover_b64, accent_rgb=accent_rgb, palette_rgb=palette_rgb)
    async def snapshot(self):
        names = await self.dbus.call_list_names()
        results = await asyncio.gather(*(asyncio.wait_for(self.player(n),2) for n in names if n.startswith(PREFIX)),return_exceptions=True)
        return [p for p in results if isinstance(p,dict)]
    async def control(self,p,action):
        methods={'play':'Play','pause':'Pause','play_pause':'PlayPause','stop':'Stop','next':'Next','previous':'Previous','raise':'Raise','quit':'Quit'}
        if action not in methods:return False
        await self.call(p['bus_name'], ROOT if action in ('raise','quit') else IFACE, methods[action]); return True

def _extract_art_and_accent(raw_bytes):
    """Downscale cover art to 112x112 JPEG + extract a tasteful vibrant accent RGB."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(raw_bytes)).convert('RGB')
        # Center-crop to square so album/video thumbs look crisp in a square frame
        w, h = img.size
        if w != h and min(w, h) > 0:
            side = min(w, h)
            left, top = (w - side) // 2, (h - side) // 2
            img = img.crop((left, top, left + side, top + side))
        # Extract dominant vibrant hue from a tiny 24x24 sample
        small = img.resize((24, 24), Image.Resampling.BILINEAR)
        bins = {}
        r_sum = g_sum = b_sum = total_w = 0.0
        pixels = small.get_flattened_data() if hasattr(small, 'get_flattened_data') else small.getdata()
        for r, g, b in pixels:
            hh, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            if v < 0.12:
                continue
            r_sum += r; g_sum += g; b_sum += b; total_w += 1.0
            # Favor rich saturated mid-bright colors over washed grays/black
            weight = (s ** 1.6) * (0.25 + 0.75 * v)
            if weight > 0.08:
                bucket = int(hh * 18) % 18
                acc = bins.get(bucket)
                if acc is None:
                    bins[bucket] = [weight, r * weight, g * weight, b * weight]
                else:
                    acc[0] += weight; acc[1] += r * weight; acc[2] += g * weight; acc[3] += b * weight
        palette = []
        if bins:
            sorted_bins = sorted(bins.items(), key=lambda kv: -kv[1][0])
            chosen_buckets = []
            for bucket, acc in sorted_bins:
                # Prefer distinct hues around the wheel for a rich multi-tone mesh
                if chosen_buckets and any(min(abs(bucket - cb), 18 - abs(bucket - cb)) < 2 for cb in chosen_buckets):
                    continue
                wt, rr, gg, bb = acc
                ar, ag, ab = rr / wt, gg / wt, bb / wt
                hh, s, v = colorsys.rgb_to_hsv(ar / 255.0, ag / 255.0, ab / 255.0)
                s = min(0.78, max(0.38, s))
                v = min(0.98, max(0.78, v))
                rr2, gg2, bb2 = colorsys.hsv_to_rgb(hh, s, v)
                palette.append([int(round(rr2 * 255)), int(round(gg2 * 255)), int(round(bb2 * 255))])
                chosen_buckets.append(bucket)
                if len(palette) >= 3:
                    break
            accent = palette[0]
        elif total_w > 0:
            ar, ag, ab = r_sum / total_w, g_sum / total_w, b_sum / total_w
            hh, s, v = colorsys.rgb_to_hsv(ar / 255.0, ag / 255.0, ab / 255.0)
            s = min(0.35, s)
            v = max(0.82, min(0.96, v))
            rr2, gg2, bb2 = colorsys.hsv_to_rgb(hh, s, v)
            accent = [int(round(rr2 * 255)), int(round(gg2 * 255)), int(round(bb2 * 255))]
            palette = [accent]
        else:
            accent = None
        thumb = img.resize((112, 112), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format='JPEG', quality=88)
        b64 = base64.b64encode(buf.getvalue()).decode('ascii')
        art_hash = hashlib.sha1(buf.getvalue()).hexdigest()[:12]
        return art_hash, b64, accent, palette
    except Exception:
        return None, None, None, []


class Windows:
    def __init__(self):
        self._art_cache = OrderedDict()

    async def start(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager
        self.manager=await GlobalSystemMediaTransportControlsSessionManager.request_async()

    async def _read_art(self, media_props, key):
        if key in self._art_cache:
            self._art_cache.move_to_end(key)
            return self._art_cache[key]
        result = (None, None, None, [])
        thumb = getattr(media_props, 'thumbnail', None)
        if thumb is not None:
            stream = None
            try:
                from winrt.windows.storage.streams import Buffer
                stream = await asyncio.wait_for(thumb.open_read_async(), 1.5)
                size = int(stream.size)
                if 0 < size <= 4 * 1024 * 1024:
                    buf = Buffer(size)
                    res = await asyncio.wait_for(stream.read_async(buf, size, 0), 1.5)
                    raw = bytes(memoryview(res))
                    if raw:
                        result = await asyncio.to_thread(_extract_art_and_accent, raw)
            except Exception:
                result = (None, None, None, [])
            finally:
                if stream is not None:
                    try: stream.close()
                    except Exception: pass
        # Only cache non-empty results permanently; allow retry if thumbnail loaded late
        if result[0] is not None:
            self._art_cache[key] = result
            self._art_cache.move_to_end(key)
            while len(self._art_cache) > 32:
                self._art_cache.popitem(last=False)
        return result

    async def player(self,s):
        m=await s.try_get_media_properties_async(); t=s.get_timeline_properties(); info=s.get_playback_info()
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status
        status='playing' if info.playback_status==Status.PLAYING else 'paused' if info.playback_status==Status.PAUSED else 'stopped'
        pos=(t.position-t.start_time).total_seconds()
        if status=='playing':
            updated=t.last_updated_time
            if updated.tzinfo is None: updated=updated.replace(tzinfo=timezone.utc)
            pos+=max(0,(datetime.now(timezone.utc)-updated).total_seconds())*(info.playback_rate or 1)
        name=s.source_app_user_model_id or ''
        identity='lx-music-desktop' if 'lx-music' in name.lower() else (name or 'unknown')
        title=m.title or ''; artist=m.artist or ''; album=m.album_title or ''
        art_hash, cover_b64, accent_rgb, palette_rgb = (None, None, None, [])
        if title or artist:
            art_hash, cover_b64, accent_rgb, palette_rgb = await self._read_art(m, (name, title, artist, album))
        return dict(bus_name=name,identity=identity,title=title,artist=artist,album=album,duration=int((t.end_time-t.start_time).total_seconds()*1e6),position=int(pos*1e6),status=status,url='',track_id='',session=s,art_hash=art_hash,cover_b64=cover_b64,accent_rgb=accent_rgb,palette_rgb=palette_rgb)
    async def snapshot(self):
        results=await asyncio.gather(*(asyncio.wait_for(self.player(s),2) for s in self.manager.get_sessions()),return_exceptions=True)
        return [p for p in results if isinstance(p,dict)]
    async def control(self,p,action):
        methods={'play':'try_play_async','pause':'try_pause_async','play_pause':'try_toggle_play_pause_async','stop':'try_stop_async','next':'try_skip_next_async','previous':'try_skip_previous_async'}
        return bool(await getattr(p['session'],methods[action])()) if action in methods else False

def stamp(s):
    a,b=s.split(':'); return int((int(a)*60+float(b))*1e6)

def _lrc_agent(body):
    b=body.strip()
    m=re.match(r'^(v\d+)\s*:\s*(.*)$',b,re.I)
    if m:return 'v2' if m.group(1).lower()=='v2' else 'v1'
    if re.search(r'\[\s*v2\s*\]',b,re.I):return 'v2'
    if re.search(r'\[\s*v1\s*\]',b,re.I):return 'v1'
    if re.search(r'\[\s*bg\s*:[^\]]*\]',b,re.I):return 'x-bg'
    if re.search(r'\[\s*[678]\s*\]',b):return 'x-bg'
    if re.search(r'\[\s*5\s*\]',b):return 'v2'
    if b.startswith('(') and b.endswith(')'):return 'x-bg'
    return None

def _lrc_strip_agent(body):
    b=body.strip()
    b=re.sub(r'^(v\d+)\s*:\s*','',b,flags=re.I)
    b=re.sub(r'\[\s*v2\s*\]','',b,flags=re.I).strip()
    b=re.sub(r'\[\s*v1\s*\]','',b,flags=re.I).strip()
    b=re.sub(r'\[\s*bg\s*:[^\]]*\]','',b,flags=re.I).strip()
    b=re.sub(r'\[\s*[678]\s*\]','',b).strip()
    b=re.sub(r'\[\s*5\s*\]','',b).strip()
    if b.startswith('(') and b.endswith(')'):b=b[1:-1].strip()
    return b.strip()

def _parse_ts_tag(value):
    m=re.fullmatch(r'(\d+):(\d+(?:\.\d+)?)',value.strip())
    if not m or float(m[2])>=60:return None
    return stamp(m[0])

def parse_lrc(text):
    lines=[]
    for raw in text.splitlines():
        rest=raw.strip(); tags=[]
        while rest.startswith('['):
            end=rest.find(']')
            if end==-1:break
            ts=_parse_ts_tag(rest[1:end])
            if ts is not None:tags.append(ts)
            rest=rest[end+1:]
        if not tags:continue
        body=rest.strip()
        agent=_lrc_agent(body)
        body=_lrc_strip_agent(body)
        matches=[m for m in re.finditer(r'<(\d+:\d+(?:\.\d+)?)>([^<]*)',body) if _parse_ts_tag(m[1]) is not None]
        words=[dict(start_us=stamp(m[1]),end_us=stamp(matches[i+1][1]) if i+1<len(matches) else stamp(m[1])+300_000,text=m[2]) for i,m in enumerate(matches) if m[2]] if len(matches)>=2 else []
        lyric=re.sub(r'<\d+:\d+(?:\.\d+)?>','',body).strip()
        for ts in tags:lines.append((ts,lyric,words,agent))
    lines.sort(key=lambda x:x[0]); return lines

SECOND_WINDOW_US=350_000

def _split_streams(lines):
    """Partition parsed lines into (main, second) streams.

    Protocol (mirrors the Rust backend's current_line/next_line over the
    main stream, plus this build's second_lyric extension):
    - 'x-bg' lines are always second-stream (background vocals; parsers
      emit them at their main line's timestamp).
    - 'v2' lines are second-stream only when a main-agent (None/'v1')
      line starts within SECOND_WINDOW_US -- i.e. truly concurrent.
      A 'v2' line with no concurrent partner is an alternating lead
      (duet), so it belongs to the main stream.
    - Untagged/'v1' lines are main-stream, except additional different
      texts at an exact timestamp already claimed by a main line: those
      are concurrent second lines (untagged backing lines in plain LRC).
    - Exact (timestamp, text) duplicates are dropped outright.
    The streams are disjoint, so a second line can never become
    current_lyric/next_lyric, and vice versa.
    """
    ordered=sorted((x for x in lines if x[1]),key=lambda x:x[0])
    agent_of=lambda x:x[3] if len(x)>=4 else None
    norm=lambda x:normalize_match_text(x[1])
    main_times=[x[0] for x in ordered if agent_of(x) in (None,'v1')]
    main=[]; second=[]; seen=set(); claimed=set()
    for x in ordered:
        key=(x[0],norm(x))
        if key in seen:continue
        seen.add(key); ag=agent_of(x)
        if ag=='x-bg':
            second.append(x)
        elif ag=='v2' and any(abs(x[0]-mt)<=SECOND_WINDOW_US for mt in main_times):
            second.append(x)
        elif x[0] in claimed:
            second.append(x)
        else:
            main.append(x); claimed.add(x[0])
    return main,second

def response_lyrics(lines,pos,title=None,artist=None):
    pos = pos or 0
    main,second_lines=_split_streams(lines)
    cur_idx=next((i for i in range(len(main)-1,-1,-1) if main[i][0]<=pos),None)
    current=main[cur_idx] if cur_idx is not None else None
    prev=main[cur_idx-1] if cur_idx is not None and cur_idx>0 else None
    if cur_idx is not None:
        nxt=main[cur_idx+1] if cur_idx+1<len(main) else None
    else:
        nxt=next((x for x in main if x[0]>pos),None)
    second=None
    if current:
        cur_norm=normalize_match_text(current[1])
        next_norm=normalize_match_text(nxt[1]) if nxt else None
        cands=[x for x in second_lines if abs(x[0]-current[0])<=SECOND_WINDOW_US
               and normalize_match_text(x[1]) not in (cur_norm,next_norm)]
        if cands:second=min(cands,key=lambda x:abs(x[0]-current[0]))
    out={'current_lyric':current[1] if current else None,
         'current_idx':cur_idx if cur_idx is not None else -1,
         'has_lyrics':bool(lines)}
    if title:out['title']=title
    if artist:out['artist']=artist
    if prev:out['prev_lyric']=prev[1]
    if current:
        out['current_start_us']=current[0]
        out['line_end_us']=nxt[0] if nxt else current[0]+4_000_000
        if current[2]:
            out['words']=current[2]
            out['current_end_est_us']=max(int(w.get('end_us') or current[0]) for w in current[2])
        else:
            out['current_end_est_us']=out['line_end_us']
    if second:
        out['second_lyric']=second[1]
        if second[2]:out['second_words']=second[2]
    if nxt:
        out.update(next_lyric=nxt[1],next_start_us=nxt[0])
        if nxt[2]:out['next_words']=nxt[2]
    # 5-line scroll-drum window: [slot -2, -1, 0, +1, +2]
    base_idx = cur_idx if cur_idx is not None else -1
    window = []
    for offset in (-2, -1, 0, 1, 2):
        idx = base_idx + offset
        if 0 <= idx < len(main):
            entry = main[idx]
            item = {'text': entry[1], 'start_us': entry[0]}
            if entry[2]:
                item['words'] = entry[2]
            window.append(item)
        else:
            window.append(None)
    out['lines_window'] = window
    return out

def normalize_match_text(text):
    out=[]; depth=0; pending=False
    for ch in text:
        if ch in '[(' '（' '【': depth+=1
        elif ch in '])' '）' '】': depth=max(0,depth-1)
        elif depth>0: continue
        elif ch.isspace(): pending=bool(out)
        else:
            if pending: out.append(' '); pending=False
            out.extend(ch.lower())
    return ''.join(out)

def _max(a,b): return a if a>b else b

def levenshtein_distance(a,b):
    a=list(a); b=list(b)
    if not a:return len(b)
    if not b:return len(a)
    prev=list(range(len(b)+1)); cur=[0]*(len(b)+1)
    for i,ac in enumerate(a):
        cur[0]=i+1
        for j,bc in enumerate(b):
            sub=prev[j]+(ac!=bc)
            cur[j+1]=min(sub,prev[j+1]+1,cur[j]+1)
        prev,cur=cur,prev
    return prev[len(b)]

def text_match_score(candidate,expected):
    c=normalize_match_text(candidate); e=normalize_match_text(expected)
    if not c or not e:return 0
    if c==e:return 100
    longest=max(len(c),len(e)); dist=levenshtein_distance(c,e)
    return int(((longest-dist)*100)/longest)

LRCLIB_ACCEPT_SCORE=65
LRCLIB_DURATION_CLOSE_SECS=3.0
LRCLIB_DURATION_HARD_TOLERANCE_SECS=90.0

def apply_duration_adjustment(score,diff):
    if diff>LRCLIB_DURATION_HARD_TOLERANCE_SECS:return 0
    if diff<=LRCLIB_DURATION_CLOSE_SECS:return min(100,score+10)
    if diff<=10.0:return max(0,score-10)
    if diff<=30.0:return max(0,score-20)
    return max(0,score-30)

def duration_delta_secs(candidate_secs,track_duration_us):
    if candidate_secs is None or track_duration_us<=0:return None
    td=track_duration_us/1e6
    return abs(candidate_secs-td)

def candidate_match_score(title,artist,album,duration_secs,track_info):
    t=title
    if t is None:return 0
    if version_mismatch(t,track_info['title']):return 0
    total=text_match_score(t,track_info['title'])*40; weight=40
    if artist:
        best=0
        for part in re.split(r'[,&;]', artist):
            for cand in track_info.get('artist','').split(', '):
                best=_max(best,text_match_score(part.strip(),cand))
        total+=best*40; weight+=40
    if album and track_info.get('album'):
        total+=text_match_score(album,track_info['album'])*20; weight+=20
    score=total//weight
    diff=duration_delta_secs(duration_secs,track_info.get('duration',0))
    if diff is not None:score=apply_duration_adjustment(score,diff)
    return score

def lrc_metadata(text):
    title=None; artist=None
    for line in text.splitlines():
        line=line.strip()
        if not line.startswith('['):continue
        inner=line[1:].split(']',1)[0] if ']' in line else ''
        if ':' not in inner:continue
        key,val=inner.split(':',1); val=val.strip()
        if not val:continue
        if key.lower()=='ti':title=val
        elif key.lower()=='ar':artist=val
    return title,artist

def strip_credit_lines(lines,track_info):
    CREDIT_PREFIXES=['lyrics by','composed by','produced by','arranged by','music by','written by','作词','作曲','编曲','制作人','混音','监制']
    title_line=None
    if track_info.get('artist'):
        title_line=normalize_match_text(f"{track_info['title']} - {track_info['artist'][0] if isinstance(track_info['artist'],list) else track_info['artist']}")
    kept=[]
    for i,line in enumerate(lines):
        t=line[1]; n=normalize_match_text(t)
        if any(n.startswith(p) for p in CREDIT_PREFIXES):continue
        if (i==0 or line[0]==0) and title_line==n:continue
        kept.append(line)
    return kept

def extract_qrc_body(text):
    idx=text.find('LyricContent="')
    if idx==-1:return text
    after=text[idx+len('LyricContent="'):]
    end=after.find('"')
    return after[:end] if end!=-1 else after

def parse_ms_pair(value):
    if ',' not in value:return None
    f,s=value.split(',',1)
    if not f or not s or not f.isdigit() or not s.isdigit():return None
    return int(f),int(s)

def parse_qrc(text,artists):
    body=extract_qrc_body(text)
    lines=[]
    current_singer=None; main_singer=None
    for raw in body.splitlines():
        raw=raw.strip()
        if not raw.startswith('['):continue
        inner=raw[1:].split(']',1)[0] if ']' in raw else ''
        if ',' not in inner:continue
        pair=parse_ms_pair(inner)
        if not pair:continue
        start_ms,dur_ms=pair; rest=raw.split(']',1)[1] if ']' in raw else ''
        segments=[]; cursor=rest
        while True:
            op=cursor.find('(')
            if op==-1:break
            cp=cursor[op:].find(')')
            if cp==-1:break
            pp=parse_ms_pair(cursor[op+1:op+cp])
            if not pp:break
            segments.append((cursor[:op],pp[0],pp[1]))
            cursor=cursor[op+cp+1:]
        if not segments:continue
        # Singer prefix: Name: at head of line, only when the name is a
        # credited artist (Rust parse_qrc parity); carries over to lines
        # without a prefix. Uncredited "Name:" text stays in the lyric.
        credited=[normalize_match_text(a) for a in artists]
        agent=None
        name=None; prefix=''; cut=None
        for idx2,(txt,_,_) in enumerate(segments):
            prefix+=txt
            trimmed=prefix.rstrip()
            for suf in ('：',':'):
                if trimmed.endswith(suf): name=trimmed[:-len(suf)]; break
            if name is None:
                if len(prefix)>64:break
                continue
            if normalize_match_text(name.strip()) in credited:
                cut=idx2+1
            else:
                name=None
            break
        if name is not None:
            if main_singer is None:main_singer=name
            current_singer=name
            if normalize_match_text(name)==normalize_match_text(main_singer):agent='v1'
            else:agent='v2'
            if cut is not None:segments=segments[cut:]
        elif current_singer is not None:
            agent='v1' if normalize_match_text(current_singer)==normalize_match_text(main_singer) else 'v2'
        if not segments:continue
        lyric=' '.join(''.join(s[0] for s in segments).split())
        if not lyric:continue
        line_end=start_ms+dur_ms
        words=[]
        for idx2,(txt,st,dur) in enumerate(segments):
            if not txt.strip():continue
            end=st+dur if dur>0 else (segments[idx2+1][1] if idx2+1<len(segments) else line_end)
            st_us=st*1000
            words.append(dict(start_us=st_us,end_us=end*1000,text=txt))
        lines.append((start_ms*1000,lyric,words,agent))
    lines.sort(key=lambda x:x[0])
    return lines

def find_attr(tag,name):
    for q in ('"',"'"):
        needle=f' {name}={q}'
        st=tag.find(needle)
        if st==-1:continue
        vs=st+len(needle); ve=tag.find(q,vs)
        if ve==-1:continue
        return tag[vs:ve]
    return None

def parse_ttml_time(value):
    value=value.strip()
    if value.endswith('s'):value=value[:-1]
    if ':' in value:
        total=0.0
        for part in value.split(':'):
            try:total=total*60+float(part)
            except ValueError:return None
        return int(total*1e6) if total>=0 and total==total else None
    try:
        secs=float(value)
        return int(secs*1e6) if secs>=0 and secs==secs else None
    except ValueError:return None

def decode_xml_entities(text):
    out=[]; rest=text
    entities={'amp':'&','lt':'<','gt':'>','quot':'"','apos':"'"}
    while True:
        st=rest.find('&')
        if st==-1:
            out.append(rest); break
        out.append(rest[:st])
        after=rest[st+1:]
        en=after.find(';')
        if en==-1:
            out.append(rest[st:]); break
        entity=after[:en]
        rep=entities.get(entity)
        if rep is None and entity.startswith('#x'):
            try: rep=chr(int(entity[2:],16))
            except ValueError: rep=None
        elif rep is None and entity.startswith('#'):
            try: rep=chr(int(entity[1:]))
            except ValueError: rep=None
        if rep is not None:
            out.append(rep)
        else:
            out.append('&'+entity+';')
        rest=after[en+1:]
    return ''.join(out)

def _ttml_line_words(inner,p_begin,p_end):
    raw=[]; words=[]; stack=[]; rest=inner; bg_text=''
    while rest:
        if rest[0]=='<':
            en=rest.find('>')
            if en==-1: break
            tag=rest[1:en]
            rest=rest[en+1:]
            if tag.startswith('/span'):
                if stack:
                    ctx=stack.pop()
                    txt=decode_xml_entities(ctx['text']).strip()
                    if not ctx['bg'] and not ctx['has_child']:
                        if txt:
                            pb=stack[-1]['begin'] if stack else None
                            pe=stack[-1]['end'] if stack else None
                            words.append(dict(start_us=ctx['begin'] if ctx['begin'] is not None else (pb if pb is not None else p_begin),
                                              end_us=ctx['end'] if ctx['end'] is not None else (pe if pe is not None else p_end),
                                              text=txt))
                    elif ctx['bg'] and txt and not ctx['has_child']:
                        if bg_text:bg_text+=' '
                        bg_text+=txt
            elif tag=='span' or tag.startswith('span ') or tag.startswith('\tspan'):
                if stack: stack[-1]['has_child']=True
                bg=any(c['bg'] for c in stack) or 'role="x-bg"' in tag or "role='x-bg'" in tag
                stack.append(dict(begin=find_attr(tag,'begin') and parse_ttml_time(find_attr(tag,'begin')),
                                  end=find_attr(tag,'end') and parse_ttml_time(find_attr(tag,'end')),
                                  bg=bg,text='',has_child=False))
            elif tag in ('br','br/'):
                raw.append(' ')
        else:
            nxt=rest.find('<')
            node=rest if nxt==-1 else rest[:nxt]
            if not any(c['bg'] for c in stack): raw.append(node)
            if stack: stack[-1]['text']+=node
            rest=rest[nxt:] if nxt!=-1 else ''
    lyric=decode_xml_entities(''.join(raw)).split()
    lyric=' '.join(lyric)
    return lyric,words,bg_text

def parse_ttml_lines(text):
    lines=[]; rest=text
    while True:
        st=rest.find('<p')
        if st==-1: break
        after=rest[st+2:]
        if not after: break
        fc=after[0]
        if not (fc.isspace() or fc in '>/',):
            rest=after; continue
        te=after.find('>')
        if te==-1: break
        opentag=after[:te]
        agent=find_attr(opentag,'ttm:agent')
        inner_start=st+2+te+1
        if inner_start>len(rest): break
        if opentag.rstrip().endswith('/'):
            rest=rest[inner_start:]; continue
        ce=rest[inner_start:].find('</p>')
        if ce==-1: break
        inner=rest[inner_start:inner_start+ce]
        rest=rest[inner_start+ce+4:]
        begin=find_attr(opentag,'begin')
        if not begin: continue
        bt=parse_ttml_time(begin)
        if bt is None: continue
        end=find_attr(opentag,'end')
        et=parse_ttml_time(end) if end else None
        lyric,words,bg=_ttml_line_words(inner,bt,et if et is not None else bt+4_000_000)
        if not lyric: continue
        a=agent or 'v1'
        if bg:
            lines.append((bt,bg,[], 'x-bg'))
        lines.append((bt,lyric,words,a))
    lines.sort(key=lambda x:x[0])
    return lines if lines else None

def base64_decode(input):
    import base64 as _b64
    s=''.join(input.split())
    if not s:return None
    s+='='*(-len(s)%4)
    try:return _b64.b64decode(s) or None
    except Exception:return None

def is_open_orpheus(bus_name,identity):
    return identity=='Open Orpheus' or bus_name in ('org.mpris.MediaPlayer2.open-orpheus','org.mpris.MediaPlayer2.io.github.yucling.open-orpheus')

def open_orpheus_song_id(track_id):
    prefix='/com/163/music/'
    if not track_id.startswith(prefix):return None
    id_=track_id[len(prefix):]
    return id_ if id_ and id_.isascii() and id_.isdigit() and any(c!='0' for c in id_) else None

VERSION_QUALIFIERS=['remix','radio edit','live','acoustic','instrumental','sped up','slowed','nightcore','karaoke']

def title_qualifier_segments(title):
    segs=[]; cur=''; depth=0
    for ch in title:
        if ch in '[(' '（' '【':
            depth+=1
            if depth==1: cur=''
        elif ch in '])' '）' '】':
            if depth==1 and cur.strip(): segs.append(cur.strip().lower())
            depth=max(0,depth-1)
        elif depth>0: cur+=ch
    if ' - ' in title:
        suf=title.rsplit(' - ',1)[1].strip().lower()
        if suf and len(suf)<=40: segs.append(suf)
    return segs

def phrase_in_words(words,phrase):
    needle=phrase.split()
    if not needle: return False
    return any(words[i:i+len(needle)]==needle for i in range(len(words)-len(needle)+1))

def is_remix_title(title):
    return bool(title and re.search(r'\b(?:re[\s-]?mix(?:ed|es|er)?|bootleg|mash[\s-]?up)\b',title,re.I))

def version_mismatch(candidate_title,expected_title):
    exp=title_qualifier_segments(expected_title)
    exp_words=[s.split() for s in exp]
    for seg in title_qualifier_segments(candidate_title):
        w=seg.split()
        for vq in VERSION_QUALIFIERS:
            if phrase_in_words(w,vq) and not any(phrase_in_words(ew,vq) for ew in exp_words):
                return True
    # A remix must not fall back to the original song's lyrics.
    if is_remix_title(expected_title) and not is_remix_title(candidate_title):
        return True
    return False

def strip_bracketed_title(title):
    out=[]; depth=0; pending=False
    for ch in title:
        if ch in '[(' '（' '【': depth+=1
        elif ch in '])' '）' '】': depth=max(0,depth-1)
        elif depth>0: continue
        elif ch.isspace(): pending=bool(out)
        else:
            if pending: out.append(' '); pending=False
            out.append(ch)
    return ''.join(out).strip()

# Upload/video tags seen in YouTube/MPRIS titles that aren't part of the song
# title. Only whole bracket blocks or trailing phrases made entirely of these
# words are removed; meaningful qualifiers like (Live), (Remix), (Acoustic),
# (feat. X) stay intact so version_mismatch can still do its job.
VIDEO_NOISE_WORDS={
    'official','oficial','officiel','offizielles','music','video','audio',
    'lyric','lyrics','letra','lirik','visualizer','visualiser','mv','m/v',
    'hd','hq','4k','8k','1080p','720p','480p','explicit','clean',
    'remaster','remastered','full','only','with','color','coded',
    'track','stream','clip','teaser','preview',
}
# Subset safe to strip as bare trailing words (without brackets or a dash),
# so real titles like "Video Games" or "Only" are never shortened.
VIDEO_TAIL_WORDS={
    'official','oficial','officiel','offizielles','music','video','audio',
    'lyric','lyrics','letra','lirik','visualizer','visualiser','mv','m/v',
    'hd','hq','4k','8k','1080p','720p','480p','explicit','clean',
    'remaster','remastered',
}
_BRACKETS={'[':']','(':')','{':'}','（':'）','【':'】'}

def _video_noise_words(text):
    return re.findall(r'[a-z0-9/]+',text.lower())

def _is_video_noise(text):
    words=_video_noise_words(text)
    return bool(words) and all(w in VIDEO_NOISE_WORDS or w.isdigit() for w in words)

def strip_video_noise(title):
    """Remove [Official Video], (Official Music Video), HD/4K, trailing video tags, etc."""
    if not title:return title or ''
    s=title; i=0; n=len(s); out=[]
    while i<n:
        ch=s[i]
        if ch in _BRACKETS:
            close=_BRACKETS[ch]; depth=1; j=i+1
            while j<n and depth:
                if s[j]==ch:depth+=1
                elif s[j]==close:depth-=1
                j+=1
            if depth==0 and _is_video_noise(s[i+1:j-1]):
                out.append(' '); i=j; continue
        out.append(ch); i+=1
    s=' '.join(''.join(out).split())
    while s:
        before=s
        # trailing #hashtag
        s=re.sub(r'\s+#\w+$','',s).strip()
        # trailing " - Official Video", " | Lyrics", " — HD", etc.
        tail_clipped=False
        for sep in reversed(list(re.finditer(r'\s+[-–—|:]\s+|\s*\|\s*',s))):
            if _is_video_noise(s[sep.end():]):
                s=s[:sep.start()].strip(); tail_clipped=True; break
        if not tail_clipped:
            # trailing bare noise words ("Official Video 4K", "Lyrics")
            words=s.split()
            k=len(words)
            while k>0:
                w=words[k-1].strip(',.;:!?').lower()
                if w in VIDEO_TAIL_WORDS or w.isdigit():k-=1
                else:break
            # only trim when at least one real noise word was found
            if k<len(words) and any(words[j].strip(',.;:!?').lower() in VIDEO_TAIL_WORDS for j in range(k,len(words))):
                s=' '.join(words[:k]).strip()
        s=s.strip(' -–—|:,')
        if s==before:break
    return s or title

def duration_delta_ms(duration_secs,track_duration_us):
    d=duration_delta_secs(duration_secs,track_duration_us)
    return int(d*1000) if d is not None else 2**63-1

def lyricsplus_lines(response):
    if not isinstance(response,dict):return None
    lines=[]
    for line in response.get('lyrics') or []:
        t=line.get('time')
        if t is None:continue
        syllabus=line.get('syllabus') or []
        text=line.get('text')
        has_bg=any(s.get('isBackground') and s.get('text','').strip() for s in syllabus)
        if has_bg:
            # The text field can include the background syllables inline;
            # rebuilding the main line from non-bg syllables keeps the
            # echo out of current_lyric (it belongs in second_lyric).
            lyric=''.join(s.get('text','') for s in syllabus if not s.get('isBackground'))
        elif isinstance(text,str) and text.strip():
            lyric=text.strip()
        else:
            lyric=''.join(s.get('text','') for s in syllabus if not s.get('isBackground'))
        lyric=' '.join(lyric.split())
        if not lyric:continue
        words=[]; bg_text=''
        for s in syllabus:
            if not s.get('text','').strip():continue
            st=s.get('time')
            if st is None:continue
            dur=s.get('duration') or 0
            if s.get('isBackground'):
                if bg_text:bg_text+=' '
                bg_text+=s['text']
            else:
                words.append(dict(start_us=st*1000,end_us=(st+dur)*1000,text=s['text']))
        lines.append((t*1000,lyric,words,None))
        if bg_text:
            lines.append((t*1000,bg_text,[], 'x-bg'))
    lines.sort(key=lambda x:x[0])
    return lines if lines else None

class Lyrics:
    def __init__(self,http):
        from collections import OrderedDict
        self.http=http; self.cache=OrderedDict(); self.tasks={}; self.lx={}
    async def get(self,url,params=None,headers=None):
        async with self.http.get(url,params=params,headers=headers,timeout=aiohttp.ClientTimeout(total=5)) as r:
            r.raise_for_status(); return await r.json(content_type=None)
    async def fetch(self,p,global_mode):
        if not global_mode:
            if is_open_orpheus(p.get('bus_name',''),p.get('identity','')):
                r=await self._fetch_open_orpheus(p)
                if r:return r
            elif 'yesplaymusic' in (p.get('bus_name','') or '').lower():
                r=await self._fetch_yesplaymusic(p)
                if r:return r
            if p.get('url','').startswith('file:'):
                try:
                    u=urlparse(p['url']); text=await asyncio.to_thread(Path(unquote(u.path)).with_suffix('.lrc').read_text,encoding='utf-8-sig')
                    lines=parse_lrc(text)
                    if lines:return lines,*lrc_metadata(text)
                except (OSError,ValueError):pass
        else:
            if not p.get('title') or not p.get('artist'):return [],None,None
            # If the title has video/upload tags, first look for lyrics made
            # specifically for that video release, then fall back to the
            # cleaned song title. Displayed player metadata stays untouched.
            clean=strip_video_noise(p['title'])
            if clean!=p['title']:
                video=await self._fetch_global(p,hard_s=1.5)
                if video and video[0]:return video
                p=dict(p,title=clean)
        return await self._fetch_global(p)
    def _word_usable(self,result,best_lines,p):
        if not result or not result[0]:return False
        lines=result[0]
        if not any(len(x[2])>1 for x in lines if len(x)>2):return False
        if len(lines)*10<best_lines*6:return False
        dur=p.get('duration',0)
        return dur<=0 or lines[-1][0]>=dur*0.75
    @staticmethod
    def _pick_best(results,p):
        present=[r for r in results if r and r[0] and not version_mismatch(r[1] or '',p['title'])]
        if not present:return [],None,None
        best_lines=max(len(r[0]) for r in present)
        for r in present:
            lines=r[0]
            if any(len(x[2])>1 for x in lines if len(x)>2) and len(lines)*10>=best_lines*6 and (p.get('duration',0)<=0 or lines[-1][0]>=p.get('duration',0)*0.75):
                return r
        return present[0]
    async def _fetch_global(self,p,hard_s=5.0):
        # Race every public source (Rust parity): 5s/provider hard cap,
        # 1.2s grace after a usable word-timed hit, 3s soft deadline once
        # only line results are in and no word-capable provider (idx 0..4)
        # is outstanding. Shorter hard_s is used for the video-title probe.
        sources=[
            self._fetch_lrcred,self._fetch_binilyrics,self._fetch_unison,
            self._fetch_lyricsplus,self._fetch_betterlyrics_qq,
            self._fetch_betterlyrics_kugou,self._fetch_kugou,self._fetch_lrclib,
        ]
        async def run(fn):
            try:return await asyncio.wait_for(fn(p,True),hard_s)
            except Exception:return None
        tasks={asyncio.create_task(run(fn)):i for i,fn in enumerate(sources)}
        results=[None]*len(sources); arrived=[False]*len(sources)
        started=time.monotonic(); hard=started+hard_s; grace=None
        soft=started+min(3.0,hard_s*0.6); grace_s=min(1.2,hard_s*0.24)
        try:
            while tasks:
                now=time.monotonic()
                if grace is not None:deadline=min(grace,hard)
                elif any(r and r[0] for r in results):
                    pending_word=any(not arrived[i] for i in range(5))
                    deadline=hard if pending_word else min(soft,hard)
                else:deadline=hard
                if now>=deadline:break
                done,_=await asyncio.wait(set(tasks),timeout=max(0,deadline-now),return_when=asyncio.FIRST_COMPLETED)
                if not done:break
                for t in done:
                    i=tasks.pop(t); arrived[i]=True; results[i]=t.result()
                    if grace is None:
                        present=[r for r in results if r and r[0]]
                        bl=max((len(r[0]) for r in present),default=0)
                        if any(self._word_usable(r,bl,p) for r in present):grace=time.monotonic()+grace_s
        finally:
            for t in tasks:t.cancel()
            if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        return self._pick_best(results,p)
    async def _fetch_netease(self,p,endpoint):
        id_=open_orpheus_song_id(p.get('track_id','') or '')
        if not id_:return None
        try:r=await self.get(endpoint,{'id':id_,'os':'pc','lv':'-1','kv':'-1','tv':'-1','yv':'-1','rv':'-1'})
        except Exception:return None
        if not isinstance(r,dict) or r.get('code')!=200:return None
        lyric=((r.get('lrc') or {}).get('lyric') or '')
        lines=parse_lrc(lyric) if lyric else []
        return (lines,None,None) if lines else None
    async def _fetch_open_orpheus(self,p):
        return await self._fetch_netease(p,'https://music.163.com/api/song/lyric')
    async def _fetch_yesplaymusic(self,p):
        try:
            player=await self.get('http://localhost:27232/player')
            cur=player.get('currentTrack') if isinstance(player,dict) else None
            if not cur or cur.get('name')!=p.get('title') or cur.get('id') is None:return None
            r=await self.get('http://localhost:27232/api/lyric',{'id':str(cur['id'])})
        except Exception:return None
        lyric=((r.get('lrc') or {}).get('lyric') if isinstance(r,dict) else None)
        lines=parse_lrc(lyric) if lyric else []
        return (lines,None,None) if lines else None

    def _lrclib_best(self,entries,p):
        if not isinstance(entries,list):return None
        track_info={'title':p['title'],'artist':p.get('artist',''),'album':p.get('album',''),'duration':p.get('duration',0)}
        best=None
        for res in entries:
            if not isinstance(res,dict) or not res.get('syncedLyrics') or not res.get('trackName'):continue
            score=candidate_match_score(res.get('trackName'),res.get('artistName'),res.get('albumName'),res.get('duration'),track_info)
            if score<LRCLIB_ACCEPT_SCORE:continue
            delta=duration_delta_ms(res.get('duration'),p.get('duration',0))
            cand=(score,-delta,parse_lrc(res['syncedLyrics']),res.get('trackName'),res.get('artistName'))
            if best is None or cand[:2]>best[:2]:best=cand
        return (best[2],best[3],best[4]) if best and best[2] else None
    async def _fetch_lrclib(self,p,global_mode):
        params={'track_name':p['title'],'artist_name':p['artist'],'album_name':p['album']}
        if p.get('duration',0)>0:
            try:
                r=await self.get('https://lrclib.net/api/get',{**params,'duration':round(p['duration']/1e6)})
                if isinstance(r,dict) and r.get('syncedLyrics') and not version_mismatch(r.get('trackName') or '',p['title']):
                    return parse_lrc(r['syncedLyrics']),r.get('trackName'),r.get('artistName')
            except Exception:pass
        try:
            search=await self.get('https://lrclib.net/api/search',params)
            found=self._lrclib_best(search,p)
            if found:return found
        except Exception:pass
        try:
            fuzzy=await self.get('https://lrclib.net/api/search',{'q':p['title']})
            return self._lrclib_best(fuzzy,p)
        except Exception:return None

    async def _fetch_lrcred(self,p,global_mode):
        artist=p.get('artist') or ''
        title=strip_bracketed_title(p['title'])
        q=' '.join(f'{title} {artist}'.split())
        try:
            r=await self.get('https://lrc.red/search.json',{'q':q},headers={'User-Agent':'lyrics-overlay/0.1'})
        except Exception:
            r=None
        if not isinstance(r,dict) or not r.get('hits'):return None
        seen=set(); cands=[]
        for hit in r['hits']:
            isrc=hit.get('isrc')
            if not isrc or isrc in seen:continue
            cleaned=isrc.replace('-','').upper()
            if len(cleaned)==12 and cleaned.isalnum():
                seen.add(isrc); cands.append((cleaned,hit.get('title'),hit.get('artist'),hit.get('album'),hit.get('duration')))
        if not cands:return None
        track_info={'title':p['title'],'artist':p.get('artist',''),'album':p.get('album',''),'duration':p.get('duration',0)}
        scored=[]
        for isrc,ht,ha,halbum,hdur in cands:
            score=candidate_match_score(ht,ha,halbum,hdur,track_info)
            if score>=LRCLIB_ACCEPT_SCORE:
                delta=duration_delta_ms(hdur,track_info.get('duration',0))
                scored.append((score,delta,isrc,ht,ha))
        scored.sort(key=lambda x:(-x[0],x[1]))
        for isrc,ht,ha,_ in scored[:3]:
            try:
                text=await self._get_text(f'https://lrc.red/s/{isrc}.ttml',{'User-Agent':'lyrics-overlay/0.1'})
            except Exception:continue
            lines=parse_ttml_lines(text) if text else None
            if lines:return lines,ht,ha
        return None

    async def _fetch_binilyrics(self,p,global_mode):
        params={'track':p['title'],'artist':(p.get('artist') or '').split(', ')[0] if p.get('artist') else ''}
        if p.get('album'):params['album']=p['album']
        if p.get('duration',0)>0:params['duration']=str(int(p['duration']/1e6))
        try:
            r=await self.get('https://lyrics-api.binimum.org/',params)
        except Exception:return None
        if not isinstance(r,dict) or not r.get('results'):return None
        timed=[h for h in r['results'] if (h.get('timing_type') is None or (h.get('timing_type') or '').lower() in ('word','line')) and h.get('lyrics_url','').startswith('https://')]
        if not timed:return None
        track_info={'title':p['title'],'artist':p.get('artist',''),'album':p.get('album',''),'duration':p.get('duration',0)}
        def score(h):
            return candidate_match_score(h.get('track_name'),h.get('artist_name'),h.get('album_name'),h.get('duration'),track_info)
        ranked=sorted(timed,key=lambda h:(-score(h),duration_delta_ms(h.get('duration'),track_info.get('duration',0))))
        if not ranked:return None
        hit=ranked[0]
        if score(hit)<LRCLIB_ACCEPT_SCORE:return None
        url=hit['lyrics_url']
        try:
            text=await self._get_text(url)
        except Exception:return None
        lines=parse_ttml_lines(text) if text else None
        if lines:return lines,hit.get('track_name'),hit.get('artist_name')
        return None

    async def _fetch_unison(self,p,global_mode):
        params={'song':p['title'],'artist':(p.get('artist') or '').split(', ')[0] if p.get('artist') else ''}
        if p.get('album'):params['album']=p['album']
        if p.get('duration',0)>0:params['duration']=str(int(p['duration']/1e6))
        try:
            r=await self.get('https://unison.betterlyrics.org/lyrics',params)
        except Exception:return None
        if not isinstance(r,dict) or not r.get('success') or not r.get('data'):return None
        d=r['data']
        if d.get('format')=='plain' or d.get('syncType')=='plain':return None
        track_info={'title':p['title'],'artist':p.get('artist',''),'album':p.get('album',''),'duration':p.get('duration',0)}
        if candidate_match_score(d.get('song'),d.get('artist'),d.get('album'),None,track_info)<LRCLIB_ACCEPT_SCORE:return None
        lyrics=d.get('lyrics')
        if not isinstance(lyrics,str):return None
        fmt=d.get('format')
        if fmt=='lrc':lines=parse_lrc(lyrics)
        elif fmt=='ttml':lines=parse_ttml_lines(lyrics)
        else:return None
        if lines:return lines,d.get('song'),d.get('artist')
        return None

    async def _fetch_lyricsplus(self,p,global_mode):
        params={'title':p['title'],'artist':(p.get('artist') or '').split(', ')[0] if p.get('artist') else ''}
        if p.get('album'):params['album']=p['album']
        if p.get('duration',0)>0:params['duration']=str(int(p['duration']/1e6))
        async def attempt(base):
            try:r=await self.get(f'{base}/v2/lyrics/get',params)
            except Exception:return None
            if not isinstance(r,dict):return None
            meta=r.get('metadata'); matched_title=matched_artist=None
            if meta:
                dur_s=None; td=meta.get('totalDuration')
                if td:
                    v=parse_ttml_time(td) if isinstance(td,str) else None
                    dur_s=(v/1e6) if v is not None else None
                    if dur_s is None:
                        try:dur_s=float(str(td).rstrip('s'))
                        except ValueError:pass
                track_info={'title':p['title'],'artist':p.get('artist',''),'album':p.get('album',''),'duration':p.get('duration',0)}
                if candidate_match_score(meta.get('title'),meta.get('artist'),meta.get('album'),dur_s,track_info)<LRCLIB_ACCEPT_SCORE:
                    return None
                matched_title,matched_artist=meta.get('title'),meta.get('artist')
            lines=lyricsplus_lines(r)
            return (lines,matched_title,matched_artist) if lines else None
        binimum,prjktla=await asyncio.gather(attempt('https://lyricsplus.binimum.org'),attempt('https://lyricsplus.prjktla.my.id'))
        return binimum or prjktla

    async def _fetch_betterlyrics_qq(self,p,global_mode):
        params={'s':p['title'],'a':(p.get('artist') or '').split(', ')[0] if p.get('artist') else ''}
        if p.get('album'):params['al']=p['album']
        if p.get('duration',0)>0:params['d']=str(int(p['duration']/1e6))
        try:
            r=await self.get('https://api.betterlyrics.org/qq/getLyrics',params)
        except Exception:return None
        if not isinstance(r,dict) or not r.get('lyrics'):return None
        body=extract_qrc_body(r['lyrics'])
        artists=p.get('artist')
        artists=artists if isinstance(artists,list) else ([artists] if artists else [])
        title,artist=lrc_metadata(body)
        track_info={'title':p['title'],'artist':p.get('artist',''),'album':p.get('album',''),'duration':p.get('duration',0)}
        if candidate_match_score(title,artist,None,None,track_info)<LRCLIB_ACCEPT_SCORE:return None
        lines=parse_qrc(body,artists)
        if not lines:return None
        if title and artist:
            card=normalize_match_text(f'{title} - {artist}')
            lines=[x for x in lines if normalize_match_text(x[1])!=card]
        lines=strip_credit_lines(lines,track_info)
        return (lines,title,artist) if lines else None

    async def _fetch_betterlyrics_kugou(self,p,global_mode):
        params={'s':p['title'],'a':(p.get('artist') or '').split(', ')[0] if p.get('artist') else ''}
        if p.get('album'):params['al']=p['album']
        if p.get('duration',0)>0:params['d']=str(int(p['duration']/1e6))
        try:
            r=await self.get('https://api.betterlyrics.org/kugou/getLyrics',params)
        except Exception:return None
        if not isinstance(r,dict) or not r.get('lyrics'):return None
        lines=parse_lrc(r['lyrics'])
        if not lines:return None
        title,artist=lrc_metadata(r['lyrics'])
        lines=strip_credit_lines(lines,{'title':p['title'],'artist':p.get('artist'),'album':p.get('album')})
        if not lines:return None
        return lines,title,artist

    async def _fetch_kugou(self,p,global_mode):
        artist=(p.get('artist') or '').split(', ')[0] if p.get('artist') else ''
        keyword=f'{p["title"]} {artist}'.strip()
        dur_ms=int(p['duration']/1000) if p.get('duration',0)>0 else 0
        params={'ver':'1','man':'yes','client':'pc','keyword':keyword}
        if dur_ms:params['duration']=str(dur_ms)
        try:
            r=await self.get('https://lyrics.kugou.com/search',params)
        except Exception:return None
        if not isinstance(r,dict):return None
        cands=r.get('candidates') or []
        if not cands:return None
        track_info={'title':p['title'],'artist':p.get('artist',''),'album':p.get('album',''),'duration':p.get('duration',0)}
        def kscore(c):
            dur=c.get('duration')
            dur_s=(dur/1000.0) if dur is not None else None
            return candidate_match_score(c.get('song'),c.get('singer'),None,dur_s,track_info)
        ranked=sorted(cands,key=lambda c:(-kscore(c),duration_delta_ms((c.get('duration')/1000.0) if c.get('duration') is not None else None,track_info.get('duration',0))))
        for c in ranked[:3]:
            cid=c.get('id')
            if isinstance(cid,dict):cid=cid.get('$numberLong') or cid.get('value') or str(cid)
            elif isinstance(cid,int):cid=str(cid)
            else:cid=str(cid)
            ak=c.get('accesskey') or ''
            try:
                rr=await self.get('https://lyrics.kugou.com/download',{'ver':'1','client':'pc','id':cid,'accesskey':ak,'fmt':'lrc','charset':'utf8'})
            except Exception:continue
            if not isinstance(rr,dict) or not rr.get('content'):continue
            raw=base64_decode(rr['content'])
            if not raw:continue
            try: text=raw.decode('utf-8')
            except Exception:continue
            lines=parse_lrc(text)
            if not lines:continue
            lines=strip_credit_lines(lines,{'title':p['title'],'artist':p.get('artist'),'album':p.get('album')})
            if lines:return lines,c.get('song'),c.get('singer')
        return None

    async def _get_text(self,url,headers=None):
        async with self.http.get(url,headers=headers,timeout=aiohttp.ClientTimeout(total=5)) as r:
            r.raise_for_status(); return await r.text()

    async def load(self,key,p,mode):
        try:
            self.cache[key]=(time.monotonic(),await self.fetch(p,mode))
            self.cache.move_to_end(key)
            while len(self.cache)>128:self.cache.pop(next(iter(self.cache)))
        finally:self.tasks.pop(key,None)
    def lookup(self,p,mode,pos):
        # Rust parity: global key is normalized title/artist only (album/duration/
        # track_id flap mid-track); hits never expire, misses retry after 30s.
        if mode:key=(True,normalize_match_text(strip_video_noise(p['title'])),normalize_match_text(p.get('artist') or ''),'','')
        else:key=(False,p.get('bus_name',''),p.get('track_id',''),p['title'],p['artist'],p['album'],p.get('duration',0),p.get('url',''))
        entry=self.cache.get(key)
        if entry:self.cache.move_to_end(key)
        lines=entry[1][0] if entry else None
        if lines:
            return response_lyrics(lines,pos,*entry[1][1:])
        if entry and time.monotonic()-entry[0]<30:
            return {'current_lyric':None,'has_lyrics':False}
        if key not in self.tasks and len(self.tasks)<16:
            self.tasks[key]=asyncio.create_task(self.load(key,p,mode))
        return {'current_lyric':None,'has_lyrics':False}
    async def lx_lookup(self,p,port,pos):
        if not isinstance(port,int) or isinstance(port,bool) or not 1<=port<=65535:return {'current_lyric':None,'has_lyrics':False}
        try:
            r=await self.get(f'http://127.0.0.1:{port}/status',{'filter':'name,lyricLineText,lyric'})
            if r.get('name')==p['title']:
                line=r.get('lyricLineText')
                if line:return {'current_lyric':line,'has_lyrics':True}
                lines=parse_lrc(r.get('lyric') or '')
                out=response_lyrics(lines,pos)
                out['has_lyrics']=bool(lines)
                return out
        except Exception:pass
        return {'current_lyric':None,'has_lyrics':False}

def select(players,requested,current):
    if requested:
        return next((p for p in players if p['bus_name']==requested or (requested in ('lx-music-desktop',PREFIX+'lx-music-desktop') and p['identity']=='lx-music-desktop') or (requested=='open-orpheus' and is_open_orpheus(p['bus_name'],p.get('identity','')))),None)
    old=next((p for p in players if p['bus_name']==current),None)
    return old if old and old['status']=='playing' else next((p for p in players if p['status']=='playing'),old or (players[0] if players else None))

def select_control(players,requested,last_polled):
    if requested:return select(players,requested,None)
    old=next((p for p in players if p['bus_name']==last_polled),None)
    return old if old else select(players,None,None)

async def main():
    backend=Windows() if sys.platform=='win32' else Linux() if sys.platform.startswith('linux') else None
    if backend is None:raise SystemExit('Only Linux and Windows are supported')
    stop=asyncio.Event(); loop=asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGINT,stop.set); loop.add_signal_handler(signal.SIGTERM,stop.set)
    except (NotImplementedError,RuntimeError):  # Windows: no add_signal_handler
        signal.signal(signal.SIGINT,lambda *_:loop.call_soon_threadsafe(stop.set))
        signal.signal(signal.SIGTERM,lambda *_:loop.call_soon_threadsafe(stop.set))
    await backend.start()
    async with aiohttp.ClientSession(headers={'User-Agent':'lyrics-overlay/0.1'}) as http:
        if hasattr(backend, 'http'):
            backend.http = http
        lyrics=Lyrics(http); last=None; counts={'poll':0,'control':0}; active_ws=set()
        async def handler(request):
            nonlocal last
            ws=web.WebSocketResponse(max_msg_size=65536); await ws.prepare(request); active_ws.add(ws)
            route=request.path.strip('/')
            if route=='healthcheck':await ws.send_json({'status':'ok'}); await ws.close(); active_ws.discard(ws); return ws
            if route not in counts:await ws.close(code=1008,message=b'Unknown endpoint'); active_ws.discard(ws); return ws
            if counts[route]>=16:await ws.close(code=1013,message=b'Too many connections'); active_ws.discard(ws); return ws
            counts[route]+=1; current=None; deadline=0
            try:
                async for msg in ws:
                    if msg.type not in (aiohttp.WSMsgType.TEXT,aiohttp.WSMsgType.BINARY):continue
                    await asyncio.sleep(max(0,deadline-time.monotonic()))
                    try:
                        req=json.loads(msg.data)
                        if not isinstance(req,dict):raise ValueError()
                    except (ValueError,UnicodeError):
                        await ws.send_json({'error':'Invalid JSON'}); deadline=time.monotonic()+1; continue
                    try:players=await backend.snapshot()
                    except Exception:players=[]
                    p=select(players,req.get('player'),current) if route=='poll' else select_control(players,req.get('player'),last)
                    if route=='control':
                        try:success=bool(p and await backend.control(p,req.get('action')))
                        except Exception:success=False
                        await ws.send_json({'success':success}); deadline=time.monotonic()+.1; continue
                    out=dict(playback_status='stopped',player=None,track=None,position_ms=0,lyrics=None,available_players=[x['bus_name'] for x in players])
                    if p:
                        current=last=p['bus_name']; pos=max(0,p['position']); pos=min(pos,p['duration']) if p['duration']>0 else pos
                        mode=req.get('globalMode',not bool(req.get('player')))
                        lr=await lyrics.lx_lookup(p,req.get('lxMusicPort',23330),pos) if not mode and p['identity']=='lx-music-desktop' else lyrics.lookup(p,mode,pos)
                        track_out={k:p[k] for k in ('title','artist','album','duration')}
                        if p.get('art_hash'):
                            track_out['art_hash']=p['art_hash']
                            if p.get('accent_rgb'):track_out['accent_rgb']=p['accent_rgb']
                            if p.get('palette_rgb'):track_out['palette_rgb']=p['palette_rgb']
                            if req.get('have_art')!=p['art_hash'] and p.get('cover_b64'):
                                track_out['cover_b64']=p['cover_b64']
                        out.update(playback_status=p['status'],player={k:p[k] for k in ('identity','bus_name')},track=track_out,position_ms=pos,lyrics=lr)
                    await ws.send_json(out); deadline=time.monotonic()+(.25 if out['playback_status']=='playing' else 1)
            finally:counts[route]-=1; active_ws.discard(ws)
            return ws
        app=web.Application(); app.router.add_get('/{path:.*}',handler)
        runner=web.AppRunner(app,shutdown_timeout=2); await runner.setup()
        try:
            await web.TCPSite(runner,'127.0.0.1',23560).start(); print('Listening on ws://127.0.0.1:23560',flush=True); await stop.wait()
        finally:
            # Close live sockets first: runner.cleanup() otherwise waits for
            # open poll connections (aiohttp's 60s default) before exiting.
            for ws in list(active_ws):
                try:await asyncio.wait_for(ws.close(),2)
                except Exception:pass
            try:await asyncio.wait_for(runner.cleanup(),5)
            except Exception:pass
            for task in list(lyrics.tasks.values()):task.cancel()
            await asyncio.gather(*list(lyrics.tasks.values()),return_exceptions=True)
            bus=getattr(backend,'bus',None)
            if bus is not None:
                try:await asyncio.wait_for(bus.disconnect(),2)
                except Exception:pass

if __name__=='__main__':
    try:asyncio.run(main())
    except KeyboardInterrupt:pass