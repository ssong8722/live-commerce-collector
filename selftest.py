#!/usr/bin/env python3
"""수집기 자체 시험(12-31: 고친 수집기가 시작하자마자 죽어 클릭메이트 수집을 놓쳤다 → 고칠 때마다 먼저 돌린다).
가짜 모루라이브 방송(시험 영상 + 30초마다 바뀌는 '시험 상품' 카드, 끝나면 종료 문구)을 띄우고 collect.py를 처음부터 끝까지 돌려
방송 열림 → 상품 기록 → 종료 감지 → 최종 저장까지 되는지, 오류(Traceback)가 없는지 본다. 상품명은 가짜라 공개 저장소에 남아도 된다.
사용: python selftest.py            (xvfb·ffmpeg·playwright 필요. GitHub에서는 .github/workflows/selftest.yml)
"""
import json, os, re, socket, subprocess, sys, tempfile, threading, time
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent
tmp = Path(tempfile.mkdtemp(prefix="selftest-"))
site, work = tmp / "site", tmp / "work"
site.mkdir()
LEN, N = 140, 4   # 영상 140초, 카드 4장(5초부터 30초 간격)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=480x854:rate=15:duration={LEN}",
                "-c:v", "libvpx-vp9", "-b:v", "300k", "-deadline", "realtime", "-cpu-used", "8", str(site / "v.webm")], check=True)
cards = [{"t": 5 + 30 * k, "code": str(9001 + k), "name": f"시험 상품 {k + 1}", "price": f"{(k + 1) * 1000:,}원"} for k in range(N)]
(site / "index.html").write_text("""<!doctype html><html><head><meta charset="utf-8"><title>시험 방송</title></head>
<body style="margin:0;background:#000"><video id="v" src="v.webm" autoplay muted playsinline style="height:880px"></video>
<div id="c" class="zt3tmm5" style="position:absolute;left:12px;top:760px;background:#fff;padding:8px;width:380px;font:16px sans-serif;display:none"></div>
<div id="e" style="color:#fff"></div><script>
const C=%s,v=document.getElementById('v'),box=document.getElementById('c');let cur=-1;
setInterval(()=>{const t=v.currentTime;let k=-1;for(let i=0;i<C.length;i++){if(C[i].t<=t)k=i;else break;}
 if(k!==cur){cur=k;if(k<0)return;const c=C[k];box.style.display='block';
  box.innerHTML='<span>'+c.code+'</span><span>'+c.name+'</span><span>'+c.price+'</span><span>구매하기</span>';}},500);
v.addEventListener('ended',()=>{document.getElementById('e').textContent='라이브가 종료되었습니다';});
</script></body></html>""" % json.dumps(cards, ensure_ascii=False), encoding="utf-8")

srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(site)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
# 스킬 기록 장치는 주소에 ccrazydeal이 있어야 모루 카드를 읽는다: 크롬이 이 이름을 127.0.0.1로 풀게 한다
host = "selftest.ccrazydeal.test"
env = dict(os.environ, URL=f"http://{host}:{port}/", PLATFORM="moru", PFNAME="모루라이브", HOST="시험", PUBLISH="false",
           PUBLISH_CMD="", MAX_MINUTES="6", WAIT_MINUTES="1", BSTART="", PUBLISH_EVERY="0", GH_TOKEN="", ARCHIVE_TOKEN="",
           CHROME_ARGS=f"--host-resolver-rules=MAP {host} 127.0.0.1")
cmd = [sys.executable, str(HERE / "collect.py"), str(work)]
if not os.environ.get("DISPLAY"):
    cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x900x24"] + cmd
t0 = time.time()
p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
log = p.stdout + p.stderr
print(log[-4000:])
bad = []
if p.returncode != 0: bad.append(f"종료 코드 {p.returncode}")
if "Traceback" in log: bad.append("파이썬 오류")
if "방송 열림" not in log: bad.append("방송을 못 엶")
m = re.search(r"최종 저장: 상품 (\d+)개", log)
if not m or int(m.group(1)) < N - 1: bad.append(f"상품 기록 부족({m.group(1) if m else 0}/{N})")
if "종료" not in log: bad.append("종료를 못 잡음")
rows = work / "rows.json"
if not rows.exists(): bad.append("rows.json 없음")
print(f"\n시험 {int(time.time() - t0)}초:", "통과" if not bad else "실패 - " + ", ".join(bad))
sys.exit(1 if bad else 0)
