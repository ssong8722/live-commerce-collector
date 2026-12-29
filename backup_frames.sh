#!/bin/bash
# 방송 화면 백업(10초마다 1장, 작게)을 비공개 archive 저장소의 릴리스 첨부 파일로 올린다(태그 frames-<플랫폼>-<날짜>, frames.zip).
# 카드 기록이 실패해도 방송 뒤 검수에서 상품 사진·소개 시각을 이 장면들로 찾을 수 있게(12-29 사용자: 상품 캡처 사진이 제일 중요).
# git 브랜치에 넣으면 지워도 기록이 남아 저장소가 커지므로, 저장소 용량에 안 잡히는 릴리스 첨부로 둔다. 7일 지난 백업 릴리스는 지운다.
# 공개 저장소(collector)에는 아무것도 남기지 않는다.
[ -d "$WORK/backup" ] || exit 0
[ -n "$ARCHIVE_TOKEN" ] || exit 0
ls "$WORK"/backup/*.jpg >/dev/null 2>&1 || exit 0
API=https://api.github.com/repos/ssong8722/live-commerce-archive
UP=https://uploads.github.com/repos/ssong8722/live-commerce-archive
H=(-H "Authorization: Bearer $ARCHIVE_TOKEN" -H "Accept: application/vnd.github+json")
TAG="frames-$PLATFORM-$BACKUP_DATE"
Z=/tmp/frames.zip; rm -f "$Z"; (cd "$WORK/backup" && zip -q -0 "$Z" *.jpg) || exit 0
N=$(ls "$WORK"/backup/*.jpg | wc -l)
RID=$(curl -s "${H[@]}" "$API/releases/tags/$TAG" | python3 -c "import sys,json;print(json.load(sys.stdin).get('id',''))")
if [ -z "$RID" ]; then
  RID=$(curl -s "${H[@]}" -X POST "$API/releases" -d "{\"tag_name\":\"$TAG\",\"name\":\"방송 화면 백업 $PLATFORM $BACKUP_DATE\",\"target_commitish\":\"capture-tests\",\"prerelease\":true,\"body\":\"수집기 화면 백업(10초마다). 7일 뒤 자동 삭제.\"}" \
        | python3 -c "import sys,json;print(json.load(sys.stdin).get('id',''))")
fi
[ -n "$RID" ] || { echo "화면 백업: 릴리스 만들기 실패"; exit 0; }
# 이전 frames.zip 지우고 새로 올림
for AID in $(curl -s "${H[@]}" "$API/releases/$RID/assets" | python3 -c "import sys,json;[print(a['id']) for a in json.load(sys.stdin) if a['name']=='frames.zip']"); do
  curl -s "${H[@]}" -X DELETE "$API/releases/assets/$AID" >/dev/null
done
for i in 1 2 3; do
  curl -sf "${H[@]}" -H "Content-Type: application/zip" --data-binary @"$Z" "$UP/releases/$RID/assets?name=frames.zip" >/dev/null \
    && { echo "화면 백업: ${N}장"; break; }; sleep 10
done
# 7일 지난 백업 릴리스·태그 정리
OLD=$(TZ=Asia/Seoul date -d '7 days ago' +%Y%m%d)
curl -s "${H[@]}" "$API/releases?per_page=100" | python3 -c "
import sys,json
for r in json.load(sys.stdin):
    t=r['tag_name']
    if t.startswith('frames-') and t.rsplit('-',1)[-1] < '$OLD': print(r['id'],t)" | while read id t; do
  curl -s "${H[@]}" -X DELETE "$API/releases/$id" >/dev/null
  curl -s "${H[@]}" -X DELETE "$API/git/refs/tags/$t" >/dev/null && echo "오래된 백업 지움: $t"
done
true
