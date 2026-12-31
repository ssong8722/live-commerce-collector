"""AI 없이 라이브 커머스 방송을 수집한다 (GitHub Actions에서 실행).

- 정식 Google Chrome(화면 있는 모드, xvfb)으로 방송을 연다.
- 2초마다 영상 장면을 저장하고, 화면의 상품 카드(상품명·가격·번호)를 읽는다.
- 카드가 바뀌면 새 상품. 상품마다 가장 선명한 장면 3장을 자동으로 고른다.
- 결과를 archive.py가 읽는 형식(<날짜>/<방송자>/상품목록.csv, 이미지/, meta.json)으로 쓴다.

usage: python collect.py <작업 폴더>
env: PLATFORM(grip|moru|clickmate), URL(선택), MAX_MINUTES(기본 330),
     WAIT_MINUTES(방송 대기, 기본 30), HOST(목록에 쓸 방송자 이름, 기본 '미친특가'),
     PUBLISH_EVERY(분, 기본 30; 0이면 중간 저장 안 함), PUBLISH_CMD(중간·최종 저장 때 실행할 명령)
"""
from urllib.parse import urlparse
import base64, copy, csv, difflib, io, json, os, re, subprocess, sys, threading, time, datetime as dt
from pathlib import Path
from PIL import Image, ImageChops, ImageFilter, ImageStat
from playwright.sync_api import sync_playwright

KST = dt.timezone(dt.timedelta(hours=9))
WORK = Path(sys.argv[1] if len(sys.argv) > 1 else "work")
PF = os.environ.get("PLATFORM", "grip").strip()
PAGES = {
    "moru": "https://www.ccrazydeal.com/live",
    "grip": "https://www.grip.show/userId/y602zezy",
    "clickmate": "https://player.clickmate.kr/seller/203443",
}
NAMES = {"grip": "그립", "moru": "모루라이브", "clickmate": "클릭메이트"}
URL = os.environ.get("URL", "").strip() or PAGES[PF]
MAX_MIN = float(os.environ.get("MAX_MINUTES") or 330)
WAIT_MIN = float(os.environ.get("WAIT_MINUTES") or 30)
# 대기 시간까지 합친 전체 한도(분). GitHub 작업 한도(360분) 안에서 마무리·저장할 여유를 남긴다.
TOTAL_MIN = float(os.environ.get("TOTAL_MINUTES") or 340)
T_BEGIN = time.time()
HOST = os.environ.get("HOST", "").strip() or "미친특가"
# 방송 시작 시각(HH:MM, collect.html에서 넣음). 화면에 경과 타이머가 없는 클릭메이트·그립의 영상 시간 계산용(스킬과 같음).
# 타이머가 있는 모루라이브는 타이머 값이 이긴다. 수집을 시작한 시각을 방송 시작으로 쓰지 않는다.
BSTART = os.environ.get("BSTART", "").strip()
PUB_EVERY = float(os.environ.get("PUBLISH_EVERY") or 30)
PUB_CMD = os.environ.get("PUBLISH_CMD", "")
STEP = 2.0          # 장면 저장 간격(초)
PICK = 6            # 상품마다 후보 사진 수(방송 뒤 클로드가 잘못된 걸 지워 2~3장 남긴다)
PRE = 90            # 카드가 뜨기 전 몇 초까지 그 상품 장면으로 볼지
SPAN = 300          # 카드가 뜬 뒤 최대 몇 초까지 볼지

START = dt.datetime.now(KST)
DATE = START.strftime("%Y%m%d")
FR = WORK / "frames"
FR.mkdir(parents=True, exist_ok=True)
BK = WORK / "backup"          # 10초마다 작은 화면 백업(카드 기록이 실패해도 사진·시각을 찾을 수 있게, 12-29)
BK.mkdir(parents=True, exist_ok=True)
BK_EVERY = 10
os.environ.setdefault("BACKUP_DATE", DATE)
if os.environ.get("GITHUB_ENV"):
    with open(os.environ["GITHUB_ENV"], "a") as _f:
        _f.write(f"BACKUP_DATE={DATE}\n")   # 뒤 단계(화면 백업)가 같은 브랜치 이름을 쓰게


def log(*a):
    print(dt.datetime.now(KST).strftime("%H:%M:%S"), *a, flush=True)


