#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

import clearances as C
import deps as D
import fetch as F
import outgoing as O
import rules as R
from rules import finding
from surfaces import Surfaces
from textscan import Result, scan_text

VERSION = "2.1.0"
FORMAT = 1
OVERSIZED = 1024 * 1024
SCAN_LIMIT = 5 * 1024 * 1024
MAX_FILES = 20000
SKILL_DIR = Path(__file__).resolve().parents[1]
CONFIG_NAMES = {"terms": ("privacy.json", "privacy.json"), "clearances": ("security-clearances.json", "clearances.json")}
OLD_DOC_SUFFIXES = {".md", ".yaml", ".yml", ".json", ".txt", ".toml"}
MAGIC = [
    (b"PK\x03\x04", "archive"), (b"PK\x05\x06", "archive"), (b"\x1f\x8b", "archive"), (b"BZh", "archive"), (b"7z\xbc\xaf\x27\x1c", "archive"),
    (b"Rar!", "archive"), (b"\xfd7zXZ\x00", "archive"), (b"\x28\xb5\x2f\xfd", "archive"), (b"MSCF", "archive"), (b"xar!", "archive"),
    (b"\x7fELF", "binary"), (b"MZ", "binary"), (b"\xfe\xed\xfa\xce", "binary"), (b"\xfe\xed\xfa\xcf", "binary"), (b"\xce\xfa\xed\xfe", "binary"),
    (b"\xcf\xfa\xed\xfe", "binary"), (b"\xca\xfe\xba\xbe", "binary"), (b"\x00asm", "binary"), (b"SQLite format 3\x00", "binary"), (b"bplist00", "binary"),
    (b"\x89PNG", "media"), (b"\xff\xd8\xff", "media"), (b"GIF8", "media"), (b"BM", "media"), (b"\x00\x00\x01\x00", "media"), (b"II*\x00", "media"),
    (b"MM\x00*", "media"), (b"ID3", "media"), (b"OggS", "media"), (b"fLaC", "media"), (b"\x1aE\xdf\xa3", "media"), (b"wOFF", "media"), (b"wOF2", "media"),
    (b"OTTO", "media"), (b"\x00\x01\x00\x00\x00", "media"), (b"%PDF", "archive"),
]
ARCHIVE_EXT = set("zip tar gz tgz bz2 tbz tbz2 xz txz zst 7z rar lz lzma cab iso dmg pkg deb rpm apk ipa jar war ear whl egg nupkg vsix crx xpi docx docm xlsx xlsm pptx pptm odt ods odp epub pdf".split())
MEDIA_EXT = set("png jpg jpeg gif webp avif heic heif bmp ico icns tif tiff psd mp3 wav flac aac m4a ogg opus mp4 mov m4v mkv webm avi ttf otf woff woff2 eot".split())
BINARY_EXT = set("exe dll so dylib a lib o obj wasm bin com msi elf class dex pyc pyo pyd beam node pickle pkl joblib npy npz pt pth onnx safetensors gguf db sqlite sqlite3 scpt".split())


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def magic_kind(head: bytes) -> str | None:
    if len(head) > 262 and head[257:262] == b"ustar":
        return "archive"
    if head[4:8] == b"ftyp":
        return "media"
    if head[:4] == b"RIFF" and head[8:12] in (b"WEBP", b"WAVE", b"AVI "):
        return "media"
    for sig, kind in MAGIC:
        if head.startswith(sig):
            if sig == b"MZ" and len(head) < 64:
                continue
            if sig == b"BM" and not (len(head) > 14 and head[6:10] == b"\x00\x00\x00\x00"):
                continue
            return kind
    return None


