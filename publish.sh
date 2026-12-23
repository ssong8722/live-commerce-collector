#!/bin/bash
# 수집 결과(WORK/out)를 비공개 저장소 live-commerce-archive의 review 브랜치(검수용 사이트)에 올린다.
# review 브랜치 = archive main 최신 + review/ 폴더. 매번 그렇게 다시 만들어 강제 push한다.
# 공개 사이트(main)에는 올리지 않는다. 결과·사진은 이 공개 저장소에 남기지 않는다.
# 필요: ARCHIVE_TOKEN(archive 저장소 Contents 쓰기 토큰), PFNAME, WORK. PUBLISH=false면 올리지 않는다.
[ -d "$WORK/out" ] || exit 0
[ "$PUBLISH" = "true" ] || { echo "올리지 않음(PUBLISH=$PUBLISH)"; exit 0; }
[ -n "$ARCHIVE_TOKEN" ] || { echo "ARCHIVE_TOKEN 없음"; exit 0; }
HERE=$(cd "$(dirname "$0")" && pwd)
AUTH="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$ARCHIVE_TOKEN" | base64 -w0)"
B=/tmp/review-tree
for i in 1 2 3 4; do
  rm -rf "$B"
  git -c http.extraheader="$AUTH" clone -q --depth 1 --filter=blob:none --no-checkout \
      https://github.com/ssong8722/live-commerce-archive "$B" || { sleep 10; continue; }
  ( cd "$B" && git config http.extraheader "$AUTH" \
    && git config user.name collect-bot && git config user.email collect-bot@users.noreply.github.com \
    && git sparse-checkout set --no-cone /review/ && git checkout -q \
    && { git fetch -q --depth 1 --filter=blob:none origin +refs/heads/review:refs/remotes/origin/review 2>/dev/null \
         && git checkout -q origin/review -- review 2>/dev/null; true; } \
    && mkdir -p review/data \
    && python3 "$HERE/archive.py" review "$WORK/out" "$PFNAME" \
    && git add --sparse -A review \
    && git commit -qm "검수용: $PFNAME $(TZ=Asia/Seoul date +%Y%m%d) 자동 수집 $(TZ=Asia/Seoul date +%H:%M)" \
    && git push -q -f origin HEAD:review ) && { echo "검수용 사이트에 올림"; exit 0; }
  sleep 10
done
echo "올리기 실패"
