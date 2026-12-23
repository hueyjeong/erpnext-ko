# 공식 ERPNext 이미지에 한국어 번역과 한국 업무 설정을 얹습니다.
ARG VERSION
FROM frappe/erpnext:${VERSION}
USER root
# 공식 이미지에는 한글 글꼴이 없어 PDF의 한글이 깨집니다.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-nanum && rm -rf /var/lib/apt/lists/*
USER frappe
# Frappe가 이미 설치된 Chromium을 찾도록 연결합니다. 연결이 없으면 실행되지 않는 파일을 새로 내려받습니다.
RUN mkdir -p chromium/chrome-linux && ln -s /usr/bin/chromium-headless-shell chromium/chrome-linux/headless_shell
COPY --chown=frappe:0 patches /tmp/patches
COPY --chown=frappe:0 locale/frappe.po apps/frappe/frappe/locale/ko.po
COPY --chown=frappe:0 locale/erpnext.po apps/erpnext/erpnext/locale/ko.po
COPY --chown=frappe:0 app/erpnext_korea apps/erpnext_korea
# 바뀐 JS는 데스크 번들에만 들어가므로 별도 Vue 앱(Studio 등)은 이미지의 빌드 결과를 그대로 씁니다.
RUN for app in frappe erpnext; do (cd apps/$app && git apply --verbose /tmp/patches/$app.patch) || exit 1; done \
 && uv pip install --python env/bin/python --no-deps -e apps/erpnext_korea \
 && ln -sfn /home/frappe/frappe-bench/assets sites/assets \
 && (cd apps/frappe && node esbuild --production --apps frappe) \
 && (cd sites && ../env/bin/python -c "from frappe.gettext.translate import _compile_translation as c; [c(a, 'ko', True) for a in ('frappe', 'erpnext')]") \
 && rm sites/assets