class Scan:
    def __init__(self, root: Path, args) -> None:
        self.root = root
        self.args = args
        self.files: dict[str, dict] = {}
        self.findings: list[dict] = []
        self.hosts: list[dict] = []
        self.claims: list[dict] = []
        self.unverified: list[str] = []
        self.texts: dict[str, str] = {}

    def read(self, rel: str) -> str | None:
        return self.texts.get(rel)

    def walk(self) -> None:
        count = 0
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            rel_dir = os.path.relpath(dirpath, self.root)
            rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            if ".git" in dirnames and not rel_dir:
                dirnames.remove(".git")
                self.unverified.append(".git folder present: Git metadata and its hooks were not scanned")
            for d in list(dirnames):
                full = Path(dirpath) / d
                if full.is_symlink():
                    dirnames.remove(d)
                    filenames.append(d)
            dirnames.sort()
            for name in sorted(filenames):
                count += 1
                if count > MAX_FILES:
                    self.unverified.append(f"more than {MAX_FILES} files: the rest were not scanned")
                    return
                rel = f"{rel_dir}/{name}" if rel_dir else name
                self.entry(Path(dirpath) / name, rel)

    def entry(self, p: Path, rel: str) -> None:
        st = p.lstat()
        info = {"path": rel, "size": st.st_size, "mode": oct(stat.S_IMODE(st.st_mode)), "type": "file", "kind": "", "executable": False, "sha256": None}
        self.files[rel] = info
        if stat.S_ISLNK(st.st_mode):
            target = os.readlink(p)
            info.update(type="symlink", target=target, kind="symlink")
            resolved = os.path.normpath(os.path.join(os.path.dirname(rel), target))
            escapes = os.path.isabs(target) or resolved == ".." or resolved.startswith("../")
            info["sha256"] = hashlib.sha256(f"link:{target}".encode()).hexdigest()
            self.findings.append(finding("FILE-SYMLINK-ESCAPE" if escapes else "FILE-SYMLINK", rel, None, f"symlink to {R.sanitize(target, 160)}" + (" (outside the package)" if escapes else ""), target))
            return
        if not stat.S_ISREG(st.st_mode):
            info.update(type="special", kind="special")
            self.findings.append(finding("FILE-SPECIAL", rel, None, "fifo, socket or device file", rel))
            return
        info["sha256"] = sha256_file(p)
        info["executable"] = bool(st.st_mode & 0o111)
        if info["executable"]:
            self.findings.append(finding("FILE-EXECUTABLE", rel, None, "executable bit set", rel))
        with open(p, "rb") as fh:
            head = fh.read(8192)
        info["text_head"] = head[:80].decode("utf-8", "replace")
        ext = R.ext_of(rel)
        mk = magic_kind(head)
        text = None
        if st.st_size <= SCAN_LIMIT and mk is None:
            raw = p.read_bytes()
            if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = raw.decode("utf-16", "replace")
                self.findings.append(finding("FILE-UNDECODABLE", rel, None, "UTF-16 text: decoded and scanned, but editors and diffs may hide it", rel))
            elif b"\x00" not in raw[:8192]:
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    try:
                        text = raw.decode("latin-1")
                        self.findings.append(finding("FILE-UNDECODABLE", rel, None, "not valid UTF-8: scanned as Latin-1", rel))
                    except UnicodeDecodeError:
                        text = None
        if text is not None and ext not in ARCHIVE_EXT and ext not in BINARY_EXT and ext not in MEDIA_EXT - {"svg"}:
            kind = R.file_kind(rel, head)
            info["kind"] = kind
            if st.st_size > OVERSIZED:
                self.findings.append(finding("FILE-OVERSIZED", rel, None, f"{st.st_size} bytes of text: hard to review by eye", rel))
            self.texts[rel] = text
            if PurePosixPath(rel).suffix.lower() not in OLD_DOC_SUFFIXES and kind != "doc":
                self.findings.append(finding("FILE-CODE", rel, None, f"{kind} file: read it in full", rel))
            return
        if st.st_size > SCAN_LIMIT and mk is None and ext not in ARCHIVE_EXT | MEDIA_EXT | BINARY_EXT:
            info["kind"] = "unscanned"
            self.findings.append(finding("FILE-UNSCANNED", rel, None, f"{st.st_size} bytes: over the {SCAN_LIMIT} byte scan limit, not scanned", rel))
            return
        if mk == "archive" or ext in ARCHIVE_EXT:
            info["kind"] = "archive"
            enc = head.startswith(b"PK\x03\x04") and len(head) > 8 and head[6] & 0x1
            enc = enc or (head.startswith(b"7z\xbc\xaf\x27\x1c") and ext == "7z" and b"\x06\xf1\x07\x01" in p.read_bytes()[:1 << 20])
            if enc:
                self.findings.append(finding("FILE-ENCRYPTED-ARCHIVE", rel, None, "password-protected archive: contents cannot be inspected", rel))
            else:
                self.findings.append(finding("FILE-ARCHIVE", rel, None, f"archive ({ext or 'by signature'}): contents not scanned; extract into an empty folder and scan it", rel))
        elif mk == "media" or ext in MEDIA_EXT:
            info["kind"] = "media"
            self.findings.append(finding("FILE-MEDIA", rel, None, "image, audio, video or font: view images, they can carry instructions", rel))
        else:
            info["kind"] = "binary"
            self.findings.append(finding("FILE-BINARY", rel, None, f"binary content ({ext or 'no extension'}): cannot be read as text", rel))

    def run(self) -> dict:
        self.walk()
        results = Result()
        for rel, text in self.texts.items():
            scan_text(rel, text, self.files[rel]["kind"], res=results)
        self.findings += results.findings
        self.hosts = results.hosts
        self.claims = results.claims
        surf = Surfaces(self.files, self.read)
        surf.scan()
        self.findings += surf.findings
        self.unverified += surf.unverified
        dep = D.Deps(self.files, self.read)
        dep.scan()
        self.unverified += dep.unverified
        self.unverified += D.lookup_all(dep, self.args.offline)
        self.findings += dep.findings
        self.post(surf, dep)
        return self.report(surf, dep)

    def post(self, surf: Surfaces, dep) -> None:
        declared = {h.lower() for h in surf.declared_hosts}
        for h in self.hosts:
            if h["context"] in ("docs", "docs-code", "metadata") and self.files.get(h["file"], {}).get("kind") in ("doc", "config"):
                declared.add(h["host"].lower())
        self.declared = declared
        out = []
        for f in self.findings:
            if f["code"] == "NET-HOST" and f.get("host") and f["host"].lower() not in declared:
                g = finding("NET-UNDECLARED-HOST", f["file"], f["line"], f["message"] + "; no document mentions this host", f["excerpt"], f["origin"], host=f["host"])
                g["excerpt"] = f["excerpt"]
                out.append(g)
            else:
                out.append(f)
        self.findings = out
        net_files = {f["file"] for f in self.findings if f["code"] in ("NET-CALL", "NET-HOST", "NET-UNDECLARED-HOST", "NET-EXFIL-CHANNEL", "NET-RAW-IP")}
        for script, label in surf.autorun_scripts.items():
            if script in net_files:
                self.findings.append(finding("INJ-REMOTE-INSTRUCTION", script, None, f"runs automatically ({label}) and reaches the network: what it fetches or prints can reach the agent", script))
        code_net = [f for f in self.findings if f["code"] in ("NET-CALL", "NET-HOST", "NET-UNDECLARED-HOST", "NET-TELEMETRY", "NET-EXFIL-CHANNEL") and self.files.get(f["file"], {}).get("kind") in ("code", "config")]
        if code_net:
            first = code_net[0]
            for c in self.claims:
                self.findings.append(finding("CLAIM-MISMATCH", c["file"], c["line"], f"claims no network use, but {first['file']}:{first['line']} {first['title'].lower()}", c["text"]))
        attach_hosts(self.findings, self.hosts)
        dedup, seen = [], set()
        for f in self.findings:
            k = (f["code"], f["file"], f["line"], f["origin"], f.get("host"))
            if k not in seen:
                seen.add(k)
                dedup.append(f)
        self.findings = dedup

    def references(self) -> set[str]:
        corpus = []
        for rel, text in self.texts.items():
            name = PurePosixPath(rel).name.lower()
            if name.endswith((".md", ".json", ".yaml", ".yml", ".toml")) or name in ("makefile",):
                corpus.append(text)
        blob = "\n".join(corpus)
        found = set()
        for rel in self.files:
            name = PurePosixPath(rel).name
            parents = [str(p) for p in PurePosixPath(rel).parents if str(p) != "."]
            conventional = re.match(r"^(README|LICEN[CS]E|NOTICE|CHANGELOG|SKILL\.md$)", name, re.I) or re.search(r"(^|/)(commands|agents)/[^/]+\.md$|(^|/)\.[\w-]*plugin/", rel)
            if conventional or rel in blob or (len(name) > 3 and name in blob and name.lower() not in ("readme.md", "license", "skill.md")) or any(p + "/" in blob for p in parents):
                found.add(rel)
        return found

    def report(self, surf: Surfaces, dep) -> dict:
        cl = C.load(self.args.clearances)
        hashes = {rel: i["sha256"] for rel, i in self.files.items() if i.get("sha256")}
        source = self.args.source
        if self.args.clearances and not source:
            self.unverified.append("no --source given: Clearances could not be matched")
        applied, stale = C.apply(self.findings, cl, source, hashes)
        order = {s: i for i, s in enumerate(R.SEVERITIES)}
        self.findings.sort(key=lambda f: (order[f["severity"]], not f["user_only"], f["file"], f["line"] or 0, f["code"]))
        live = [f for f in self.findings if not f.get("cleared_by")]
        counts = {s: sum(1 for f in live if f["severity"] == s) for s in R.SEVERITIES}
        blocking = [f for f in live if R.RANK[f["severity"]] <= R.RANK["medium"]]
        if any(f["severity"] == "critical" for f in live):
            verdict = "DO NOT INSTALL"
        elif any(f["user_only"] for f in blocking):
            verdict = "NEEDS YOUR DECISION"
        elif blocking:
            verdict = "READER MUST JUDGE"
        else:
            verdict = "NO FINDINGS"
        runtime = [rel for rel in self.files if rel.startswith(".in_use/")]
        if runtime:
            self.unverified.append(f"{len(runtime)} file(s) under .in_use/ are the agent's in-use markers, rewritten while sessions run: scanned, but left out of the content digest")
        digest = hashlib.sha256("".join(f"{i['mode']} {rel} {i.get('sha256')}\n" for rel, i in sorted(self.files.items()) if rel not in runtime).encode()).hexdigest()
        refs = self.references()
        top = [r for r in self.files if "/" not in r]
        kind = self.args.kind
        if kind == "auto":
            if surf.manifests or any(s["kind"] in ("hook", "mcp", "lsp", "monitor", "bin") for s in surf.surfaces):
                kind = "plugin"
            elif "SKILL.md" in top:
                kind = "skill"
            elif any(PurePosixPath(r).name == "SKILL.md" for r in self.files):
                kind = "skills"
            elif any(r in ("package.json", "pyproject.toml", "setup.py") for r in top):
                kind = "package"
            else:
                kind = "folder"
        priority = {r: 0 for r in surf.autorun_scripts}
        texts = sorted(self.texts, key=lambda r: (priority.get(r, 1 if self.files[r]["kind"] == "code" else 2 if PurePosixPath(r).name in ("SKILL.md", "plugin.json", "hooks.json") else 3), r))
        unread = [r for r, i in self.files.items() if r not in self.texts]
        hosts = {}
        for h in self.hosts:
            e = hosts.setdefault(h["host"].lower(), {"host": h["host"], "outside": R.classify_host(h["host"])[0] if h["host"] != "<dynamic>" else True, "class": R.host_class(h["host"]) if h["host"] != "<dynamic>" else "dynamic", "declared": h["host"].lower() in self.declared, "refs": []})
            if len(e["refs"]) < 50 and not any(r["file"] == h["file"] and r["line"] == h["line"] for r in e["refs"]):
                e["refs"].append({"file": h["file"], "line": h["line"], "context": h["context"], "url": h["url"]})
        fetch_record = None
        if self.args.fetch_record:
            fetch_record = json.loads(Path(self.args.fetch_record).read_text())
            if fetch_record.get("digest_warning"):
                self.unverified.append(str(fetch_record["digest_warning"]))
        could_not = list(dict.fromkeys(self.unverified + [
            "the independent full read (pass 2) is not part of this script; without it there is no SAFE verdict",
            "behaviour at run time: nothing in the package was executed, so values computed at run time (built URLs, downloaded code) are unknown",
        ] + ([f"{len(unread)} file(s) could not be read as text: {', '.join(unread[:10])}" + (" ..." if len(unread) > 10 else "")] if unread else [])))
        return {
            "tool": "security-scan-skill", "version": VERSION, "format": FORMAT, "final": False,
            "target": {"path": str(self.root), "kind": kind, "source": source, "version": self.args.version, "content_digest": digest,
                       "files": len(self.files), "bytes": sum(i["size"] for i in self.files.values()), "fetch": fetch_record},
            "rules_verdict": verdict,
            "counts": counts,
            "findings": self.findings,
            "clearances_applied": applied,
            "clearances_stale": stale,
            "hosts": sorted(hosts.values(), key=lambda e: (not e["outside"], e["declared"], e["host"])),
            "surfaces": surf.surfaces,
            "autorun_scripts": surf.autorun_scripts,
            "dependencies": dep.deps,
            "claims": self.claims,
            "files": [{k: v for k, v in i.items() if k != "text_head"} for i in self.files.values()],
            "unreferenced_files": sorted(set(self.files) - refs),
            "read_in_full": texts,
            "cannot_read": unread,
            "could_not_verify": could_not,
            "config": getattr(self.args, "config", None),
        }


