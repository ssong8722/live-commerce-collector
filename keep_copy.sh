#!/bin/bash
# 수집 원본(out, rows.json, debug)을 비공개 archive 저장소 capture-tests 브랜치에 보관한다('적용해줘' 때 이걸 쓴다).
[ -d "$WORK/out" ] || [ -d "$WORK/debug" ] || exit 0
[ -n "$ARCHIVE_TOKEN" ] || { echo "ARCHIVE_TOKEN 없음"; exit 0; }
AUTH="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$ARCHIVE_TOKEN" | base64 -w0)"
B=/tmp/copy-tree; rm -rf "$B"; mkdir -p "$B" && cd "$B" && git init -q
git remote add origin https://github.com/ssong8722/live-commerce-archive
git config http.extraheader "$AUTH"; git config user.name collect-bot; git config user.email collect-bot@users.noreply.github.com
if git fetch -q --depth 1 --filter=blob:none origin capture-tests; then git checkout -q -b capture-tests FETCH_HEAD; else git checkout -q --orphan capture-tests; fi
D=collect/$PLATFORM-$(TZ=Asia/Seoul date +%Y%m%d_%H%M); mkdir -p "$D"
cp -r "$WORK/out" "$WORK/rows.json" "$WORK/debug" "$D/" 2>/dev/null || true
git add collect && git commit -qm "collect $D" && git push -q origin capture-tests && echo "원본 보관: $D"
