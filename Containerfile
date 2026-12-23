# 공식 ERPNext 이미지에 한국어 번역과 한국 업무 설정을 얹습니다.
ARG VERSION
FROM frappe/erpnext:${VERSION}
USER root
# 공식 이미지에는 한글 글꼴이 없어 PDF의 한글이 깨집니다.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-nanum && rm -rf /var/lib/apt/lists/*
USER frappe
# Frappe가 이미 설치된 Chromium을 찾도록 연결합니다. 연결이 없으면 실행되지 않는 파일을 새로 내려받습니다.
RUN mkdir -p chromium/chrome-linux && ln -s /usr/bin/chromium-headless-shell chromium/chrome-linux/headless_shell
# 급여 앱(Frappe HR)입니다. 공식 이미지에 없어 소스에서 빌드하고, 빌드에만 쓰는 파일은 지웁니다.
ARG HRMS_VERSION=v16.61.0
RUN git clone -q --depth 1 -b ${HRMS_VERSION} https://github.com/frappe/hrms apps/hrms && rm -rf apps/hrms/.git \
 && uv pip install --python env/bin/python -e apps/hrms \
 && (cd apps/hrms && yarn install --frozen-lockfile) \
 && printf 'frappe\nerpnext\nhrms\n' > sites/apps.txt \
 && ln -sfn /home/frappe/frappe-bench/assets sites/assets && ln -sfn /home/frappe/frappe-bench/apps/hrms/hrms/public assets/hrms \
 && (cd apps/hrms && yarn build) \
 && (cd apps/frappe && node esbuild --production --apps hrms) \
 && find apps/hrms -name node_modules -type d -prune -exec rm -rf {} + && rm sites/assets && yarn cache clean
COPY --chown=frappe:0 patches /tmp/patches
COPY --chown=frappe:0 locale/frappe.po apps/frappe/frappe/locale/ko.po
COPY --chown=frappe:0 locale/erpnext.po apps/erpnext/erpnext/locale/ko.po
COPY --chown=frappe:0 locale/hrms.po apps/hrms/hrms/locale/ko.po
COPY --chown=frappe:0 app/erpnext_korea apps/erpnext_korea
# 은행 업무 화면은 번역을 받기 전에 그려져 영어로 남습니다. 번역을 먼저 받게 합니다.
RUN sed -i '/frappe._translations_loaded = fetch(/,/catch(/c\    const request = new XMLHttpRequest(); request.open("GET", "/api/method/frappe.translate.get_boot_translations?lang=" + frappe.boot.lang, false); request.send();\n    if (request.status === 200) frappe._messages = JSON.parse(request.responseText).message;' apps/erpnext/erpnext/www/banking.html
# 바뀐 JS는 데스크 번들에만 들어가므로 별도 Vue 앱(Studio 등)은 이미지의 빌드 결과를 그대로 씁니다.
RUN for app in frappe erpnext; do (cd apps/$app && git apply --verbose /tmp/patches/$app.patch) || exit 1; done \
 && uv pip install --python env/bin/python -e apps/erpnext_korea \
 && ln -sfn /home/frappe/frappe-bench/assets sites/assets \
 && (cd apps/frappe && node esbuild --production --apps frappe) \
 && (cd sites && ../env/bin/python -c "from frappe.gettext.translate import _compile_translation as c; [c(a, 'ko', True) for a in ('frappe', 'erpnext', 'hrms')]") \
 && rm sites/assets