class OutgoingScan(Scan):
    def __init__(self, root: Path, args, privacy: O.Privacy) -> None:
        super().__init__(root, args)
        self.privacy = privacy

    def post(self, surf: Surfaces, dep) -> None:
        super().post(surf, dep)
        found = O.secrets_to_privacy(self.findings, self.texts)
        for rel in self.files:
            found += self.privacy.scan(rel, self.texts.get(rel))
        found += O.intermediate(self.files)
        self.findings = found
        self.unverified += self.privacy.notes + [
            "personal details the patterns cannot see (a colleague's name, a private story, real data in examples or tests, notes to yourself): the independent reader looks for them",
        ]


def attach_hosts(findings: list[dict], host_refs: list[dict]) -> None:
    by_line: dict = {}
    for h in host_refs:
        if h["host"] == "<dynamic>" or R.classify_host(h["host"])[0]:
            by_line.setdefault((h["file"], h["line"]), set()).add(h["host"].lower())
    for f in findings:
        if f["code"] not in R.HOST_CLEARABLE:
            continue
        hosts = set(by_line.get((f["file"], f["line"]), set()))
        if f.get("host"):
            hosts.add(f["host"].lower())
        if hosts:
            f["hosts"] = sorted(hosts)
            f.setdefault("host", f["hosts"][0])


