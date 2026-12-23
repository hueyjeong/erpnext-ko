# ERPNext 한국어 이미지

공식 `frappe/erpnext` v16 이미지에 한국어 번역과 한국 설정(날짜 형식, 원화 기호, 한국어 달력)을 얹습니다.

    docker pull ghcr.io/hueyjeong/erpnext-ko:v16.64.0

## 자동 빌드
매일 04:17(한국 시간)에 새 v16 버전을 확인합니다. 새 버전이 있으면 다음 순서로 처리합니다.

1. 새 버전의 원문 목록에 맞춰 `locale/*.po`를 동기화합니다.
2. 이미지를 빌드하고 새 사이트를 만들어 시험합니다.
3. 시험을 통과한 이미지를 올립니다.
4. 새로 번역할 문구가 있으면 이슈로 알립니다. 번역 전까지 해당 문구는 영어로 표시됩니다.

`locale/`을 고쳐 `main`에 올리면 같은 버전의 이미지를 다시 빌드합니다. `v16.64.0-<커밋>` 태그는 이전 이미지로 되돌릴 때 씁니다.
60일 동안 저장소에 변화가 없으면 GitHub가 예약 실행을 멈춥니다. 이때는 Actions 화면에서 다시 켭니다.

## 운영 서버 업데이트
백업한 뒤 이미지 태그를 바꾸고 마이그레이션을 실행합니다.

    bench --site <사이트> backup --with-files
    # 이미지 태그를 바꿔 컨테이너를 다시 띄운 뒤
    bench --site <사이트> migrate

## 번역 고치기
용어는 [GLOSSARY.md](GLOSSARY.md)를 따릅니다. `locale/*.po`의 `msgstr`을 고친 뒤 검사합니다.

    python tools/po.py check

`ERPNext override`로 표시한 항목은 Frappe 번역과 뜻이 달라 직접 추가한 것입니다.

새 회사의 계정과목명과 창고명은 만드는 시점의 번역으로 저장됩니다.

## 라이선스
ERPNext에서 파생된 저작물로 GPL-3.0을 따릅니다. Frappe Framework 부분의 원본은 MIT 라이선스입니다. Frappe Technologies의 공식 배포판과는 별개입니다.
