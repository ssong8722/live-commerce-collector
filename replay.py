#!/usr/bin/env python3
"""재생 시험: 녹화 영상을 방송처럼 틀어 놓고 자동 수집을 처음부터 끝까지 돌려 본다.
설정은 비공개 저장소(live-commerce-archive)의 tools/replay/<이름>.json에서 받는다(공개 저장소에는 링크·상품명을 남기지 않는다).
  {"share": "<네이버 MYBOX 공유 링크>", "cards": "data/moru/20261223.json", "offset": 974}
  offset: 영상 0초가 방송 시작 뒤 몇 초인지. 카드는 cards 파일의 상품마다 vt(방송 경과 시각)에 띄운다.
사용: python replay.py <arc 폴더> <설정 이름> <출력 폴더>  → 출력 폴더에 index.html + v.mp4
"""
import json, subprocess, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

arc, name, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
cfg = json.loads((arc / "tools" / "replay" / f"{name}.json").read_text(encoding="utf-8"))
data = json.loads((arc / cfg["cards"]).read_text(encoding="utf-8"))
off = float(cfg.get("offset", 0))


def sec(vt):
    p = [int(x) for x in vt.split(":")]
    return p[-1] + p[-2] * 60 + (p[0] * 3600 if len(p) == 3 else 0)


# 카드 시간표(영상 초): 상품 줄이 여러 개면 그 상품 구간을 나눠 차례로 띄운다
items = data["items"]
cards = []
for k, it in enumerate(items):
    a = sec(it["vt"]) - off
    b = (sec(items[k + 1]["vt"]) - off) if k + 1 < len(items) else a + 180
    n = len(it["lines"])
    for j, l in enumerate(it["lines"]):
        cards.append({"t": a + (b - a) * j / n, "code": l.get("id", ""), "name": l["name"], "price": l.get("price", "")})
cards = [c for c in cards if c["t"] > -60]
print(f"카드 {len(cards)}개")

# MYBOX: 공유 페이지가 받아 오는 재생 주소(getstreamurl)를 잡아 영상 파일을 받는다
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome")
    pg = br.new_page()
    got = {}

    def on_resp(r):
        if "getstreamurl" in r.url:
            try:
                got["u"] = r.json()["result"]["streamingUrls"][0]["streamingUrl"]
            except Exception:  # noqa
                pass
    pg.on("response", on_resp)
    pg.goto(cfg["share"], wait_until="networkidle", timeout=90000)
    for _ in range(40):
        if "u" in got:
            break
        pg.wait_for_timeout(500)
    ck = "; ".join(f"{c['name']}={c['value']}" for c in pg.context.cookies())
    br.close()
if "u" not in got:
    sys.exit("영상 주소를 못 찾음")
t = time.time()
subprocess.run(["curl", "-fsS", "--retry", "3", "-o", str(out / "raw.mp4"), "-H", "Referer: https://mybox.naver.com/",
                "-H", f"Cookie: {ck}", "-A", "Mozilla/5.0 Chrome/130", got["u"]], check=True)
# 처음부터 바로 재생되게(파이썬 내장 서버는 이어받기를 못 함)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out / "raw.mp4"), "-c", "copy", "-movflags", "+faststart", str(out / "v.mp4")], check=True)
(out / "raw.mp4").unlink()
print(f"영상 받음 {int(time.time() - t)}초")

html = """<!doctype html><html><head><meta charset="utf-8"><title>replay</title></head>
<body style="margin:0;background:#000">
<video id="v" src="v.mp4" autoplay muted playsinline style="height:880px"></video>
<div id="c" class="zt3tmm5" style="position:absolute;left:12px;top:760px;background:#fff;padding:8px;width:380px;font:16px sans-serif"></div>
<div id="e" style="color:#fff"></div>
<script>
const C=%s, v=document.getElementById('v'), box=document.getElementById('c'); let cur=-1;
setInterval(()=>{const t=v.currentTime; let k=-1; for(let i=0;i<C.length;i++){if(C[i].t<=t)k=i;else break;}
 if(k!==cur){cur=k; if(k<0){box.style.display='none';return;} const c=C[k]; box.style.display='block';
  box.innerHTML=(c.code?'<span>'+c.code+'</span>':'')+'<span>'+c.name+'</span>'+(c.price?'<span>'+c.price+'</span><span>구매하기</span>':'');}},500);
v.addEventListener('ended',()=>{document.getElementById('e').textContent='라이브가 종료되었습니다';});
</script></body></html>""" % json.dumps(cards, ensure_ascii=False)
(out / "index.html").write_text(html, encoding="utf-8")
