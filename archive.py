"""Add broadcasts to the live-commerce-archive repo (the online DB behind the Vercel site).

usage: python3 archive.py <repo dir> <material dir> <플랫폼> [<YYYYMMDD>/<방송자> ...]
<material dir> holds <YYYYMMDD>/<방송자>/상품목록.csv, 이미지/... and optionally meta.json ({"bstart"}):
either sync.sh's /mnt/user-data/outputs/sync (the broadcast just collected) or an unpacked _book.zip
from book_pack.py (broadcasts already in a PC folder). Without meta.json the 방송 시작 time is read off
상품목록.html. The repo may be a sparse clone holding only data/ (images are then checked with git ls-tree).
With broadcasts named, only those are (re)written; otherwise every broadcast in <material dir>.
The repo is the source of truth: collecting on any PC adds to it, nothing is rebuilt from a PC folder.

Writes, per broadcast (<pf> = platform slug, <key> = YYYYMMDD, or YYYYMMDD-2.. for another broadcaster that day):
  data/<pf>/<key>.json   rows of the list: t, vt, real, note, lines[{id,name,price}], imgs[...], thumb
  data/<pf>/<key>.csv    상품목록.csv as collected (backup)
  img/<pf>/<key>/<NNN>-<k>.jpg   slide images, k=0 product image, 1.. captures (re-compressed, same size)
  img/<pf>/<key>/<NNN>-t.jpg     list thumbnail (160px wide)
and keeps data/index.json: {"platforms":[{"slug","name","shows":[{key,date,host,label,tab,bstart,span,count}]}]},
shows newest first. A broadcast already in the index keeps its key.
"""
import csv, io, json, os, re, subprocess, sys
from PIL import Image

repo, src, PF = sys.argv[1], sys.argv[2], sys.argv[3]
only = set(sys.argv[4:])
SLUG = {'모루라이브': 'moru', '클릭메이트': 'clickmate', '그립': 'grip'}
pf = SLUG.get(PF) or re.sub(r'[^a-z0-9]+', '-', PF.lower()).strip('-') or 'p' + PF.encode().hex()[:8]

idx_path = os.path.join(repo, 'data', 'index.json')
index = json.load(open(idx_path, encoding='utf-8')) if os.path.isfile(idx_path) else {'platforms': []}
plat = next((p for p in index['platforms'] if p['slug'] == pf), None)
if not plat:
    plat = {'slug': pf, 'name': PF, 'shows': []}
    index['platforms'].append(plat)


def save_jpg(src_path, dst, width=None, q=75):
    with Image.open(src_path) as im:
        im = im.convert('RGB')
        if width and im.width > width:
            im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        im.save(dst, 'JPEG', quality=q, optimize=True, progressive=True)


