#!/usr/bin/env python3
"""agent-ready: static checks that a repo, file or URL is readable by AI agents. Stdlib only.

  check.py PATH_OR_URL   report findings; exit 1 on HIGH
  check.py --hook        Claude Code PreToolUse hook: before `git push`, scan the repo; exit 2 (block) on HIGH
  check.py --selftest
"""
import json, os, re, subprocess, sys, urllib.error, urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

MAX_BYTES = 100_000          # ~25k tokens: fetchers/summarisers truncate past this
LONG_SECTION_WORDS = 1500
MAX_FILES = 800              # keeps the push hook fast on big repos
CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".go", ".rb", ".rs", ".php"}
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".next", "vendor", "__pycache__", ".venv", "venv"}
ENV_RE = re.compile(r"""process\.env\.([A-Z][A-Z0-9_]+)|os\.(?:environ\[|environ\.get\(|getenv\()\s*['"]([A-Z][A-Z0-9_]+)"""
                    r"""|import\.meta\.env\.([A-Z][A-Z0-9_]+)|os\.Getenv\("([A-Z][A-Z0-9_]+)|ENV\[['"]([A-Z][A-Z0-9_]+)""")
IGNORE_ENV = {"NODE_ENV", "HOME", "PATH", "PORT", "CI", "DEBUG", "PWD", "USER", "TMPDIR", "TEMP", "APPDATA",
              "MODE", "DEV", "PROD", "SSR", "BASE_URL"}
PUSH_RE = re.compile(r"""\bgit\b(?:\s+-[cC]\s+(?:"[^"]*"|'[^']*'|\S+)|\s+--?[\w-]+(?:=\S+)?)*\s+push\b""")
CD_RE = re.compile(r"""(?:\bcd|\bset-location|\bpush-location|\bsl)\s+(?:-(?:literal)?path\s+)?("[^"]+"|'[^']+'|[^\s;&|]+)"""
                   r"""|\bgit\s+-C\s+("[^"]+"|'[^']+'|\S+)""", re.I)
SEV = {"HIGH": 0, "MED": 1, "LOW": 2}
SPLIT = "split it so chunks stand alone"


def check_md(text, where):
    out, lines = [], text.splitlines()
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        out.append(("MED", where, f"{len(text.encode()) // 1000}KB: agents may truncate or summarise it silently; split the page"))
    prev = words = sections = 0
    sec_line, in_code, cols0 = 1, False, None
    for i, line in enumerate(lines, 1):
        s = line.strip()
        if s.startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = re.match(r"(#{1,6})\s", line)
        if m:
            lvl = len(m.group(1))
            if prev and lvl > prev + 1:
                out.append(("MED", f"{where}:{i}", f"heading jumps H{prev} -> H{lvl}; chunkers lose the hierarchy"))
            if words > LONG_SECTION_WORDS:
                out.append(("LOW", f"{where}:{sec_line}", f"{words}-word section with no subheading; {SPLIT}"))
            prev, words, sec_line, cols0, sections = lvl, 0, i, None, sections + 1
            continue
        words += len(s.split())
        if s.startswith("|"):
            cols = len(re.split(r"(?<!\\)\|", s.strip("|")))
            if cols0 is None:
                cols0 = cols
            elif cols != cols0:
                out.append(("MED", f"{where}:{i}", f"table row has {cols} cells, header {cols0}: unescaped '|' truncates cells"))
        else:
            cols0 = None
    if words > LONG_SECTION_WORDS:
        out.append(("LOW", f"{where}:{sec_line}", f"{words}-word section with no subheading; {SPLIT}"))
    dep = re.compile(r"\bdeprecated\b|\blegacy\b|no longer supported", re.I)
    if sections >= 3 and dep.search("\n".join(lines[:15])) and not dep.search("\n".join(lines[15:])):
        out.append(("LOW", where, "deprecation note only at the top; repeat it in each affected section (chunks lose the banner)"))
    return out


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text, self.heads, self.skip, self.scripts, self.tabs = [], [], 0, 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
            self.scripts += tag == "script"
        elif re.fullmatch(r"h[1-6]", tag):
            self.heads.append((int(tag[1]), self.getpos()[0]))
        if dict(attrs).get("role") == "tab":
            self.tabs += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, d):
        if not self.skip:
            self.text.append(d)


def check_html(html, where, js_sev="MED"):
    p = _Page()
    try:
        p.feed(html)
    except Exception as e:
        return [("LOW", where, f"could not parse HTML: {e}")]
    text, out, prev = " ".join(p.text), [], 0
    if p.scripts and len(text.split()) < 50:
        out.append((js_sev, where, f"near-empty without JavaScript ({len(text.split())} words): agents fetching raw HTML see nothing. Server-render or ship a .md copy"))
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        out.append(("MED", where, f"page text over 100KB: agents may truncate it silently; {SPLIT}"))
    for lvl, line in p.heads:
        if prev and lvl > prev + 1:
            out.append(("MED", f"{where}:{line}", f"heading jumps H{prev} -> H{lvl}; chunkers lose the hierarchy"))
        prev = lvl
    if p.tabs:
        out.append(("MED", where, f"{p.tabs} role=tab elements: inactive panels are often dropped in HTML->Markdown; give each a headed section"))
    return out