# ---------- 페이지 안에서 쓰는 코드 ----------
JS_READ = r"""() => {
  const T = e => (e && e.innerText || e && e.textContent || '').trim();
  const PR = /^[\d,]+\s*원$/, PRS = /[\d,]+\s*원/;
  let out = [];
  // 그립
  for (const e of document.querySelectorAll('.content-now-product-card,.content-product-info')) {
    const name = T(e.querySelector('.name')), price = T(e.querySelector('.price'));
    if (name) out.push({name, price, code: T(e.querySelector('.leading-none'))});
  }
  if (out.length) return out;
  // 모루라이브: 스킬(watcher_start.js)과 같은 방식. 카드 상자(zt3tmm5)를 버튼 없이 바로 읽는다
  // (선물 0원 카드는 '구매하기' 버튼이 없어 버튼으로 찾으면 빠졌다)
  const mc = [...document.querySelectorAll('div[class*="zt3tmm5"]')].filter(e => e.getBoundingClientRect().height);
  if (mc.length === 1) {
    const t = [...mc[0].querySelectorAll('span')].map(s => s.textContent.trim()).filter(Boolean);
    const price = t.find(x => PR.test(x)) || '', code = t.find(x => /^\d{1,6}$/.test(x)) || '';
    const name = t.find(x => x !== price && x !== code) || '';
    if (name) return [{name, price: price.replace(/\s+/g, ''), code}];
  }
  // 모루라이브·클릭메이트 등: '구매하기'·'상품 보기' 버튼을 품은 카드 (채팅 영역은 뺀다)
  const btns = [...document.querySelectorAll('button,a,span,div')]
    .filter(b => /^(구매하기|상품 보기|상품보기|품절)$/.test((b.textContent||'').trim()))
    .filter(b => !b.closest('[role="log"],[aria-label*="채팅"]'));
  const seen = new Set();
  for (const b of btns) {
    // 모루라이브는 카드 전체가 zt3tmm5 상자. 그 밖은 버튼에서 올라가며 상품명 줄이 생기는 가장 가까운 상자
    let card = b.closest('div[class*="zt3tmm5"]'), e = b.parentElement;
    const isName = x => !PRS.test(x) && !/^\d{1,6}$/.test(x) && x.length > 1 &&
        !/^(구매하기|상품 보기|상품보기|품절|SOLD OUT|판매 ?예정|곧 ?판매)$/i.test(x);
    for (let i = 0; !card && i < 8 && e; i++, e = e.parentElement) {
      if (e.closest('[role="log"]')) break;
      const lines = T(e).split('\n').map(x => x.trim()).filter(Boolean);
      if (lines.length > 12) break;
      if (lines.some(isName)) card = e;
    }
    if (!card || seen.has(card) || !card.getBoundingClientRect().height) continue;
    seen.add(card);
    const lines = T(card).split('\n').map(x => x.trim()).filter(Boolean);
    const pl = lines.find(x => PR.test(x)) || (lines.find(x => PRS.test(x)) || '').match(PRS)?.[0] || '';
    const code = lines.find(x => /^\d{1,6}$/.test(x)) || '';
    const name = lines.find(x => x !== pl && x !== code && !PRS.test(x) &&
        !/^(구매하기|상품 보기|상품보기|품절|SOLD OUT|판매 ?예정|곧 ?판매)$/i.test(x) && x.length > 1) || '';
    if (name) out.push({name, price: pl.replace(/\s+/g, ''), code});
  }
  return out.slice(0, 1);
}"""

JS_STATE = r"""() => {
  const v = [...document.querySelectorAll('video')]
     .sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight)[0];
  const body = document.body ? document.body.innerText : '';
  const m = [...document.querySelectorAll('span,div,p,time')]
     .find(x => !x.children.length && /^\d{1,2}:\d{2}:\d{2}$/.test(x.textContent.trim()));
  return {video: !!v, t: v ? v.currentTime : -1, w: v ? v.videoWidth : 0,
          // 그립은 끝나면 '라이브 종료' 제목 + 다른 셀러 추천 영상이 재생돼 영상 멈춤으로는 못 잡는다(12-28: 01시 종료 뒤 3시간 더 돎)
          ended: /라이브가 종료|방송이 종료|종료된 (라이브|방송)|LIVE ENDED/.test(body)
             || [...document.querySelectorAll('div,span,p,h1,h2,h3')].some(e => !e.children.length && e.textContent.trim() === '라이브 종료'),
          timer: m ? m.textContent.trim() : '', title: document.title};
}"""

JS_GRAB = r"""() => {
  const v = [...document.querySelectorAll('video')]
     .sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight)[0];
  if (!v || !v.videoWidth) return null;
  try { const k = document.createElement('canvas'); k.width = 540;
        k.height = Math.round(540 * v.videoHeight / v.videoWidth);
        k.getContext('2d').drawImage(v, 0, 0, k.width, k.height);
        const d = k.toDataURL('image/jpeg', .85); return d.length > 3000 ? d : null; }
  catch (e) { return 'blocked'; }
}"""


def find_live(page):
    u = page.url
    if "clickmate.kr" in u and "/player/" not in u:
        links = page.eval_on_selector_all("a[href*='/player/']", "els=>els.map(e=>e.href)")
        if links:
            page.goto(links[0], wait_until="domcontentloaded")
    elif "grip.show" in u and "/content/" not in u:
        links = page.eval_on_selector_all("a[href*='/content/']", "els=>els.map(e=>e.href)")
        if links:
            page.goto(links[0], wait_until="domcontentloaded")
        else:
            # 라이브 영상 타일을 눌러 방송 화면으로. 가려져 있으면 강제로 누르고, 실패해도 다음 단계로 넘어간다
            for sel in ["video", "text=/LIVE/"]:
                el = page.query_selector(sel)
                if not el:
                    continue
                try:
                    el.click(timeout=5000, force=True)
                    page.wait_for_timeout(3000)
                    if "/content/" in page.url:
                        break
                except Exception as e:  # noqa
                    log("타일 누르기 실패", sel, str(e)[:80])
    page.wait_for_timeout(6000)


DBG_JS = r"""() => ({url: location.href, text: document.body.innerText.slice(0, 4000),
  leaves: [...document.querySelectorAll('body *')].filter(e => !e.children.length && e.getBoundingClientRect().height)
     .map(e => (e.textContent || '').trim()).filter(x => x && x.length < 60).slice(0, 300),
  clickable: [...document.querySelectorAll('a,button,[role=button]')].map(e => ({t: e.tagName,
     x: (e.innerText || e.getAttribute('aria-label') || '').trim().slice(0, 40), h: (e.getAttribute('href') || '').split('?')[0]}))
     .slice(0, 150),
  videos: [...document.querySelectorAll('video')].map(v => { const r = v.getBoundingClientRect();
     return {w: r.width, h: r.height, t: v.currentTime, p: !v.paused}; }),
  iframes: [...document.querySelectorAll('iframe')].map(f => (f.src || '').split('?')[0])})"""


def dump_debug(page, k):
    d = WORK / "debug"
    d.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(d / f"{k:02d}.png"))
        (d / f"{k:02d}.json").write_text(json.dumps(page.evaluate(DBG_JS), ensure_ascii=False, indent=1))
        log("카드 못 읽음: 화면 기록", k, page.url)
    except Exception as e:  # noqa
        log("화면 기록 실패", e)