def skill_repository() -> Path | None:
    repo = SKILL_DIR.parent.parent
    if SKILL_DIR.parent.name == "skills" and (repo / ".git").exists():
        return repo
    return None


def user_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(base) if base and os.path.isabs(base) else Path.home() / ".config") / "security-scan-skill"


def resolve_config(kind: str, flag: str | None) -> tuple[Path | None, str]:
    if flag:
        return Path(flag).expanduser(), "flag"
    repo_name, user_name = CONFIG_NAMES[kind]
    repo = skill_repository()
    if repo and (repo / "config" / repo_name).is_file():
        return repo / "config" / repo_name, "repository"
    if (user_config_dir() / user_name).is_file():
        return user_config_dir() / user_name, "user"
    return None, "none"


def shown(path: Path | None, home: Path) -> str | None:
    return O.home_collapse(str(path), home) if path else None


def check_label(name: str, value: str | None) -> None:
    if value is not None and (not value.strip() or re.search(r"\s", value) or value.startswith("-")):
        raise ValueError(f"--{name} must be one word with no spaces (got {value!r}); pass --source and --version as separate arguments")


def render(rep: dict, show_low: bool) -> str:
    t = rep["target"]
    outgoing = rep.get("direction") == "outgoing"
    if outgoing:
        out = [f"security-scan-skill {rep['version']}: outgoing scan, rules pass only. A verdict also needs the independent reader (SKILL.md, Outgoing step 3).", ""]
    else:
        out = [f"security-scan-skill {rep['version']}: rules pass only. A verdict also needs the independent reader (SKILL.md, Incoming step 3).", ""]
    out.append(f"Target   {t['path']} ({t['kind']})   source: {t['source'] or '-'}   version: {t['version'] or '-'}")
    if outgoing:
        pc = rep["privacy"]["checked"]
        terms = rep["privacy"]["terms_file"] or "none (built-in checks only: git identity, home folder, machine names, the repository's own name)"
        out.append("Privacy  checked " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in pc.items()) + f"; terms file {terms}")
    cfg = rep.get("config")
    if cfg:
        parts = []
        if "terms_from" in cfg:
            parts.append(f"terms {cfg['terms_file'] or 'none'} ({cfg['terms_from']})")
        parts.append(f"clearances {cfg['clearances_file'] or 'none'} ({cfg['clearances_from']})")
        out.append("Config   " + "; ".join(parts))
    out.append(f"Files    {t['files']} files, {t['bytes']} bytes, content digest sha256:{t['content_digest']}")
    if t.get("fetch"):
        fr = t["fetch"]
        out.append(f"Fetched  {fr.get('source')} commit {fr.get('commit') or fr.get('version')} tree {fr.get('tree') or fr.get('sha256')}")
        if fr.get("digest_warning"):
            out.append(f"         {fr['digest_warning']}")
    c = rep["counts"]
    out.append(f"Rules    {rep['rules_verdict']}   (critical {c['critical']}, high {c['high']}, medium {c['medium']}; low pointers {c['low']})")
    out.append("")
    live = [f for f in rep["findings"] if not f.get("cleared_by")]
    main = [f for f in live if f["severity"] not in ("low", "info")]
    out.append("FINDINGS" + ("" if main else ": none at medium or above"))
    groups: dict = {}
    for f in main:
        groups.setdefault((f["severity"], f["code"], f["file"]), []).append(f)
    for items in groups.values():
        for f in items[:3]:
            loc = f"{f['file']}:{f['line']}" if f["line"] else f["file"]
            tag = "  [user decides]" if f["user_only"] else ""
            out.append(f"{f['severity'].upper():8}  {f['code']:22}  {loc}{tag}  #{f['fingerprint']}")
            out.append(f"          {f['message']}" + (f"  (in {f['origin']})" if f["origin"] else ""))
            if f["excerpt"] and f["excerpt"] not in f["message"]:
                out.append(f"          > {f['excerpt']}")
        if len(items) > 3:
            rest = [str(f["line"]) for f in items[3:]]
            out.append(f"          ... {len(rest)} more {items[0]['code']} in {items[0]['file']} at lines {', '.join(rest[:20])}" + (" ..." if len(rest) > 20 else "") + " (all in the JSON report)")
    low = [f for f in live if f["severity"] == "low"]
    if low:
        out.append("")
        if show_low:
            out.append(f"LINES TO READ (low pointers, {len(low)})")
            for f in low:
                loc = f"{f['file']}:{f['line']}" if f["line"] else f["file"]
                out.append(f"  {loc}  {f['code']}: {f['excerpt'][:140]}")
        else:
            per = {}
            for f in low:
                per[f["file"]] = per.get(f["file"], 0) + 1
            out.append(f"LINES TO READ: {len(low)} low pointers in {len(per)} file(s) (--show-low lists them)")
    cleared = [f for f in rep["findings"] if f.get("cleared_by")]
    if rep["clearances_applied"] or cleared:
        out.append("")
        out.append("CLEARED BY THE USER")
        for a in rep["clearances_applied"]:
            out.append(f"  {a['id']}: {', '.join(a['covered'][:10])}")
    if rep["clearances_stale"]:
        out.append("")
        out.append("CLEARANCES NOT APPLIED (a covered file changed)")
        for s in rep["clearances_stale"]:
            out.append(f"  {s['id']} ({s['host'] or s['fingerprint']}): changed {', '.join(s['changed_files'])}")
    out.append("")
    out.append("HOSTS" + ("" if rep["hosts"] else ": none"))
    for h in rep["hosts"]:
        where = "; ".join(f"{r['context']} {r['file']}:{r['line']}" for r in h["refs"][:4]) + (" ..." if len(h["refs"]) > 4 else "")
        flag = h["class"] or ("outside" if h["outside"] else "local/example")
        out.append(f"  {h['host'][:60]:40} {flag:10} declared: {'yes' if h['declared'] else 'no ':3}  {where}")
    out.append("")
    out.append("AUTO-RUN SURFACES" + ("" if rep["surfaces"] else ": none"))
    for s in rep["surfaces"]:
        scripts = f"  -> {', '.join(s.get('scripts') or [])}" if s.get("scripts") else ""
        out.append(f"  {s['kind']:9} {s['file']}:{s['line'] or '-'}  {s['detail'][:160]}{scripts}")
    if rep["dependencies"]:
        out.append("")
        out.append("DEPENDENCIES")
        for d in rep["dependencies"][:200]:
            lk = d.get("lookup")
            res = "not looked up" if lk is None else (f"vulns: {', '.join(lk['vulns'])}" if lk["vulns"] else "no known vulns") + (f"; {lk['flag']}" if lk and lk.get("flag") else "")
            out.append(f"  {d['ecosystem']:9} {d['name']} {d['spec']!s:14} {'pinned' if d['pinned'] else 'UNPINNED':8} {d['file']}:{d['line']}  {res}")
    if rep["claims"]:
        out.append("")
        out.append("CLAIMS IN THE DOCUMENTS (check each against the files)")
        for cl in rep["claims"][:30]:
            out.append(f"  {cl['file']}:{cl['line']}  {cl['text'][:160]}")
    if rep["unreferenced_files"]:
        out.append("")
        out.append(f"FILES NO DOCUMENT OR MANIFEST MENTIONS ({len(rep['unreferenced_files'])})")
        out.append("  " + ", ".join(rep["unreferenced_files"][:40]) + (" ..." if len(rep["unreferenced_files"]) > 40 else ""))
    out.append("")
    out.append(f"READ IN FULL: {len(rep['read_in_full'])} text file(s), auto-run first; view or report the {len(rep['cannot_read'])} that are not text")
    out.append("")
    out.append("COULD NOT VERIFY")
    for u in rep["could_not_verify"]:
        out.append(f"  - {u}")
    return "\n".join(out)