def _git(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, timeout=15)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _read(p):
    try:
        return Path(p).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def check_repo(root):
    root = Path(root)
    listed = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    files = [root / f for f in listed.split("\0") if f] if listed is not None else [p for p in root.rglob("*") if p.is_file()]
    files = [f for f in files if not SKIP_DIRS & set(f.relative_to(root).parts)][:MAX_FILES]
    top = {n.lower() for n in os.listdir(root)}
    out = []
    if not any(n.startswith("readme") for n in top):
        out.append(("HIGH", str(root), "no README at repo root: agents have no entry point"))
    if not top & {"agents.md", "claude.md", "llms.txt"}:
        out.append(("LOW", str(root), "no AGENTS.md / llms.txt: add a short index of key files, setup and commands"))
    used = {}
    for f in files:
        if f.suffix.lower() in CODE_EXT:
            for m in ENV_RE.finditer(_read(f)):
                name = next(g for g in m.groups() if g)
                if name not in IGNORE_ENV:
                    used.setdefault(name, f.relative_to(root).as_posix())
    if used:
        docs = " ".join(_read(root / n) for n in os.listdir(root)
                        if re.match(r"(readme|agents|claude|contributing)|\.env\.(example|sample|template)", n.lower()))
        out += [("MED", src, f"env var {n} used in code but not in README/.env.example; agents will guess it")
                for n, src in sorted(used.items()) if n not in docs]
    for f in files:
        rel, ext = f.relative_to(root).as_posix(), f.suffix.lower()
        if ext in (".md", ".mdx"):
            out += check_md(_read(f), rel)
        elif ext in (".html", ".htm"):
            out += check_html(_read(f), rel)
    return out


def _fetch(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "agent-ready-check"}), timeout=15) as r:
            return r.status, r.read(2_000_000).decode("utf-8", "replace"), r.headers.get("content-type", "")
    except urllib.error.HTTPError as e:
        return e.code, "", ""
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e), ""


def check_url(url):
    status, body, ctype = _fetch(url)
    if status != 200:
        return [("HIGH", url, f"fetch failed ({status or body})")]
    md = "markdown" in ctype
    out = check_md(body, url) if md else check_html(body, url, js_sev="HIGH")
    u = urlparse(url)
    if _fetch(f"{u.scheme}://{u.netloc}/llms.txt")[0] != 200:
        out.append(("MED", url, "no /llms.txt at site root: agents hit more 404s finding the right pages"))
    if not md and _fetch(url.rstrip("/") + ".md")[0] != 200:
        out.append(("LOW", url, "no .md copy at URL + '.md': agents get cleaner text from Markdown than converted HTML"))
    return out


def report(findings, limit=40):
    findings = sorted(findings, key=lambda x: SEV[x[0]])
    lines = [f"[{s}] {w}: {m}" for s, w, m in findings[:limit]]
    if len(findings) > limit:
        lines.append(f"... and {len(findings) - limit} more")
    n = {k: sum(f[0] == k for f in findings) for k in SEV}
    return "\n".join(lines + [f"agent-ready: {n['HIGH']} high, {n['MED']} med, {n['LOW']} low"])


def _winpath(p):
    if os.name == "nt" and p.startswith("/"):  # Git Bash path (/c/..., /tmp/...)
        try:
            return subprocess.run(["cygpath", "-m", p], capture_output=True, text=True, timeout=5).stdout.strip() or p
        except (OSError, subprocess.TimeoutExpired):
            pass
    return p


def hook():
    try:
        data = json.load(sys.stdin.buffer)
        cmd = str(((data if isinstance(data, dict) else {}).get("tool_input") or {}).get("command") or "")
        push = PUSH_RE.search(cmd)
        if not push or "AGENT_READY_SKIP" in cmd:
            return 0
        cwd = data.get("cwd") or os.getcwd()
        for m in CD_RE.finditer(cmd[:push.end()]):
            cwd = os.path.join(cwd, _winpath(os.path.expanduser((m.group(1) or m.group(2)).strip("\"'"))))
        root = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip()
        findings = check_repo(Path(root)) if root else []
    except Exception:  # never break the user's shell over a lint
        return 0
    if any(f[0] == "HIGH" for f in findings):  # quiet unless blocking
        print(report(findings, 20) + "\n\nPush blocked by agent-ready. Fix the HIGH items, or if the user accepts "
              "them, rerun with AGENT_READY_SKIP=1 in the command.", file=sys.stderr)
        return 2
    return 0


def selftest():
    msgs = [m for _, _, m in check_md("# A\n### B\n| a | b |\n|---|---|\n| 1 | 2 | 3 |\n", "t")]
    assert any("H1 -> H3" in m for m in msgs) and any("header 2" in m for m in msgs), msgs
    assert not check_md("# A\n## B\ntext\n```\nx | y\n```\n| a \\| b | c |\n|---|---|\n", "t")
    spa = "<html><body><div id=root></div><script src=a.js></script></body></html>"
    assert check_html(spa, "t", js_sev="HIGH")[0][0] == "HIGH"
    assert not check_html("<h1>A</h1><h2>B</h2><p>" + "word " * 60 + "</p>", "t")
    for c in ("git push origin main", 'cd x && git -C "a b" push', "git -c a=b push --force"):
        assert PUSH_RE.search(c), c
    for c in ("git status", "git stash push", 'git commit -m "push fix"'):
        assert not PUSH_RE.search(c), c
    assert [m.group(1) for m in CD_RE.finditer("Set-Location -Path 'C:/x y'; git push")] == ["'C:/x y'"]
    print("selftest ok")
    return 0


def main(argv):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    if argv[:1] == ["--hook"]:
        return hook()
    if argv[:1] == ["--selftest"]:
        return selftest()
    if not argv:
        print(__doc__)
        return 1
    t = argv[0]
    if t.startswith(("http://", "https://")):
        findings = check_url(t)
    elif not Path(t).exists():
        print(f"agent-ready: path not found: {t}")
        return 1
    elif Path(t).is_dir():
        findings = check_repo(t)
    else:
        findings = (check_md if Path(t).suffix.lower() in (".md", ".mdx") else check_html)(_read(t), t)
    print(report(findings) if findings else "agent-ready: no findings")
    return 1 if any(f[0] == "HIGH" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