def enter_live(page):
    """방송 화면(상품 카드가 있는 곳)으로 다시 들어가 본다: /player/ 링크 → 영상·LIVE 표시 클릭"""
    try:
        if "clickmate.kr" in page.url and "/player/" not in page.url:
            links = page.eval_on_selector_all("a[href*='/player/']", "els=>els.map(e=>e.href)")
            if links:
                page.goto(links[0], wait_until="domcontentloaded")
            else:
                for sel in ["text=/LIVE|라이브 ?보기|입장/i", "video"]:
                    el = page.query_selector(sel)
                    if el:
                        el.click(timeout=5000)
                        break
            page.wait_for_timeout(8000)
            page.evaluate("()=>document.querySelectorAll('video').forEach(v=>{v.muted=true;v.play().catch(()=>{})})")
            log("라이브 입장 다시 시도:", page.url)
    except Exception as e:  # noqa
        log("입장 시도 실패", e)


# ---------- 스킬 기록 장치(live-commerce-capture의 watcher_start.js 등)를 그대로 씀 ----------
SKILL_DIR = Path(os.environ.get("SKILL_DIR", "skill"))
SKILL_FILES = ["watcher_start.js", "watcher_tools.js"] + (["grip_panel.js"] if PF == "grip" else [])


def skill_ok():
    return all((SKILL_DIR / f).is_file() for f in SKILL_FILES)


def skill_inject(page):
    """방송 페이지에 스킬 기록 장치를 건다(새로고침되면 다시). 기록은 페이지 저장소에 남아 이어진다."""
    if page.evaluate("()=>!!(window.__g2&&(window.__g2.pscan||!%s))" % ("true" if PF == "grip" else "false")):
        return
    for f in SKILL_FILES:
        r = page.evaluate((SKILL_DIR / f).read_text(encoding="utf-8"))
        log("스킬 기록 장치", f, str(r)[:60].split(" ")[0])
    # 장면은 수집기가 따로 저장하니 페이지 저장소(IndexedDB)에는 쌓지 않는다
    page.evaluate("()=>{window.__g2.put=()=>{}}")


GRIP_OPEN_JS = """()=>{const G=window.__g2;if(G&&G.tabN&&G.tabN()!=null)return 'open';
  const b=[...document.querySelectorAll('button,a,div[role=button]')].find(e=>e.textContent.trim()==='상품 보기');
  if(!b)return 'nobtn';b.click();return 'clicked'}"""


def grip_panel_open(page):
    """그립 라이브: 스킬처럼 '상품 보기'로 판매상품 패널을 열어 둔다(닫히면 다시).
    12-28: Playwright 클릭이 화면 위 덮개에 막혀 조용히 실패하고 패널이 한 번도 안 열린 것으로 보여(상품 1개) 페이지 안에서 직접 누른다.
    반환: True면 패널이 열려 있음."""
    if PF != "grip":
        return True
    try:
        r = page.evaluate(GRIP_OPEN_JS)
        if r == "clicked":
            page.wait_for_timeout(1500)
            r = page.evaluate(GRIP_OPEN_JS)
        if r != "open":
            try:
                page.get_by_text("상품 보기", exact=True).first.click(timeout=3000, force=True)
                page.wait_for_timeout(1500)
                r = page.evaluate(GRIP_OPEN_JS)
            except Exception:  # noqa
                pass
        return r == "open"
    except Exception:  # noqa
        return False


def grip_fill_prices(page, rows):
    """그립: 가격 없는 카드는 판매상품 패널(이름·가격)로 채운다(스킬 '마감 대조'와 같은 자료)."""
    if PF != "grip" or not rows:
        return
    try:
        A = page.evaluate("async()=>{const G=window.__g2;if(!G||!G.pscan)return null;const A=await G.pscan();return A&&A.map(a=>[a.name,a.price])}")
    except Exception:  # noqa
        return
    if not A:
        return
    pm = {}
    for n, pr in A:
        pm.setdefault(re.sub(r"\s+", " ", n).strip(), pr.replace(" ", ""))
    k = 0
    for r in rows:
        for cd in r["cards"]:
            if not cd["price"]:
                pr = pm.get(re.sub(r"\s+", " ", cd["name"]).strip())
                if pr:
                    cd["price"], k = pr, k + 1
    if k:
        log("판매상품 목록으로 가격 채움:", k)