added = []
for date in sorted(d for d in os.listdir(src) if re.fullmatch(r'\d{8}', d)):
    for host in sorted(os.listdir(os.path.join(src, date))):
        d = os.path.join(src, date, host)
        c = os.path.join(d, '상품목록.csv')
        if not os.path.isfile(c) or (only and f'{date}/{host}' not in only):
            continue
        old = next((s for s in plat['shows'] if s['date'] == date and s['host'] == host), None)
        if old:
            key = old['key']
        else:
            used = {s['key'] for s in plat['shows']}
            key, n = date, 1
            while key in used:
                n += 1
                key = f'{date}-{n}'
        meta = json.load(open(os.path.join(d, 'meta.json'), encoding='utf-8')) if os.path.isfile(os.path.join(d, 'meta.json')) else {}
        if 'bstart' not in meta and os.path.isfile(os.path.join(d, '상품목록.html')):
            m = re.search(r'방송 시작 (\d\d:\d\d:\d\d)', open(os.path.join(d, '상품목록.html'), encoding='utf-8', errors='ignore').read(400000))
            meta['bstart'] = m.group(1) if m else ''
        base = f'img/{pf}/{key}'
        try:   # images already committed (a sparse clone has no img/ on disk)
            have = set(subprocess.run(['git', '-C', repo, 'ls-tree', '-r', '--name-only', 'HEAD', base + '/'],
                                      capture_output=True, text=True).stdout.split())
        except OSError:
            have = set()
        on = lambda rel: rel in have or os.path.isfile(os.path.join(repo, rel))
        items = []
        for r in csv.DictReader(open(c, encoding='utf-8-sig')):
            ids = (r.get('ID') or '-').split(' / ')
            names = (r.get('상품명') or '').split(' / ')
            prices = (r.get('가격') or '').split(' / ')
            if len(names) != len(ids):
                ids, names = [' / '.join(ids)], [r.get('상품명') or '']
            if len(prices) != len(names):
                prices = [r.get('가격') or ''] + [''] * (len(names) - 1)
            vt = (r.get('영상 시간') or '').strip()
            vt = re.sub(r'^0:0?', '', vt) if vt.count(':') == 2 else vt
            no = (r.get('번호') or str(len(items) + 1)).strip()
            nn = f'{int(no):03d}' if no.isdigit() else no
            main = (r.get('상품 이미지') or '').strip()
            pics = ([main] if main else []) + [x.strip() for x in (r.get('방송 캡처') or '').split(' | ') if x.strip()]
            imgs, thumb = [], ''
            for k, p in enumerate(pics):
                sp = os.path.join(d, p)
                rel = f'{base}/{nn}-{k}.jpg'
                if os.path.isfile(sp):
                    save_jpg(sp, os.path.join(repo, rel))
                    if k == 0:
                        thumb = f'{base}/{nn}-t.jpg'
                        save_jpg(sp, os.path.join(repo, thumb), width=160, q=70)
                elif not on(rel):
                    continue                      # picture neither here nor already in the repo
                elif k == 0 and on(f'{base}/{nn}-t.jpg'):
                    thumb = f'{base}/{nn}-t.jpg'
                imgs.append(rel)
            items.append({'t': r.get('소개 시각', ''), 'vt': vt, 'real': r.get('실제 상품명', ''), 'note': r.get('비고', ''),
                          'lines': [{'id': a.strip() if a.strip().isdigit() else '', 'name': b,
                                     'price': '' if p.strip() in ('', '가격 없음') else p.strip()} for a, b, p in zip(ids, names, prices)],
                          'imgs': imgs, 'thumb': thumb})
        times = [x['t'] for x in items if x['t']]
        show = {'key': key, 'date': date, 'host': host, 'label': f'{int(date[4:6])}월 {int(date[6:])}일',
                'bstart': meta.get('bstart', ''), 'span': f'{times[0]} ~ {times[-1]}' if times else '', 'count': len(items)}
        os.makedirs(os.path.join(repo, 'data', pf), exist_ok=True)
        with open(os.path.join(repo, 'data', pf, f'{key}.json'), 'w', encoding='utf-8') as fp:
            json.dump({**show, 'platform': PF, 'items': items}, fp, ensure_ascii=False, separators=(',', ':'))
        with open(os.path.join(repo, 'data', pf, f'{key}.csv'), 'wb') as fp:
            fp.write(open(c, 'rb').read())
        plat['shows'] = [s for s in plat['shows'] if s['key'] != key] + [show]
        added.append(f'{key}({len(items)})')

plat['shows'].sort(key=lambda s: (s['date'], s['key']), reverse=True)
index['platforms'].sort(key=lambda p: p['name'])      # 가나다순 (사용자 지정): 그립, 모루라이브, 클릭메이트
per_date = {}
for s in plat['shows']:
    per_date.setdefault(s['date'], []).append(s)
for s in plat['shows']:
    s['tab'] = s['label'] + (f" {s['host']}" if len(per_date[s['date']]) > 1 else '')
os.makedirs(os.path.dirname(idx_path), exist_ok=True)
with open(idx_path, 'w', encoding='utf-8') as fp:
    json.dump(index, fp, ensure_ascii=False, indent=1)
print(pf, 'added', added, '| shows:', [s['key'] for s in plat['shows']])
