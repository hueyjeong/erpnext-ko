"""locale/*.po에서 번역 줄(msgstr)만 바꾸는 도구.

export <todo|done> <출력폴더> <묶음 크기>   번역할 항목을 TSV로 내보냅니다.
apply <TSV...>                              "ID<TAB>번역" 파일을 검사한 뒤 반영합니다.
sync                                        pot/*.pot에 맞춰 항목을 갱신합니다.
check                                       전체를 검사하고 오류가 있으면 실패합니다.
"""
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = {
    "F": ROOT / "locale/frappe.po",
    "E": ROOT / "locale/erpnext.po",
    "H": ROOT / "locale/hrms.po",
}
KEEP = "#. ERPNext override of the Frappe translation"
QUOTED = re.compile(r'^"(.*)"$', re.M)
ESC = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
TOKEN = re.compile(
    r"\{\{.*?\}\}|\{%.*?%\}|\{[^{}\s]*\}|%\([^)]+\)[sdif]|%[sd](?![a-z])"
    r"|</?[a-zA-Z][^>]*>|https?://[^\s\"'<>)`]+"
)


# 원문의 토큰을 일부러 바꾼 문구: 영어 복수형 "s"가 들어가는 자리, 중괄호를 설명하는 문장
TOKEN_EXCEPTIONS = (
    "Auto Repeat Day{0} {1} has been repeated.",
    "{0} is missing an opening {{ or a closin",
    "Enter the server's address, starting with",
    "Enter your Azure resource's endpoint, starting with",
    "Special Characters except '-', '#', '.', '/', '{{' and '}}'",
)


def unescape(s):
    return re.sub(r"\\(.)", lambda m: ESC.get(m[1], m[0]), s)


def escape(s):
    for a, b in (("\\", "\\\\"), ('"', '\\"'), ("\n", "\\n"), ("\t", "\\t"), ("\r", "\\r")):
        s = s.replace(a, b)
    return s


def flat(s):
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")


def field(block, name):
    m = re.search(rf'^{name} ((?:".*"\n?)+)', block, re.M)
    return unescape("".join(QUOTED.findall(m[1]))) if m else ""


def load(key):
    return FILES[key].read_text(encoding="utf-8").split("\n\n")


def entries(key):
    for i, b in enumerate(load(key)):
        if i and re.search(r"^msgid ", b, re.M):
            yield f"{key}{i}", b, field(b, "msgid"), field(b, "msgstr")


def problems(src, dst):
    out = []
    if not src.startswith(TOKEN_EXCEPTIONS) and sorted(TOKEN.findall(src)) != sorted(TOKEN.findall(dst)):
        out.append(f"토큰 불일치 {TOKEN.findall(src)} -> {TOKEN.findall(dst)}")
    if src[:1].isspace() != dst[:1].isspace() or src[-1:].isspace() != dst[-1:].isspace():
        out.append("앞뒤 공백 불일치")
    return out


def render(text):
    """Crowdin과 같은 방식으로 줄바꿈 뒤에서 문자열을 나눕니다."""
    parts = re.findall(r"[^\n]*\n+|[^\n]+$", text) or [""]
    return "msgstr " + "\n".join(f'"{escape(p)}"' for p in parts)


def export(kind, outdir, size):
    seed = {}
    old = ROOT / "v15-ko.csv"  # 있으면 v15 번역을 참고값으로 넣습니다.
    for row in csv.reader(old.open(encoding="utf-8")) if old.exists() else ():
        if len(row) >= 2 and row[1].strip():
            seed[row[0].replace("\\n", "\n")] = row[1].replace("\\n", "\n")
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    for key in FILES:
        rows = []
        for eid, b, src, dst in entries(key):
            if bool(dst) != (kind == "done"):
                continue
            ref = re.search(r"^#: (\S+)", b, re.M)
            note = " ".join(x.strip() for x in re.findall(r"^#\.(.*)$", b, re.M))
            note = re.sub(r"(Label|Description|Option|Content) (?:of|for) the '?(.+?)'? \((\w[\w ]*)\) field in DocType '([^']+)'", r"\1:\4.\2(\3)", note)
            ctx = field(b, "msgctxt")
            where = " / ".join(x for x in (note, f"ctx={ctx}" if ctx else "") if x)
            path = re.sub(r":\d+$", "", ref[1]) if ref else ""
            rows.append((path, [eid, where or path, src, dst or seed.get(src, "")]))
        rows.sort(key=lambda r: r[0])  # 같은 화면의 문구를 한 묶음에 모읍니다.
        for n in range(0, len(rows), size):
            text = "\n".join("\t".join(flat(c) for c in r) for _, r in rows[n : n + size])
            (out / f"{kind}-{key}-{n // size + 1:02}.tsv").write_text(text + "\n", encoding="utf-8")
        print(key, kind, len(rows))