def skill_rows(page):
    """스킬 기록(카드가 바뀔 때마다 한 건)을 상품 줄로. 같은 상품 카드는 한 줄에 나란히(사용자 지정)."""
    ev = page.evaluate("""()=>window.__g2?window.__g2.log.map(e=>({ts:e.ts,vt:e.vt,
        items:(e.items||[]).map(i=>({name:i.name||'',price:(i.price||'').replace(/\\s+/g,''),code:i.code||i.badge||''}))})):null""")
    if ev is None:
        return None
    rows = []
    for e in ev:
        t = e["ts"] / 1000
        for c in e["items"]:
            if not c["name"] or re.search(r"합배송|합배창|추가 결제시 함께 담아", c["name"]):   # 합배송 카드는 상품이 아니다(스킬과 같게)
                continue
            c["ts"] = t
            last = rows[-1] if rows else None
            lc = last["cards"][-1] if last else None
            if lc and lc["name"] == c["name"] and c["price"] and lc["price"] and c["price"] != lc["price"]:
                last["cards"].append(dict(c))   # 같은 카드인데 가격이 바뀜(예: 9,900원 → 1,900원): 두 줄로 남긴다
            elif lc and lc["name"] == c["name"]:
                lc["price"] = c["price"] or lc["price"]
                lc["code"] = lc["code"] or c["code"]
            elif last and any(cd["name"] == c["name"] and cd["code"] == c["code"] for cd in last["cards"]):
                cd = next(cd for cd in last["cards"] if cd["name"] == c["name"] and cd["code"] == c["code"])
                cd["price"] = cd["price"] or c["price"]   # 같은 줄의 앞 카드가 번갈아 다시 뜸: 새 카드 줄을 만들지 않는다(PC 스킬과 같게)
            elif lc and c["code"] and c["code"] == lc["code"] and not lc["price"] and len(last["cards"]) > 1:
                lc.update(c)   # 가격 없이 잠깐 뜬 중간 카드가 같은 상품번호로 바로 바뀜: 중간 카드는 줄을 만들지 않는다(PC 스킬과 같게)
            elif lc and t - lc.get("ts", last["ts"]) < 900 and ((c["code"] and c["code"] == lc["code"]) or same_item(lc["name"], c["name"])) \
                    and not (c["price"] and c["price"] == lc["price"] and not (c["code"] and c["code"] == lc["code"])):
                # 묶음·가격만 바뀐 같은 상품 카드는 한 행. 이름이 다른데 가격이 같으면 맛·색·사이즈만 다른 다른 상품(바나나/요거트)
                last["cards"].append(dict(c))
            elif lc and globals().get("PF") != "grip" and t - lc.get("ts", last["ts"]) < 300 and not any(cd["price"] for cd in last["cards"]):
                # (그립 제외: 그립 화면 카드는 원래 가격이 없어 이 규칙이 상품 수십 개를 한 줄로 이었다, 12-28)
                last["cards"].append(dict(c))   # 가격도 못 띄우고 곧바로 넘어간 카드는 다음 카드와 한 줄(PC 스킬과 같게)
            elif (r0 := next((r for r in rows if t - r["ts"] < 3600 and any(
                    base(cd["name"]) == base(c["name"]) and not (c["price"] and c["price"] == cd["price"] and cd["name"] != c["name"])
                    for cd in r["cards"])), None)) and r0 is not last:
                # 한참 전에 나온 상품이 이름 끝만 바꿔 다시 뜸(기모타이즈 1,900원 → 0원): 그 행에 카드 추가(PC 스킬과 같게)
                if all((cd["name"], cd["price"]) != (c["name"], c["price"]) for cd in r0["cards"]):
                    r0["cards"].append(dict(c))
            elif any(cd["name"] == c["name"] for r in rows for cd in r["cards"]):
                # 지나간 카드가 다시 뜸(몇 시간 뒤라도): 새 줄 대신 처음 줄에, 가격이 다르면 카드 한 줄 추가(PC 스킬과 같게)
                r0 = next(r for r in rows if any(cd["name"] == c["name"] for cd in r["cards"]))
                if c["price"] and all(cd["price"] != c["price"] for cd in r0["cards"]):
                    r0["cards"].append(dict(c))
            else:
                rows.append({"ts": t, "cards": [dict(c)]})
    # 이웃한 두 행에 같은 카드가 있으면(가격 없던 카드가 다른 카드 뒤에 가격 달고 다시 뜸) 한 행으로(15분 안)
    i = 1
    while i < len(rows):
        a, b = rows[i - 1], rows[i]
        if b["ts"] - a["ts"] < 900 and {(c["name"], c["code"]) for c in a["cards"]} & {(c["name"], c["code"]) for c in b["cards"]}:
            for c in b["cards"]:
                o = next((x for x in a["cards"] if (x["name"], x["code"]) == (c["name"], c["code"])), None)
                if o and not o["price"]:
                    o["price"] = c["price"]
                elif not o or (c["price"] and c["price"] != o["price"]):
                    a["cards"].append(c)
            del rows[i]
        else:
            i += 1
    return rows


# ---------- 사진 판별(무료 CLIP 모델, 있으면 씀) ----------
CLIP_DIR = Path(os.environ.get("CLIP_DIR", "clip"))
_clip = {}