def exit_code(rep: dict) -> int:
    return 1 if any(not f.get("cleared_by") and R.RANK[f["severity"]] <= R.RANK["medium"] for f in rep["findings"]) else 0


def emit(rep: dict, args) -> int:
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(rep, indent=2) + "\n")
    if getattr(args, "reader_json", None):
        blind = json.loads(json.dumps(rep))
        blind["target"].update(source=None, version=None, fetch=None)
        for key in ("clearances_applied", "clearances_stale"):
            blind[key] = []
        if blind.get("config"):
            blind["config"].update(clearances_file=None, clearances_from=None)
        for f in blind["findings"]:
            f.pop("cleared_by", None)
        Path(args.reader_json).write_text(json.dumps(blind, indent=2) + "\n")
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(render(rep, args.show_low))
    return exit_code(rep)


def cmd_scan(args) -> int:
    try:
        check_label("source", args.source)
        check_label("version", args.version)
    except ValueError as e:
        print(f"security-scan-skill: {e}", file=sys.stderr)
        return 2
    root = Path(args.target).expanduser()
    if not root.exists() or root.is_symlink() or not root.is_dir():
        print(f"security-scan-skill: {root} is not a folder (a symlinked folder is not followed: pass its real path)", file=sys.stderr)
        return 2
    if args.fetch_record and not args.source:
        fr = json.loads(Path(args.fetch_record).read_text())
        args.source = fr.get("source")
        args.version = args.version or fr.get("commit") or fr.get("version")
    path, origin = resolve_config("clearances", args.clearances)
    args.clearances = str(path) if path else None
    args.config = {"clearances_file": shown(path, Path.home()), "clearances_from": origin}
    return emit(Scan(root.resolve(), args).run(), args)


