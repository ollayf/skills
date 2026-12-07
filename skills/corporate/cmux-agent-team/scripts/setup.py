from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEPS = HERE.parent / "deps.json"

SCANNER = HERE.parent.parent / "security-scan-skill" / "scripts" / "scan.py"
RECORD_FORMAT = 1


def load_deps() -> dict:
    return json.loads(DEPS.read_text())


def dep(name: str) -> dict:
    deps = load_deps()
    if name not in deps:
        sys.exit(f"unknown dependency {name!r}; known: {', '.join(deps)}")
    return deps[name]


def git(args: list[str], cwd: Path, capture: bool = True) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, text=True,
                         stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE)
    return (out.stdout or "").strip()


def remote(repo: str, ref: str, work: Path) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    if not (work / ".git").exists():
        git(["init", "-q"], work)
        git(["remote", "add", "origin", f"https://github.com/{repo}.git"], work)
    git(["fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", ref], work)
    return work


def default_skills_dir() -> Path:
    return Path(os.path.expanduser("~/.agents/skills")).resolve()


def installed_commit(folder: Path) -> str | None:
    up = folder / "UPSTREAM.md"
    if not up.exists():
        return None
    m = re.search(r"Copied from repo commit \| `([0-9a-f]{40})`", up.read_text())
    return m.group(1) if m else None


def cmd_status(a: argparse.Namespace) -> int:
    skills = Path(a.skills_dir).resolve() if a.skills_dir else default_skills_dir()
    print(f"skills folder: {skills}")
    with tempfile.TemporaryDirectory() as tmp:
        for name, d in load_deps().items():
            folder = skills / name
            have = installed_commit(folder) if folder.exists() else None
            state = "missing" if not folder.exists() else ("pinned" if have == d["commit"] else f"other commit {have}")
            work = remote(d["repo"], "main", Path(tmp) / d["repo"].replace("/", "_"))
            latest = git(["rev-parse", f"FETCH_HEAD:{d['path']}"], work)
            upstream = "unchanged" if latest == d["tree"] else f"changed (tree {latest})"
            print(f"{name}: installed={state}; upstream since pin: {upstream}")
    return 0


def cmd_fetch(a: argparse.Namespace) -> int:
    d = dep(a.name)
    commit = a.commit or d["commit"]
    out = Path(a.out).resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f"{out} is not empty")
    with tempfile.TemporaryDirectory() as tmp:
        work = remote(d["repo"], "main" if a.latest else commit, Path(tmp))
        sha = git(["rev-parse", "FETCH_HEAD"], work)
        tree = git(["rev-parse", f"FETCH_HEAD:{d['path']}"], work)
        if not a.latest and not a.commit and tree != d["tree"]:
            sys.exit(f"tree hash {tree} does not match pin {d['tree']}; refusing")
        out.mkdir(parents=True, exist_ok=True)
        archive = subprocess.run(["git", "archive", "FETCH_HEAD", d["path"]], cwd=work, check=True, stdout=subprocess.PIPE).stdout
        subprocess.run(["tar", "-x", "--strip-components", str(len(Path(d["path"]).parts)), "-C", str(out)],
                       input=archive, check=True)
    print(json.dumps({"name": a.name, "commit": sha, "tree": tree, "pinned": tree == d["tree"], "out": str(out)}))
    return 0


def scanner() -> Path:
    if not SCANNER.is_file():
        sys.exit(f"security-scan-skill not found at {SCANNER}. Nothing was scanned, so nothing may be installed. "
                 "Restore security-scan-skill beside cmux-agent-team and run the scan again.")
    return SCANNER