def clip_good(paths):
    """사진마다 '상품을 들어 보이는 장면'일 확률(0~1). 모델이 없으면 None.
    빈 배경·사람만·휴대폰 화면 문장과 비교한다(문장 임베딩은 clip_prompts.json에 미리 계산)."""
    if "s" not in _clip:
        try:
            import numpy as np, onnxruntime as ort
            pj = json.loads((Path(__file__).with_name("clip_prompts.json")).read_text())
            _clip.update(s=ort.InferenceSession(str(CLIP_DIR / "vision_model_quantized.onnx")), np=np,
                         t=np.array(pj["emb"], dtype=np.float32), good=pj["good"], cache={})
        except Exception as e:  # noqa
            log("사진 판별 모델 없음(선명도로만 고름)", e)
            _clip["s"] = None
    if not _clip["s"]:
        return None
    np, cache = _clip["np"], _clip["cache"]
    todo = [p for p in paths if p not in cache]
    M = np.array([0.48145466, 0.4578275, 0.40821073]); S = np.array([0.26862954, 0.26130258, 0.27577711])
    for k in range(0, len(todo), 16):
        xs = []
        for p in todo[k:k + 16]:
            im = Image.open(p).convert("RGB"); w, h = im.size; r = 224 / min(w, h)
            im = im.resize((round(w * r), round(h * r)), Image.BICUBIC); w, h = im.size
            im = im.crop(((w - 224) // 2, (h - 224) // 2, (w - 224) // 2 + 224, (h - 224) // 2 + 224))
            xs.append(((np.asarray(im) / 255 - M) / S).transpose(2, 0, 1).astype(np.float32))
        v = _clip["s"].run(None, {"pixel_values": np.stack(xs)})[0]
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        e = np.exp(100 * v @ _clip["t"].T); e /= e.sum(1, keepdims=True)
        for p, row in zip(todo[k:k + 16], e):
            cache[p] = float(row[:_clip["good"]].sum())
    return {p: cache[p] for p in paths}


OPT = re.compile(r"[가-힣A-Za-z]*(?:색|맛|향)(?![가-힣])|\d+\s*호|\b[A-Z]{2,4}\b|\d+\s*(?:ml|g|kg|L)\b")


def opts(n):
    """색·맛·향·호수·용량 같은 옵션 표시(PC 스킬: 옵션이 다른 카드는 다른 상품)"""
    return {re.sub(r"\s+", "", o) for o in OPT.findall(n)}


def base(n):
    """★ 앞 상품 이름(묶음 수량·띄어쓰기 뺌)"""
    return re.sub(r"\d+\s*(박스|개입|개|봉지|봉|병|팩|포|세트|통|입)|=.*|\s+", "", n.split("★")[0])


def same_item(a, b):
    """가격 없이 먼저 뜬 카드와 이름을 조금 바꿔 다시 뜬 카드가 같은 상품인지(앞부분이 충분히 같으면)"""
    oa, ob = opts(a), opts(b)
    if oa and ob and oa != ob:
        return False
    # 묶음 수량(1박스/3개입/2봉지…)과 '=' 뒤 설명은 빼고 비교(PC 스킬: 묶음만 다른 카드는 한 상품)
    a, b = (re.sub(r"\d+\s*(박스|개입|개|봉지|봉|병|팩|포|세트|통|입)|=.*|\s+", "", x.split("★")[0]) for x in (a, b))
    n, m = 0, min(len(a), len(b))
    while n < m and a[n] == b[n]:
        n += 1
    if n >= min(6, m) and n >= 0.85 * m:          # 앞부분이 같음(짧은 이름 '마운엑스'도)
        return True
    return m >= 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.85   # 한두 글자 오타(빼빼쥬스/빼빼주스)


def sharp(img):
    g = img.convert("L").resize((180, round(180 * img.height / img.width)))
    return ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0]


def thumb(img):
    """배경 비교용 작은 흑백 사진"""
    return img.convert("L").resize((36, 64))


def background(frames):
    """카메라가 고정이라 여러 장면의 칸별 중간값 = 사람·상품 없는 빈 배경"""
    th = [f[3] for f in frames[:: max(1, len(frames) // 60)]][-60:]
    if len(th) < 5:
        return None
    cols = [sorted(px) for px in zip(*(t.getdata() for t in th))]
    bg = Image.new("L", th[0].size)
    bg.putdata([c[len(c) // 2] for c in cols])
    return bg


def busy(t, bg):
    """가운데 아래(상품을 들어 보이는 곳)가 빈 배경과 얼마나 다른지"""
    w, h = t.size
    box = (w // 6, h // 4, w - w // 6, h)
    return ImageStat.Stat(ImageChops.difference(t.crop(box), bg.crop(box))).mean[0]


# ---------- 결과 쓰기 ----------
def tc(sec):
    if sec is None:
        return ""
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def build(rows, frames, meta):
    """rows: [{ts,cards:[{name,price,code}]}], frames: [(ts, path, sharp, thumb)] → 상품목록.csv + 이미지/"""
    d = WORK / "out" / DATE / HOST
    img = d / "이미지"
    img.mkdir(parents=True, exist_ok=True)
    now = time.time()
    bg = background(frames)
    out = []
    for i, r in enumerate(rows):
        end = rows[i + 1]["ts"] if i + 1 < len(rows) else now
        # 판매자가 다음 상품을 카드보다 먼저 들어 보이므로 구간 끝 30%(최대 15초)는 뺀다
        # 앞 상품 장면이 섞이지 않게: 카드 전 구간은 앞 카드와의 간격 40%까지만(최대 PRE초)
        prev = rows[i - 1]["ts"] if i else r["ts"] - PRE
        a = max(r["ts"] - PRE, r["ts"] - 0.4 * (r["ts"] - prev))
        if globals().get("PF") == "grip":
            # 그립은 판매자가 상품을 소개한 뒤에 판매상품 목록에 올린다(12/29 시험: 미스트를 3분 먼저 보여 줌)
            # → 앞 카드 뒤부터(최대 10분 전) 후보를 고르게 뽑고, 방송 뒤 검수에서 맞는 장면만 남긴다
            a = max(prev + 5, r["ts"] - 600) if i else r["ts"] - 600
        b = min(end - min(15, 0.3 * (end - r["ts"])), r["ts"] + SPAN)
        cand = [f for f in frames if a <= f[0] <= b]
        sc = {id(f): busy(f[3], bg) for f in cand} if bg is not None else {}

        def choose(cut, gap, use=True):
            # 빈 배경과 거의 같은 장면(사람·상품 없음)은 빼고, 남은 것 중 선명한 순으로 gap초 이상 떨어진 장면
            ok = [f for f in cand if not sc or sc[id(f)] >= cut]
            ok.sort(key=lambda f: -f[2])
            # 구간 안 장면을 전부 본다(상품이 몇 초만 나와도 놓치지 않게; 점수는 캐시돼 한 번만 계산)
            good = clip_good([f[1] for f in ok]) if use else None
            if good:
                # 상품을 들어 보이는 장면이 먼저, 사람만·빈 배경·휴대폰 화면은 뒤로(그런 장면은 2장을 못 채울 때만)
                ok = [f for f in ok if good[f[1]] >= 0.4]
                ok.sort(key=lambda f: -good[f[1]])
            got = []
            # 먼저 구간을 PICK칸으로 나눠 칸마다 가장 좋은 장면 하나씩(한 장면 근처에 몰리지 않게), 남으면 점수순으로 채움
            span_ = max(1.0, b - a)
            seen = set()
            for f in ok:
                k = min(PICK - 1, int((f[0] - a) / span_ * PICK))
                if k not in seen and all(abs(f[0] - p[0]) >= gap for p in got):
                    seen.add(k); got.append(f)
            got = sorted(got, key=lambda f: -(good[f[1]] if good else f[2]))[:PICK]
            for f in ok:
                if len(got) >= PICK:
                    break
                if f not in got and all(abs(f[0] - p[0]) >= gap for p in got):
                    got.append(f)
            return got

        if sc:
            vals = sorted(sc.values())
            # 상품을 들어 보이는 장면(배경과 많이 다른 절반)에서 후보 PICK장, 4장이 안 되면 기준을 낮춘다
            # (판별 모델이 있으면 사람만·빈 배경은 모델이 거르니 배경 차이는 '완전히 빈 장면'만 뺀다)
            hi, mid = (12, 12) if clip_good([]) is not None else (vals[len(vals) // 2], vals[len(vals) // 3])
            pick = choose(max(12, hi), 6)
            if len(pick) < 4:
                pick = max(choose(max(12, mid), 3), pick, key=len)
            if len(pick) < 4:
                pick = max(choose(12, 2), pick, key=len)
        else:
            pick = choose(0, 8)
        if len(pick) < 4:
            # 후보가 모자라면 판별 모델이 낮게 본 장면도 채워 둔다(어차피 방송 뒤 클로드가 잘못된 걸 지운다)
            for f in choose(0, 4, use=False):
                if len(pick) >= 4:
                    break
                if all(abs(f[0] - p[0]) >= 4 for p in pick):
                    pick.append(f)
        cs = r["cards"]
        safe = re.sub(r'[\\/:*?"<>|★]+', " ", cs[0]["name"]).strip()[:40]
        names = []
        for k, f in enumerate(pick):
            fn = f"{i + 1:02d}_{safe}" + (f"_캡처{k}" if k else "") + ".jpg"
            Image.open(f[1]).save(img / fn, "JPEG", quality=85)
            names.append("이미지/" + fn)
        vt = (r["ts"] - meta["bstart_ts"]) if meta.get("bstart_ts") else None
        out.append({"플랫폼": NAMES[PF], "방송": HOST, "방송 날짜": f"{int(DATE[4:6])}월 {int(DATE[6:])}일",
                    "번호": i + 1, "소개 시각": dt.datetime.fromtimestamp(r["ts"], KST).strftime("%H:%M"),
                    "영상 시간": tc(vt), "ID": " / ".join(cd["code"] if str(cd.get("code", "")).isdigit() else "-" for cd in cs),
                    "상품명": " / ".join(cd["name"] for cd in cs), "실제 상품명": "",
                    "가격": " / ".join(cd["price"] or "가격 없음" for cd in cs), "비고": "" if pick else "방송 화면 캡처 없음",
                    "상품 이미지": names[0] if names else "", "방송 캡처": " | ".join(names[1:])})
    with open(d / "상품목록.csv", "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=list(out[0].keys()) if out else ["번호"])
        w.writeheader()
        w.writerows(out)
    (d / "meta.json").write_text(json.dumps({"bstart": meta.get("bstart", ""), "url": meta.get("url", "")},
                                            ensure_ascii=False))
    (WORK / "rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    return len(out)


def publish(rows, frames, meta, final=False):
    if not rows:
        subprocess.run(["bash", str(Path(__file__).with_name("backup_frames.sh"))], check=False)
        return
    n = build(rows, frames, meta)
    log(f"{'최종' if final else '중간'} 저장: 상품 {n}개")
    if PUB_CMD:
        subprocess.run(PUB_CMD, shell=True, check=False)
    # 화면 백업도 중간 저장 때마다 올린다(작업이 중간에 끊겨도 그때까지는 남게)
    subprocess.run(["bash", str(Path(__file__).with_name("backup_frames.sh"))], check=False)


def alert(msg):
    """수집 문제를 바로 알린다(12-28 사용자: 문제 생기면 바로 말해줘). 공개 저장소 이슈로 올려 소유자에게 GitHub 알림(메일·앱)이 가게 한다.
    공개 저장소라 상품명·사진은 넣지 않고 숫자와 상태만 적는다."""
    log("경고:", msg)
    tok, repo, run = os.environ.get("GH_TOKEN"), os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_RUN_ID")
    if not (tok and repo):
        return
    import urllib.request
    now = dt.datetime.now(KST).strftime("%m/%d %H:%M")
    body = {"title": f"[수집 확인 필요] {NAMES[PF]} {now} · {msg}",
            "body": f"@ssong8722 {NAMES[PF]} 자동 수집에 문제가 있어 보여요.\n\n- {msg}\n- 실행: https://github.com/{repo}/actions/runs/{run}\n\n"
                    "수집은 계속 돌고 있어요. 확인은 검수용 사이트에서 해 주세요."}
    try:
        rq = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues", data=json.dumps(body).encode(),
                                    headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"})
        urllib.request.urlopen(rq, timeout=20).read()
    except Exception as e:  # noqa
        log("경고 올리기 실패", type(e).__name__)


# ---------- 메인 ----------
def main():
    pub_th = None
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel=os.environ.get("CHROME_CHANNEL", "chrome") or None, executable_path=os.environ.get("CHROME_PATH") or None, headless=False,  # 자체 시험은 CHROME_CHANNEL= 로 기본 chromium
                                args=["--autoplay-policy=no-user-gesture-required"] + ([os.environ["CHROME_ARGS"]] if os.environ.get("CHROME_ARGS") else []))
        page = br.new_page(viewport={"width": 1280, "height": 900}, locale="ko-KR",
                           timezone_id="Asia/Seoul")
        # 1) 방송 기다리기
        deadline = time.time() + WAIT_MIN * 60
        waited = False     # 방송 전부터 기다렸으면 켜진 순간을 방송 시작 시각으로 쓴다(타이머 없는 클릭메이트·그립)
        while True:
            t_try = time.time()
            try:
                page.goto(URL, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(8000)
                find_live(page)
                page.wait_for_timeout(5000)
                st = page.evaluate(JS_STATE)
            except Exception as e:  # noqa
                log("열기 실패", e)
                st = {"video": False}
            if st.get("video") and not st.get("ended"):
                break
            if time.time() > deadline:
                log("방송 없음: 대기 시간 끝")
                (WORK / "status.txt").write_text("방송 없음")
                return
            log("방송 대기 중…", page.url)
            waited = True
            time.sleep(20)
        log("방송 열림:", page.url, st.get("title"))
        page.evaluate("()=>document.querySelectorAll('video').forEach(v=>{v.muted=true;v.play().catch(()=>{})})")
        meta = {"url": page.url}
        meta["path0"] = urlparse(page.url).path
        if waited:
            # 마지막으로 '아직 안 켜짐'을 본 뒤 다시 연 사이(약 35초 안)에 켜졌다. 다시 열기 시작한 시각을 쓴다. 입력한 시각·화면 타이머가 있으면 그쪽이 이긴다.
            d0 = dt.datetime.fromtimestamp(int(t_try), KST)
            meta.update(bstart_ts=d0.timestamp(), bstart=d0.strftime("%H:%M:%S"), bstart_src="seen")
            log("방송 시작 시각(켜진 순간):", meta["bstart"])
        # '~20:30'처럼 ~가 붙으면 collect.html이 채운 방송 일정 기본값: 켜진 순간을 봤으면 그쪽을 쓴다
        m_bs = re.fullmatch(r"(~?)([01]?\d|2[0-3]):([0-5]\d)", BSTART)
        if m_bs and m_bs[1] and waited:
            m_bs = None
        if m_bs:
            m_bs = (None, m_bs[2], m_bs[3])
            d0 = dt.datetime.now(KST).replace(hour=int(m_bs[1]), minute=int(m_bs[2]), second=0, microsecond=0)
            if d0.timestamp() - time.time() > 12 * 3600:   # 자정 넘어 시작한 실행이면 전날 시각
                d0 -= dt.timedelta(days=1)
            meta.update(bstart_ts=d0.timestamp(), bstart=d0.strftime("%H:%M:%S"), bstart_src="input")
            log("방송 시작 시각(입력):", meta["bstart"])
        rows, frames = [], []
        stall_since, last_t, last_pub = None, -1, time.time()
        stop_at = min(time.time() + MAX_MIN * 60, T_BEGIN + TOTAL_MIN * 60)
        n = 0
        t_start = time.time()
        last_dbg, n_dbg = time.time() - 300, 0
        panel_ok = True
        # 2) 수집 반복
        while time.time() < stop_at:
            t0 = time.time()
            try:
                st = page.evaluate(JS_STATE)
                if st["timer"] and meta.get("bstart_src") != "timer":
                    h, m_, s = map(int, st["timer"].split(":"))
                    meta["bstart_ts"] = t0 - (h * 3600 + m_ * 60 + s)
                    meta["bstart"] = dt.datetime.fromtimestamp(meta["bstart_ts"], KST).strftime("%H:%M:%S")
                    meta["bstart_src"] = "timer"
                use_skill = skill_ok()
                panel_ok = True
                if use_skill:
                    skill_inject(page)
                    panel_ok = grip_panel_open(page)
                    if PF == "grip":
                        n_tab = page.evaluate("()=>window.__g2&&window.__g2.tabN?window.__g2.tabN():null")
                        if t0 - meta.get("gdiag", 0) > 600:
                            meta["gdiag"] = t0
                            log("그립 진단:", page.evaluate("""()=>{const G=window.__g2||{};return JSON.stringify({tab:G.tabN&&G.tabN(),
                              gpN:G.gpN,base:G.gpK?G.gpK.size:null,panel:(G.log||[]).filter(e=>(e.key||'').startsWith('grip#')).length,
                              card:(G.log||[]).filter(e=>!(e.key||'').startsWith('grip#')).length,busy:G.gpB||0})}"""))
                        if n_tab != meta.get("tabN"):
                            log("판매상품 패널:", "열림 " + str(n_tab) if panel_ok else "안 열림")
                            meta["tabN"] = n_tab
                    if PF == "grip" and panel_ok and not meta.get("base_done"):
                        # 방송 중간에 시작하면 패널에 이미 있던 상품은 스킬이 기준선으로 삼아 기록하지 않는다 →
                        # 그 상품들을 '수집 전에 소개됨' 기록으로 넣는다(시각·사진은 정확하지 않음, 검수에서 처리)
                        nb = page.evaluate("""()=>{const G=window.__g2;if(!G||!G.gpK)return null;if(G.baseDone)return 0;G.baseDone=1;
                          if(G.log.some(e=>e.key&&e.key.startsWith('grip#')))return 0;
                          const A=(G.prows||[]).slice().reverse(),ts=Date.now();
                          A.forEach((a,i)=>G.log.push({id:'B'+ts+i,ts:ts+i,t:G.hm(ts),vt:null,host:G.host(),path:location.pathname,
                            title:document.title,key:'grip#'+a.name+'|'+a.price+'#B'+i,before:true,items:[{name:a.name,price:a.price,badge:''}]}));
                          G.save();return A.length}""")
                        if nb is not None:
                            meta["base_done"] = True
                            if nb:
                                log("수집 전에 이미 올라온 판매상품:", nb)
                    sr = skill_rows(page)
                    if sr is not None:
                        if len(sr) > len(rows):
                            log(f"상품 {len(sr)}" + ("" if sr[-1]["cards"][-1]["price"] else " (가격 없음)"))
                        rows[:] = sr
                    cards = []
                else:
                    cards = page.evaluate(JS_READ)
                if (not rows or (PF == "grip" and use_skill and not panel_ok)) and t0 - last_dbg > 600 and n_dbg < 6:
                    # 상품 카드를 못 읽는 중: 원인을 볼 수 있게 화면과 글자를 남기고, 라이브 입장을 다시 시도
                    last_dbg, n_dbg = t0, n_dbg + 1
                    dump_debug(page, n_dbg)
                    if n_dbg >= 2:
                        enter_live(page)
                if cards:
                    c = cards[0]
                    last = rows[-1] if rows else None
                    lc = last["cards"][-1] if last else None
                    if lc and lc["name"] == c["name"]:
                        if c["price"] and lc["price"] != c["price"]:
                            lc["price"] = c["price"]
                        if c.get("code") and not lc.get("code"):
                            lc["code"] = c["code"]
                    elif lc and t0 - last["ts"] < 300 and (
                            (c.get("code") and c.get("code") == lc.get("code")) or same_item(lc["name"], c["name"])):
                        # 같은 상품 카드가 이름·가격을 바꿔 다시 뜸(모루는 가격 없이 먼저 띄우기도 함): 스킬처럼 한 상품 줄 안에 카드를 나란히
                        last["cards"].append(dict(c))
                    elif not any(cd["name"] == c["name"] for r in rows[-3:] for cd in r["cards"]):
                        rows.append({"ts": t0, "cards": [dict(c)]})
                        log(f"상품 {len(rows)}" + ("" if c["price"] else " (가격 없음)"))  # 공개 기록이라 상품명은 남기지 않는다
                d = page.evaluate(JS_GRAB)
                p = FR / f"{int(t0 * 10)}.jpg"
                if d and d != "blocked":
                    p.write_bytes(base64.b64decode(d.split(",", 1)[1]))
                else:
                    vids = page.query_selector_all("video")
                    if vids:
                        vids[0].screenshot(path=str(p), type="jpeg", quality=85)
                if p.exists():
                    im = Image.open(p)
                    frames.append((t0, str(p), sharp(im), thumb(im)))
                    if t0 - meta.get("bk", 0) >= BK_EVERY:
                        meta["bk"] = t0
                        b = im.convert("RGB")
                        b.thumbnail((480, 860))
                        b.save(BK / (dt.datetime.fromtimestamp(t0, KST).strftime("%H%M%S") + ".jpg"), "JPEG", quality=70)
                # 끝났는지
                if st["ended"]:
                    log("방송 종료 문구 확인")
                    break
                # 모루라이브는 끝나면 종료 창 없이 홈(/live → /)으로 넘어가기도 한다(12/30: 종료 뒤 30분 넘게 더 돎)
                if rows and urlparse(page.url).path != meta.get("path0", urlparse(page.url).path):
                    moved = meta.setdefault("moved", t0)
                    if t0 - moved > 60:
                        log("방송 주소를 벗어남:", urlparse(page.url).path, "→ 종료로 판단")
                        break
                else:
                    meta.pop("moved", None)
                if st["t"] == last_t or not st["video"]:
                    stall_since = stall_since or t0
                    if t0 - stall_since > 300:
                        log("영상이 5분째 멈춤: 종료로 판단")
                        break
                    if t0 - stall_since > 60 and int(t0 - stall_since) % 60 < STEP:
                        page.reload(wait_until="domcontentloaded")
                        page.wait_for_timeout(8000)
                        page.evaluate("()=>document.querySelectorAll('video').forEach(v=>{v.muted=true;v.play().catch(()=>{})})")
                else:
                    stall_since = None
                last_t = st["t"]
            except Exception as e:  # noqa
                log("오류", type(e).__name__, str(e)[:200])
                time.sleep(3)
            n += 1
            # 초반 점검(12-28: 그립이 1시간 넘게 상품을 못 읽었는데 아무도 몰랐다): 문제면 바로 알림
            el_min = (time.time() - t_start) / 60
            if el_min > 12 and "a12" not in meta:
                meta["a12"] = 1
                bad = []
                if len(rows) < 2:
                    bad.append(f"12분째 상품 {len(rows)}개")
                if PF == "grip" and not panel_ok:
                    bad.append("판매상품 패널이 안 열림")
                if bad:
                    alert(", ".join(bad))
            if rows and el_min > 15:
                gap = (time.time() - max(cd.get("ts", r["ts"]) for r in rows for cd in r["cards"])) / 60
                if gap > 40 and meta.get("a_gap") != len(rows):
                    meta["a_gap"] = len(rows)
                    alert(f"{int(gap)}분째 새 상품 없음(지금까지 {len(rows)}개)")
            first = not getattr(main, "_pub1", False) and len(rows) >= 2 and time.time() - t_start > 300
            if (first or (PUB_EVERY and time.time() - last_pub > PUB_EVERY * 60)) and not (pub_th and pub_th.is_alive()):
                main._pub1 = True
                grip_fill_prices(page, rows)
                # 중간 저장(사진 고르기·push)은 몇 분 걸린다: 그동안 장면 저장이 멈춰 짧게 나온 상품 사진을 놓쳤다(12-24).
                # 따로 돌려 방송 장면은 계속 저장한다.
                pub_th = threading.Thread(target=publish, args=(copy.deepcopy(rows), list(frames), dict(meta)), daemon=True)
                pub_th.start()
                last_pub = time.time()
            time.sleep(max(0, STEP - (time.time() - t0)))
        grip_fill_prices(page, rows)
        br.close()
    if pub_th:
        pub_th.join()
    publish(rows, frames, meta, final=True)
    (WORK / "status.txt").write_text(f"상품 {len(rows)}개")


if __name__ == "__main__":
    main()