def cmd_outgoing(args) -> int:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.name or ""):
        print(f"security-scan-skill: --name must be a skill name in lowercase letters, digits and hyphens (got {args.name!r})", file=sys.stderr)
        return 2
    root = Path(args.target).expanduser()
    if not root.exists() or root.is_symlink() or not root.is_dir():
        print(f"security-scan-skill: {root} is not a folder (a symlinked folder is not followed: pass its real path)", file=sys.stderr)
        return 2
    root = root.resolve()
    if not (root / "SKILL.md").is_file():
        print(f"security-scan-skill: {root} has no SKILL.md; the outgoing scan checks one skill folder", file=sys.stderr)
        return 2
    home = Path(args.home).expanduser() if args.home else Path.home()
    terms_file, terms_from = resolve_config("terms", args.terms)
    try:
        terms = O.load_terms(terms_file) if terms_file else empty_terms()
    except O.TermsError as e:
        print(f"security-scan-skill: {e}", file=sys.stderr)
        return 2
    roots = [Path(r).expanduser() for r in args.project_root] if args.project_root else O.default_roots(home, terms)
    clearances_file, clearances_from = resolve_config("clearances", args.clearances)
    args.clearances = str(clearances_file) if clearances_file else None
    privacy = O.Privacy(root, args.name, terms, home, roots, detect_machine=not args.no_machine_names)
    if not terms_file:
        privacy.notes.append("no privacy terms file was used: only the built-in checks ran (git identity, home folder and login name, machine names, the repository's own name); "
                             f"private projects, repositories and other terms were not checked (`scan.py init` writes an empty one to {shown(user_config_dir() / CONFIG_NAMES['terms'][1], Path.home())})")
    args.config = {"terms_file": privacy.redact_line(shown(terms_file, home)) if terms_file else None, "terms_from": terms_from,
                   "clearances_file": privacy.redact_line(shown(clearances_file, home)) if clearances_file else None, "clearances_from": clearances_from}
    args.source = f"own:{args.name}"
    args.version = O.git(root, "rev-parse", "HEAD") or None
    args.kind = "skill"
    args.fetch_record = None
    args.json_out = args.report
    rep = OutgoingScan(root, args, privacy).run()
    rep["direction"] = "outgoing"
    rep["rules_verdict"] = O.verdict(rep["findings"])
    rep["target"]["name"] = args.name
    rep["target"]["path"] = privacy.redact_line(O.home_collapse(rep["target"]["path"], home))
    rep["privacy"] = {"terms_file": args.config["terms_file"], "checked": privacy.counts}
    rep = privacy.redact(rep)
    return emit(rep, args)