def apply(paths):
    new, bad = {}, 0
    for p in paths:
        for no, line in enumerate(Path(p).read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            eid, sep, text = line.partition("\t")
            if not sep or not re.fullmatch(r"[FEH]\d+", eid) or not text.strip():
                print(f"{p}:{no} 형식 오류: {line[:80]}")
                bad += 1
                continue
            new[eid] = unescape(text)
    done = 0
    for key, path in FILES.items():
        blocks = load(key)
        for eid, b, src, _ in entries(key):
            if eid not in new:
                continue
            text = new.pop(eid)
            if err := problems(src, text):
                print(eid, "; ".join(err), "|", flat(src)[:90], "=>", flat(text)[:90])
                bad += 1
                continue
            tail = "\n" if b.endswith("\n") else ""
            blocks[int(eid[1:])] = b[: re.search(r"^msgstr ", b, re.M).start()] + render(text) + tail
            done += 1
        path.write_text("\n\n".join(blocks), encoding="utf-8", newline="\n")
    for eid in new:
        print("없는 ID", eid)
    print(f"반영 {done}, 제외 {bad + len(new)}")


def sync():
    """main.pot에 새로 생긴 항목을 ko.po에 추가하고 사라진 항목을 뺍니다."""
    for key, path in FILES.items():
        def ident(b):
            return field(b, "msgctxt"), field(b, "msgid")

        head, *old = load(key)
        old = {ident(b): b.rstrip("\n") for b in old if re.search(r"^msgid ", b, re.M)}
        blocks, added = [], 0
        for b in (ROOT / "pot" / path.name).with_suffix(".pot").read_text(encoding="utf-8").split("\n\n")[1:]:
            if not re.search(r"^msgid ", b, re.M):
                continue
            k = ident(b)
            if k not in old:
                notes = "\n".join(x for x in b.splitlines() if x.startswith("#"))
                ctx = f"msgctxt {render(k[0])[7:]}\n" if k[0] else ""
                old[k] = f"{notes}\n{ctx}msgid {render(k[1])[7:]}\nmsgstr \"\""
                added += 1
            blocks.append(old.pop(k))
        # 원문 목록에는 없지만 앱 문맥에 맞게 직접 추가한 항목은 남깁니다.
        blocks += [b for b in old.values() if KEEP in b]
        print(f"{key}: 추가 {added}, 삭제 {sum(KEEP not in b for b in old.values())}")
        path.write_text("\n\n".join([head, *blocks]) + "\n\n", encoding="utf-8", newline="\n")


def check():
    failed = 0
    for key in FILES:
        total = empty = 0
        for eid, _, src, dst in entries(key):
            total += 1
            if not dst:
                empty += bool(src.strip())
            elif err := problems(src, dst):
                failed += 1
                print(eid, "; ".join(err), "|", flat(src)[:90], "=>", flat(dst)[:90])
        print(f"{key}: 전체 {total}, 미번역 {empty}")
    print("검사 오류", failed)
    return failed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd, *args = sys.argv[1:] or ["check"]
    if cmd == "export":
        export(args[0], args[1], int(args[2]))
    elif cmd == "apply":
        apply(args)
    elif cmd == "sync":
        sync()
    else:
        sys.exit(bool(check()))
