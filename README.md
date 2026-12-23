# ERPNext 한국어 이미지

공식 `frappe/erpnext` v16 이미지에 한국어 번역과 한국 업무 설정을 얹습니다.

- 한국어 번역, 날짜 형식, 원화 표시, 한국어 달력, PDF용 한글 글꼴
- 한국 계정과목표: 회사를 만들 때 "한국 계정과목표"를 고릅니다.
- 부가세: 과세 10%(기본), 부가세 포함 단가, 영세율, 면세
- `erpnext_korea` 앱: 대표자명·업태·종목 입력 칸, 거래명세서·견적서·발주서·청구서 인쇄 양식, 한국식 주소 표기

    docker pull ghcr.io/hueyjeong/erpnext-ko:v16.64.0

새 사이트에는 두 앱을 함께 설치합니다.

    bench new-site <사이트> --install-app erpnext --install-app erpnext_korea

계정과목 코드는 국내 중소기업에서 흔히 쓰는 체계를 따랐습니다. 실제로 쓰기 전에 세무 담당자의 확인을 받으세요.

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

## 인쇄 양식 고치기
공통 틀은 `app/erpnext_korea/erpnext_korea/templates/kr_trade_document.html`입니다. `print_format/*/*.json`을 고칠 때는 `modified` 시각도 바꿔야 기존 사이트의 `migrate`에서 반영됩니다.

## 라이선스
ERPNext에서 파생된 저작물로 GPL-3.0을 따릅니다. Frappe Framework 부분의 원본은 MIT 라이선스입니다. Frappe Technologies의 공식 배포판과는 별개입니다.