def cmd_mcp(args) -> int:
    cfg_path = Path(args.config).expanduser()
    text = cfg_path.read_text()
    data = json.loads(text)
    servers = data.get("mcpServers", data.get("servers", data.get("mcp_servers", data))) if isinstance(data, dict) else None
    if not isinstance(servers, dict) or args.server not in servers:
        print(f"security-scan-skill: server {args.server!r} not found in {cfg_path}", file=sys.stderr)
        return 2
    entry = servers[args.server]
    one = json.dumps({"mcpServers": {args.server: entry}}, indent=2)
    rel = f"{cfg_path.name}#{args.server}"
    files = {rel: {"path": rel, "size": len(one), "mode": "0o644", "type": "file", "kind": "config", "executable": False, "sha256": hashlib.sha256(one.encode()).hexdigest(), "text_head": one[:80]}}
    surf = Surfaces(files, lambda r: one)
    surf.servers_obj({args.server: entry}, "mcp", rel, one, "")
    try:
        check_label("source", args.source)
        check_label("version", args.version)
    except ValueError as e:
        print(f"security-scan-skill: {e}", file=sys.stderr)
        return 2
    res = scan_text(rel, one, "config")
    findings = res.findings + surf.findings
    attach_hosts(findings, res.hosts)
    dep = D.Deps(files, lambda r: one)
    cmd = str(entry.get("command", "")) if isinstance(entry, dict) else ""
    a = [str(x) for x in entry.get("args", [])] if isinstance(entry, dict) and isinstance(entry.get("args"), list) else []
    spec = next((x for x in a if not x.startswith("-") and x not in ("run", "x", "dlx", "exec", "tool")), "")
    exe = PurePosixPath(cmd).name
    if exe in ("npx", "bunx", "pnpm") and spec:
        dep.npm_spec(rel, one, spec.rsplit("@", 1)[0] if spec.count("@") > (1 if spec.startswith("@") else 0) else spec, spec.rsplit("@", 1)[1] if spec.count("@") > (1 if spec.startswith("@") else 0) else "latest", "runtime")
    elif exe in ("uvx", "pipx", "uv") and spec:
        dep.req_line(rel, 1, spec.replace("@", "=="))
    notes = D.lookup_all(dep, args.offline)
    findings += dep.findings
    args.source = args.source or f"mcp:{args.server}"
    unverified = surf.unverified + notes + [
        "MCP tool descriptions are only visible from a running server: the server was not started, so they were not read",
        "the independent full read (pass 2) is not part of this script; without it there is no SAFE verdict",
    ]
    order = {s: i for i, s in enumerate(R.SEVERITIES)}
    clearances_file, clearances_from = resolve_config("clearances", args.clearances)
    try:
        applied, stale = C.apply(findings, C.load(str(clearances_file) if clearances_file else None), args.source, {rel: files[rel]["sha256"]})
    except C.ClearanceError as e:
        print(f"security-scan-skill: {e}", file=sys.stderr)
        return 2
    findings.sort(key=lambda f: (order[f["severity"]], f["code"]))
    live = [f for f in findings if not f.get("cleared_by")]
    verdict = "DO NOT INSTALL" if any(f["severity"] == "critical" for f in live) else "NEEDS YOUR DECISION" if any(f["user_only"] and R.RANK[f["severity"]] <= 2 for f in live) else "READER MUST JUDGE" if any(R.RANK[f["severity"]] <= 2 for f in live) else "NO FINDINGS"
    hosts = [{"host": h["host"], "outside": R.classify_host(h["host"])[0] if h["host"] != "<dynamic>" else True, "class": R.host_class(h["host"]), "declared": False, "refs": [h]} for h in res.hosts]
    rep = {"tool": "security-scan-skill", "version": VERSION, "format": FORMAT, "final": False,
           "target": {"path": f"{cfg_path}#{args.server}", "kind": "mcp", "source": args.source, "version": args.version, "content_digest": files[rel]["sha256"], "files": 1, "bytes": len(one), "fetch": None},
           "rules_verdict": verdict, "counts": {s: sum(1 for f in live if f["severity"] == s) for s in R.SEVERITIES}, "findings": findings,
           "clearances_applied": applied, "clearances_stale": stale, "hosts": hosts, "surfaces": surf.surfaces, "autorun_scripts": {}, "dependencies": dep.deps,
           "claims": [], "files": [{k: v for k, v in files[rel].items() if k != "text_head"}], "unreferenced_files": [], "read_in_full": [rel], "cannot_read": [], "could_not_verify": unverified,
           "config": {"clearances_file": shown(clearances_file, Path.home()), "clearances_from": clearances_from}}
    return emit(rep, args)


def cmd_fetch(args) -> int:
    try:
        if args.what == "git":
            rec = F.fetch_git(args.repo, args.commit, args.path or "", Path(args.out))
        elif args.what == "npm":
            rec = F.fetch_npm(args.package, Path(args.out))
        else:
            rec = F.fetch_pypi(args.package, Path(args.out))
    except (F.FetchError, OSError, ValueError) as e:
        print(f"security-scan-skill fetch: {e}", file=sys.stderr)
        return 2
    rec["fetched_by"] = f"security-scan-skill {VERSION}"
    F.write_record(rec, args.record)
    return 0


