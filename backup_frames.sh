#!/bin/bash
# 방송 화면 백업(30초마다 1장, 작게)을 비공개 archive 저장소의 frames/<플랫폼>-<날짜> 브랜치에 올린다.
# 카드 기록이 실패해도 방송 뒤 검수에서 상품 사진·소개 시각을 이 장면들로 찾을 수 있게(12-29 사용자: 상품 캡처 사진이 제일 중요).
# 한 방송 = 한 브랜치, 커밋 하나로 매번 덮어써(강제 push) 저장소 기록이 쌓이지 않게 한다. 2주 지난 frames/ 브랜치는 지운다.
# 공개 저장소(collector)에는 아무것도 남기지 않는다.
[ -d "$WORK/backup" ] || exit 0
[ -n "$ARCHIVE_TOKEN" ] || exit 0
AUTH="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$ARCHIVE_TOKEN" | base64 -w0)"
BR="frames/$PLATFORM-$BACKUP_DATE"
B=/tmp/frames-tree; rm -rf "$B"; mkdir -p "$B/$PLATFORM-$BACKUP_DATE" && cd "$B" && git init -q
git remote add origin https://github.com/ssong8722/live-commerce-archive
git config http.extraheader "$AUTH"; git config user.name collect-bot; git config user.email collect-bot@users.noreply.github.com
cp "$WORK"/backup/*.jpg "$PLATFORM-$BACKUP_DATE/" 2>/dev/null || exit 0
git checkout -q --orphan "$BR" && git add -A && git commit -qm "방송 화면 백업 $BR ($(ls "$PLATFORM-$BACKUP_DATE" | wc -l)장)"
for i in 1 2 3; do git push -q -f origin "HEAD:refs/heads/$BR" && { echo "화면 백업: $(ls "$PLATFORM-$BACKUP_DATE" | wc -l)장"; break; }; sleep 10; done
# 2주 지난 백업 브랜치 정리
OLD=$(TZ=Asia/Seoul date -d '14 days ago' +%Y%m%d)
git ls-remote --heads origin 'frames/*' | awk '{print $2}' | sed 's#refs/heads/##' | while read b; do
  d=${b##*-}; [ "$d" \< "$OLD" ] && git push -q origin --delete "$b" && echo "오래된 백업 지움: $b"
done
true
