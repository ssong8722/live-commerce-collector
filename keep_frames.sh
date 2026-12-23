#!/bin/bash
# 방송 뒤 클로드 검수용: 장면 전체(5초마다, 폭 480)를 비공개 archive 저장소의 frames/<플랫폼>-<시각> 브랜치에 올린다.
# 클로드가 스킬 규칙으로 사진을 다시 고른 뒤 이 브랜치는 지운다. 공개 저장소에는 아무것도 남기지 않는다.
[ -d "$WORK/frames" ] && [ -f "$WORK/rows.json" ] || exit 0
[ -n "$ARCHIVE_TOKEN" ] || { echo "ARCHIVE_TOKEN 없음"; exit 0; }
B=/tmp/frames-tree; rm -rf "$B"; mkdir -p "$B/f"
python3 - "$WORK/frames" "$B/f" <<'PY'
import sys, os
from PIL import Image
src, dst = sys.argv[1:]
last = -99
for n in sorted(os.listdir(src), key=lambda x: int(x.split(".")[0]) if x.split(".")[0].isdigit() else 0):
    t = int(n.split(".")[0]) / 10 if n.split(".")[0].isdigit() else None
    if t is None or t - last < 4.5:
        continue
    try:
        im = Image.open(os.path.join(src, n)).convert("RGB")
    except Exception:
        continue
    last = t
    im.thumbnail((480, 854))
    im.save(os.path.join(dst, n), "JPEG", quality=65)
print(len(os.listdir(dst)), "장면")
PY
cp "$WORK/rows.json" "$B/"; cp -r "$WORK/out" "$B/" 2>/dev/null || true
echo "{\"platform\":\"$PLATFORM\",\"run\":\"$GITHUB_RUN_ID\"}" > "$B/info.json"
AUTH="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$ARCHIVE_TOKEN" | base64 -w0)"
BR=frames/$PLATFORM-$(TZ=Asia/Seoul date +%Y%m%d_%H%M)
cd "$B" && git init -q && git checkout -q --orphan "$BR" && git config user.name collect-bot && git config user.email collect-bot@users.noreply.github.com
git add -A && git commit -qm "장면 보관 $BR"
for i in 1 2 3 4; do
  git -c http.extraheader="$AUTH" push -q https://github.com/ssong8722/live-commerce-archive "HEAD:refs/heads/$BR" && { echo "장면 보관: $BR"; exit 0; }
  sleep $((i * 10))
done
echo "장면 보관 실패"