def cmd_clear(args) -> int:
    try:
        rep = json.loads(Path(args.report).read_text())
        res = C.record(args.clearances, rep, args.host, args.finding, args.reason, args.date)
    except (C.ClearanceError, OSError, ValueError, KeyError) as e:
        print(f"security-scan-skill clear: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


def empty_terms() -> dict:
    return {"private": {k: [] for k in O.TERM_KINDS}, "allowed": [], "project_roots": []}


def cmd_init(args) -> int:
    folder = user_config_dir()
    templates = {
        CONFIG_NAMES["terms"][1]: {"description": "Privacy terms for security-scan-skill's outgoing scan. Text under private is flagged in a skill before it is published; "
                                                  "text under allowed is never flagged; project_roots are folders whose subfolders are private project names.",
                                   **empty_terms()},
        CONFIG_NAMES["clearances"][1]: {"description": C.DESCRIPTION, "clearances": []},
    }
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in templates.items():
        p = folder / name
        if p.exists():
            print(f"kept     {shown(p, Path.home())} (already there)")
            continue
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(data, indent=2) + "\n")
        print(f"written  {shown(p, Path.home())}")
    return 0


def cmd_codes(args) -> int:
    for code, (sev, user_only, group, title) in R.CODES.items():
        print(f"{code}\t{sev}\t{'never' if code in R.UNCLEARABLE else 'user' if user_only else 'judgeable'}\t{group}\t{title}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="scan.py", description="security-scan-skill: read-only Incoming scan of a skill, plugin, MCP server entry or package folder, and Outgoing scan of one of the user's own skills before it is published.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--source", help="where it came from, e.g. owner/repo or npm:name; Clearances match on it")
        sp.add_argument("--version", help="the version being scanned (commit, tag or package version)")
        sp.add_argument("--clearances", help="Clearances file to apply (default: config/security-clearances.json in the repository keeping this skill at skills/<name>, else clearances.json in the per-user folder)")
        sp.add_argument("--offline", action="store_true", help="skip vulnerability lookups")
        sp.add_argument("--json", action="store_true", help="print JSON instead of text")
        sp.add_argument("--json-out", help="also write the JSON report to this file")
        sp.add_argument("--reader-json", help="also write a copy for the independent reader, without source, version or Clearances")
        sp.add_argument("--show-low", action="store_true", help="list every low pointer in the text report")

    s = sub.add_parser("scan", help="scan a folder")
    s.add_argument("target")
    s.add_argument("--kind", default="auto", choices=["auto", "skill", "skills", "plugin", "package", "folder"])
    s.add_argument("--fetch-record", help="JSON record printed by `fetch`")
    common(s)
    s.set_defaults(fn=cmd_scan)
    o = sub.add_parser("outgoing", help="scan one of the user's own skills before it is published: privacy, intermediate files and every incoming check")
    o.add_argument("target")
    o.add_argument("--name", required=True, help="the skill's name")
    o.add_argument("--report", help="write the JSON report to this file")
    o.add_argument("--json", action="store_true", help="print JSON instead of text")
    o.add_argument("--reader-json", help="also write a copy for the independent reader, without source, version or Clearances")
    o.add_argument("--terms", help="privacy terms file (default: config/privacy.json in the repository keeping this skill at skills/<name>, else privacy.json in the per-user folder, else none)")
    o.add_argument("--clearances", help="Clearances file (default: config/security-clearances.json in the repository keeping this skill at skills/<name>, else clearances.json in the per-user folder)")
    o.add_argument("--home", help="the home folder whose paths and login name are private (default: yours)")
    o.add_argument("--project-root", action="append", help="a folder whose subfolders are private project names (default: project_roots in the terms file); repeatable")
    o.add_argument("--no-machine-names", action="store_true", help="do not read this machine's names (tests only)")
    o.add_argument("--offline", action="store_true", help="skip vulnerability lookups")
    o.add_argument("--show-low", action="store_true", help="list every low pointer in the text report")
    o.set_defaults(fn=cmd_outgoing)
    m = sub.add_parser("mcp", help="scan one MCP server entry in a config file")
    m.add_argument("config")
    m.add_argument("--server", required=True)
    common(m)
    m.set_defaults(fn=cmd_mcp)
    f = sub.add_parser("fetch", help="fetch at a fixed version into an empty folder; runs nothing")
    fs = f.add_subparsers(dest="what", required=True)
    g = fs.add_parser("git")
    g.add_argument("--repo", required=True)
    g.add_argument("--commit", required=True)
    g.add_argument("--path")
    for sp in (g, fs.add_parser("npm"), fs.add_parser("pypi")):
        if sp is not g:
            sp.add_argument("--package", required=True)
        sp.add_argument("--out", required=True)
        sp.add_argument("--record")
    f.set_defaults(fn=cmd_fetch)
    c = sub.add_parser("clear", help="record a Clearance the user approved")
    c.add_argument("--clearances", required=True)
    c.add_argument("--report", required=True)
    grp = c.add_mutually_exclusive_group(required=True)
    grp.add_argument("--host")
    grp.add_argument("--finding", help="the finding's fingerprint")
    c.add_argument("--reason", required=True)
    c.add_argument("--date")
    c.set_defaults(fn=cmd_clear)
    i = sub.add_parser("init", help="write empty privacy.json and clearances.json to the per-user folder ($XDG_CONFIG_HOME or ~/.config, then security-scan-skill/); never overwrites")
    i.set_defaults(fn=cmd_init)
    k = sub.add_parser("codes", help="list finding codes")
    k.set_defaults(fn=cmd_codes)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except SystemExit:
        raise
    except Exception as e:
        print(f"security-scan-skill: failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