def content_digest(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*"), key=lambda x: x.relative_to(folder).as_posix()):
        rel = p.relative_to(folder).as_posix()
        if p.is_symlink():
            h.update(f"L {rel}\0{os.readlink(p)}\0".encode())
        elif p.is_dir():
            h.update(f"D {rel}\0".encode())
        elif p.is_file():
            mode = "x" if os.access(p, os.X_OK) else "-"
            h.update(f"F {rel}\0{mode}\0".encode())
            h.update(hashlib.sha256(p.read_bytes()).digest())
        else:
            h.update(f"O {rel}\0".encode())
    return "sha256:" + h.hexdigest()


def record_path(folder: Path) -> Path:
    return folder.parent / f"{folder.name}.scan.json"


def cmd_scan(a: argparse.Namespace) -> int:
    folder = Path(a.dir).resolve()
    if not folder.is_dir():
        sys.exit(f"{folder} is not a folder")
    report = Path(a.json_out).resolve() if a.json_out else folder.parent / f"{folder.name}.scan-report.json"
    cmd = [sys.executable, "-I", str(scanner()), "scan", str(folder), "--show-low", "--json-out", str(report)]
    if a.name:
        d = dep(a.name)
        cmd += ["--source", f"{d['repo']}/{d['path']}", "--version", a.commit or d["commit"]]
    if a.clearances:
        cmd += ["--clearances", str(Path(a.clearances).resolve())]
    if a.offline:
        cmd.append("--offline")
    before = content_digest(folder)
    code = subprocess.run(cmd).returncode
    rec = record_path(folder)
    if content_digest(folder) != before:
        rec.unlink(missing_ok=True)
        print(f"{folder} changed while it was scanned; no scan record written. Scan it again.", file=sys.stderr)
        return 2
    rec.write_text(json.dumps({
        "format": RECORD_FORMAT,
        "folder": str(folder),
        "digest": before,
        "name": a.name,
        "scanner_exit": code,
        "report": str(report) if report.is_file() else None,
        "clearances": str(Path(a.clearances).resolve()) if a.clearances else None,
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }, indent=2) + "\n")
    print(f"scan record: {rec}")
    return code


def check_scan_record(src: Path) -> dict:
    rec = record_path(src)
    if not rec.is_file():
        sys.exit(f"no scan record for {src} (expected {rec}). Run `setup.py scan {src}` first; nothing is installed unscanned.")
    try:
        r = json.loads(rec.read_text())
    except (OSError, ValueError) as e:
        sys.exit(f"scan record {rec} is unreadable ({e}); run `setup.py scan {src}` again")
    if r.get("format") != RECORD_FORMAT or r.get("folder") != str(src):
        sys.exit(f"scan record {rec} is not for {src}; run `setup.py scan {src}` again")
    if r.get("digest") != content_digest(src):
        sys.exit(f"{src} changed since it was scanned; run `setup.py scan {src}` again before installing")
    if r.get("scanner_exit") not in (0, 1):
        sys.exit(f"the last scan of {src} did not finish (scanner exit {r.get('scanner_exit')}); fix that and scan again")
    return r


def add_version(skill_md: Path, version: str) -> None:
    text = skill_md.read_text()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        sys.exit(f"{skill_md} has no frontmatter")
    fm = m.group(1)
    if re.search(r"^metadata:", fm, re.M):
        fm = re.sub(r"^(metadata:\n)", rf"\1  version: {version}\n", fm, count=1, flags=re.M) if "version:" not in fm else fm
    else:
        fm += f"\nmetadata:\n  version: {version}"
    skill_md.write_text(f"---\n{fm}\n---\n" + text[m.end():])


def cmd_install(a: argparse.Namespace) -> int:
    d = dep(a.name)
    src = Path(a.source).resolve()
    dest = Path(a.to).resolve() / a.name
    if not (src / "SKILL.md").exists():
        sys.exit(f"{src} has no SKILL.md")
    scan = check_scan_record(src)
    if dest.exists():
        if not a.replace:
            sys.exit(f"{dest} exists; pass --replace after reviewing the difference")
        shutil.rmtree(dest)
    shutil.copytree(src, dest, symlinks=True)
    add_version(dest / "SKILL.md", a.version)
    changes = "\n".join(f"- {c}" for c in d["local_changes"]) or "- None."
    (dest / "UPSTREAM.md").write_text(f"""# Provenance

Local version {a.version} is a pinned copy of the upstream skill `{a.name}` from {d['repo']}.
Installed by `cmux-agent-team setup`.

| | |
|---|---|
| Copied from repo commit | `{a.commit}` |
| Upstream folder tree hash | `{a.tree}` |
| Scanner result | exit {scan['scanner_exit']}, {scan['scanned_at']} |
| Security audit | {a.audit} |

Repo-owned on purpose: it does not auto-update, so you always run audited code.
Local changes from upstream: `metadata.version` added to the frontmatter; this file added.
{changes}

Check for upstream changes with
`python3 <cmux-agent-team>/scripts/setup.py status`.
""")
    print(f"installed {a.name} at {dest}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="setup.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status"); s.add_argument("--skills-dir"); s.set_defaults(fn=cmd_status)
    f = sub.add_parser("fetch"); f.add_argument("name"); f.add_argument("--out", required=True)
    g = f.add_mutually_exclusive_group(); g.add_argument("--commit"); g.add_argument("--latest", action="store_true")
    f.set_defaults(fn=cmd_fetch)
    c = sub.add_parser("scan"); c.add_argument("dir"); c.add_argument("--name"); c.add_argument("--commit")
    c.add_argument("--clearances"); c.add_argument("--offline", action="store_true"); c.add_argument("--json-out")
    c.set_defaults(fn=cmd_scan)
    i = sub.add_parser("install"); i.add_argument("name"); i.add_argument("--from", dest="source", required=True)
    i.add_argument("--to", required=True); i.add_argument("--commit", required=True); i.add_argument("--tree", required=True)
    i.add_argument("--audit", required=True); i.add_argument("--version", default="1.0.0"); i.add_argument("--replace", action="store_true")
    i.set_defaults(fn=cmd_install)
    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
