# 공식 ERPNext 이미지에 한국어 번역과 한국 설정을 얹습니다.
ARG VERSION
FROM frappe/erpnext:${VERSION}
COPY --chown=frappe:0 patches/frappe.patch /tmp/frappe.patch
COPY --chown=frappe:0 locale/frappe.po apps/frappe/frappe/locale/ko.po
COPY --chown=frappe:0 locale/erpnext.po apps/erpnext/erpnext/locale/ko.po
# 바뀐 JS는 데스크 번들에만 들어가므로 별도 Vue 앱(Studio 등)은 이미지의 빌드 결과를 그대로 씁니다.
RUN (cd apps/frappe && git apply --verbose /tmp/frappe.patch) \
 && ln -sfn /home/frappe/frappe-bench/assets sites/assets \
 && (cd apps/frappe && node esbuild --production --apps frappe) \
 && (cd sites && ../env/bin/python -c "from frappe.gettext.translate import _compile_translation as c; [c(a, 'ko', True) for a in ('frappe', 'erpnext')]") \
 && rm sites/assets
