# live-commerce-collector

라이브 커머스 방송(그립·모루라이브·클릭메이트) 상품을 GitHub Actions에서 자동으로 수집한다.

- `collect.py`: 서버 Chrome(화면 있는 모드, xvfb)으로 방송을 열어 상품 카드 글자와 영상 장면을 모은다.
- `publish.sh`: 결과를 비공개 저장소의 검수용 사이트(review 브랜치)로 보낸다.
- `keep_copy.sh`: 수집 원본을 비공개 저장소 capture-tests 브랜치에 보관한다.
- `archive.py`: 결과를 사이트 데이터 형식으로 바꾼다(live-commerce-capture 스킬의 사본).

결과·사진은 이 저장소에 남지 않는다. 실행에는 저장소 비밀값 `ARCHIVE_TOKEN`이 필요하다.
수동 실행은 Actions > collect > Run workflow, 또는 수집 페이지(collect.html).
