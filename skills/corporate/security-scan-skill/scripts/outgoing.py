from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path, PurePosixPath

import rules as R
from rules import finding

LARGE = 256 * 1024
FAKE_SECRET_MARK = "check-commit: fake-secret"
TERM_KINDS = ("names", "emails", "repositories", "projects", "machines", "home_folders", "terms")
SCRATCH = re.compile(r"^(scratch|tmp|temp|debug|wip|try|untitled)([-_. ]|\d|$)", re.I)
BACKUP = re.compile(r"(\.(bak|orig|rej|swp|swo|old)|~)$", re.I)
MACHINE_DIRS = {"__pycache__", ".ipynb_checkpoints", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".idea", ".eggs", ".nox", ".hypothesis"}
MACHINE_FILES = {".ds_store", "thumbs.db", "desktop.ini", ".env", "secrets.env", ".coverage", ".python-version", ".tool-versions"}
MACHINE_EXT = {"pyc", "pyo"}
LOG_EXT = {"log"}
LOG_NAMES = {"nohup.out"}
NOTEBOOK_EXT = {"ipynb"}
DATA_EXT = {"csv", "tsv", "jsonl", "ndjson", "parquet", "feather", "h5", "hdf5", "sqlite", "sqlite3", "db", "pkl", "pickle", "npy", "npz", "dump", "har"}
COMMON_WORDS = set("""skills skill scripts script tests test docs doc src lib bin config configs data assets references reference templates
template examples example agents agent plugins plugin tools tool notes app apps web api build dist home work projects project code compile
develop dev main tmp temp cache logs output out input packages vendor evals fixtures hooks commands workflows history archive backup public
private shared common utils util core""".split())
PLACEHOLDER_USERS = set("""user username users you your yourname your-name your_name name me myname example runner shared guest foo bar alice bob
someone somebody jdoe john jane admin login account home x xx xxx dev developer person owner default test tester linuxbrew""".split())
GENERIC_MACHINES = {"localhost", "macbook", "macbook-pro", "macbook-air", "macbook pro", "macbook air", "imac", "mac-mini", "mac mini",
                    "mac-studio", "mac studio", "mac-pro", "mac pro", "mac", "ubuntu", "debian", "raspberrypi", "linux", "desktop", "laptop"}
EXAMPLE_DOMAIN = re.compile(r"(^|\.)(example\.(com|org|net)|example|test|invalid|localhost|local)$", re.I)
HOME_PATH = re.compile(r"(?<![\w.-])(?:/Users|/home)/([A-Za-z0-9][A-Za-z0-9._-]*)|(?<![\w])[A-Za-z]:\\+Users\\+([A-Za-z0-9][A-Za-z0-9._-]*)")
TILDE_PATH = re.compile(r"(?:~|\$HOME|\$\{HOME\}|%USERPROFILE%)[/\\]([A-Za-z0-9._-]+)")
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![A-Za-z0-9-])")
LOCAL_PATH = re.compile(r"(?<![\w.~}$-])(/opt/homebrew(?:/[^\s\"'`)<>]*)?|/home/linuxbrew(?:/[^\s\"'`)<>]*)?|/usr/local/(?:bin|sbin|opt|Cellar|Caskroom|lib|share|include)(?:/[^\s\"'`)<>]*)?"
                        r"|/opt/local(?:/[^\s\"'`)<>]*)?|/Applications/(?!<)[^/\n\"'`]+?\.app\b|/Volumes/(?!<)[^/\s\"'`]+|/(?:private/)?var/folders/[^\s\"'`)<>]*"
                        r"|/private/tmp(?:/[^\s\"'`)<>]*)?|/nix/store/[^\s\"'`)<>]*|/Library/Developer/[^\s\"'`)<>]*)")
GIT_HOSTS = {"github.com", "gitlab.com", "bitbucket.org", "ssh.dev.azure.com", "codeberg.org"}
PLACEHOLDER = {"PRIV-NAME": "<private:name>", "PRIV-EMAIL": "<private:email>", "PRIV-HOME-PATH": "<private:home>", "PRIV-REPOSITORY": "<private:repository>",
               "PRIV-PROJECT": "<private:project>", "PRIV-MACHINE": "<private:machine>", "PRIV-TERM": "<private:term>", "PRIV-OTHER-EMAIL": "<private:email>"}
KEEP_KEYS = {"file", "path", "read_in_full", "cannot_read", "unreferenced_files", "covered", "changed_files", "autorun_scripts", "scripts",
             "sha256", "terms_file", "fingerprint", "content_digest", "code", "severity", "group", "title", "id", "mode", "type", "kind"}


class TermsError(Exception):
    pass


def git(cwd: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def scutil(key: str) -> str:
    if sys.platform != "darwin":
        return ""
    try:
        r = subprocess.run(["scutil", "--get", key], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def load_terms(path: Path) -> dict:
    if not path.is_file():
        raise TermsError(f"privacy terms file {path} not found; the outgoing scan does not run without it")
    try:
        data = json.loads(path.read_text())
    except ValueError as e:
        raise TermsError(f"privacy terms file {path} is not valid JSON: {e}") from e
    private = data.get("private") if isinstance(data, dict) else None
    allowed = data.get("allowed") if isinstance(data, dict) else None
    roots = data.get("project_roots", []) if isinstance(data, dict) else []
    if not isinstance(private, dict) or not isinstance(allowed, list):
        raise TermsError(f"privacy terms file {path} needs a \"private\" object and an \"allowed\" list")
    unknown = set(private) - set(TERM_KINDS)
    if unknown:
        raise TermsError(f"privacy terms file {path}: unknown key(s) under \"private\": {', '.join(sorted(unknown))}")
    for k, v in list(private.items()) + [("allowed", allowed), ("project_roots", roots)]:
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            raise TermsError(f"privacy terms file {path}: \"{k}\" must be a list of non-empty strings")
    return {"private": {k: [x.strip() for x in private.get(k, [])] for k in TERM_KINDS}, "allowed": [x.strip() for x in allowed],
            "project_roots": [x.strip() for x in roots]}


def distinctive(name: str) -> bool:
    return bool(re.search(r"[-_.\d]", name) or re.search(r"[a-z][A-Z]", name))


def token_rx(term: str, seps: str = r"[\s._-]*", edge: str = "A-Za-z0-9") -> re.Pattern | None:
    parts = [p for p in re.split(r"[\s._'’-]+", term) if p]
    if not parts:
        return None
    body = seps.join(re.escape(p) for p in parts)
    return re.compile(rf"(?<![{edge}]){body}(?![{edge}])", re.I)


class Privacy:
    def __init__(self, skill_dir: Path, name: str, terms: dict, home: Path, roots: list[Path], detect_machine: bool = True) -> None:
        self.notes: list[str] = []
        self.counts: dict[str, int] = {}
        private = terms["private"]
        self.allowed = sorted({a.lower() for a in terms["allowed"]}, key=len, reverse=True)
        allowed = set(self.allowed) | {name.lower()}
        self.login = home.name if home.name and home.name.lower() not in allowed else ""
        login_token = self.login if self.login.lower() not in PLACEHOLDER_USERS | COMMON_WORDS else ""
        names = list(private["names"])
        emails = list(private["emails"])
        git_name, git_email = git(skill_dir, "config", "user.name"), git(skill_dir, "config", "user.email")
        if git_name:
            names.append(git_name)
        if git_email:
            emails.append(git_email)
        if not git_name and not git_email:
            self.notes.append("git config user.name and user.email were not found: only the terms file's names and emails were checked")
        repos = list(private["repositories"])
        remote = git(skill_dir, "remote", "get-url", "origin")
        if remote:
            repos.append(re.sub(r"\.git$", "", remote.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]))
        common = git(skill_dir, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common and Path(common).name == ".git":
            repos.append(Path(common).parent.name)
        machines = list(private["machines"])
        if detect_machine:
            machines += [re.sub(r"\.(local|lan|home|localdomain)$", "", socket.gethostname(), flags=re.I)]
            machines += [scutil(k) for k in ("ComputerName", "LocalHostName")]
        projects_any = list(private["projects"])
        projects_path = []
        self.home_folders = {h.lower() for h in private["home_folders"]}
        for root in roots:
            if not root.is_dir():
                continue
            self.home_folders.add(root.name.lower())
            for child in sorted(root.iterdir()):
                if child.name.startswith(".") or not child.is_dir():
                    continue
                (projects_any if distinctive(child.name) else projects_path).append(child.name)
        self.home_folders -= allowed

        def keep(values, minimum=3, extra=()):
            out = []
            for v in dict.fromkeys(x.strip() for x in values if x and x.strip()):
                if len(v) >= minimum and v.lower() not in allowed and v.lower() not in extra:
                    out.append(v)
            return out

        names = keep(names)
        name_parts = keep([p for n in names for p in re.split(r"[\s._-]+", n) if len(p) >= 4])
        emails = keep(emails, 5)
        repos = keep(repos)
        machines = keep(machines, 4, GENERIC_MACHINES)
        projects_any = keep(projects_any, 3)
        projects_path = keep(projects_path, 3, COMMON_WORDS)
        terms_any = keep(private["terms"], 2)
        self.matchers: list[tuple[str, str, re.Pattern]] = []
        for e in emails:
            self.matchers.append(("PRIV-EMAIL", "the user's email address", re.compile(rf"(?<![A-Za-z0-9._%+-]){re.escape(e)}(?![A-Za-z0-9-])", re.I)))
        self.matchers.append(("PRIV-HOME-PATH", "a home folder path", HOME_PATH))
        self.matchers.append(("PRIV-HOME-PATH", "a private folder in the home folder", TILDE_PATH))
        for n in names + name_parts + ([login_token] if len(login_token) >= 3 else []):
            rx = token_rx(n)
            if rx:
                self.matchers.append(("PRIV-NAME", "the user's name or login name", rx))
        for r in repos:
            rx = token_rx(r, r"[-_. ]")
            if rx:
                self.matchers.append(("PRIV-REPOSITORY", "a private repository's name", rx))
        for p in projects_any:
            rx = token_rx(p, r"[-_. ]")
            if rx:
                self.matchers.append(("PRIV-PROJECT", "a private project's name", rx))
        for p in projects_path:
            esc = re.escape(p)
            self.matchers.append(("PRIV-PROJECT", "a private project's name used as a path", re.compile(rf"(?<![A-Za-z0-9_-]){esc}(?=[/\\])|(?<=[/\\]){esc}(?![A-Za-z0-9_-])", re.I)))
        for m in machines:
            rx = token_rx(m, r"[\s'’_-]*")
            if rx:
                self.matchers.append(("PRIV-MACHINE", "this machine's name", rx))
        for t in terms_any:
            rx = token_rx(t, r"[\s_-]")
            if rx:
                self.matchers.append(("PRIV-TERM", "a private term from the terms file", rx))
        self.counts = {"names": len(names) + len(name_parts) + (1 if len(login_token) >= 3 else 0), "emails": len(emails), "repositories": len(repos),
                       "projects": len(projects_any) + len(projects_path), "machines": len(machines), "home_folders": len(self.home_folders),
                       "terms": len(terms_any), "allowed": len(self.allowed)}

    def mask_allowed(self, text: str) -> str:
        for a in self.allowed:
            text = re.sub(re.escape(a), lambda m: "\0" * len(m.group(0)), text, flags=re.I)
        return text

    def hits(self, text: str) -> list[tuple[str, str, int, int]]:
        work = self.mask_allowed(text)
        out = []

        def take(code, label, s, e):
            nonlocal work
            out.append((code, label, s, e))
            work = work[:s] + "\0" * (e - s) + work[e:]

        for code, label, rx in self.matchers:
            for m in list(rx.finditer(work)):
                if "\0" in work[m.start():m.end()]:
                    continue
                if rx is HOME_PATH:
                    user = m.group(1) or m.group(2) or ""
                    if (user.lower() in PLACEHOLDER_USERS or set(user) <= {"."}) and user.lower() != self.login.lower():
                        continue
                elif rx is TILDE_PATH:
                    if m.group(1).lower() not in self.home_folders:
                        continue
                take(code, label, m.start(), m.end())
        for m in list(LOCAL_PATH.finditer(work)):
            if "\0" not in work[m.start():m.end()]:
                take("OUT-LOCAL-PATH", "an absolute path to a tool or folder on this machine", m.start(), m.end())
        for m in list(EMAIL.finditer(work)):
            if "\0" in work[m.start():m.end()]:
                continue
            local, domain = m.group(1), m.group(2)
            if EXAMPLE_DOMAIN.search(domain) or (local.lower() == "git" and domain.lower() in GIT_HOSTS) or work[max(0, m.start() - 6):m.start()].endswith("ssh://"):
                continue
            take("PRIV-OTHER-EMAIL", "an email address that is not on the allowed list", m.start(), m.end())
        return out

    def redact_line(self, text: str, hits=None) -> str:
        hits = self.hits(text) if hits is None else hits
        for code, _, s, e in sorted(hits, key=lambda h: h[2], reverse=True):
            if code in PLACEHOLDER:
                text = text[:s] + PLACEHOLDER[code] + text[e:]
        return text

    def redact(self, obj, key: str = ""):
        if isinstance(obj, str):
            return obj if key in KEEP_KEYS else self.redact_line(obj)
        if isinstance(obj, list):
            return [self.redact(x, key) for x in obj]
        if isinstance(obj, dict):
            return {k: self.redact(v, k) for k, v in obj.items()}
        return obj

    def scan(self, path: str, text: str | None) -> list[dict]:
        found = []
        targets = [(None, path)]
        if text is not None:
            targets += list(enumerate(text.splitlines(), 1))
        for line_no, line in targets:
            hs = self.hits(line)
            if not hs:
                continue
            shown = R.sanitize(self.redact_line(line, hs), 200)
            per: dict[str, list[str]] = {}
            for code, label, _, _ in hs:
                per.setdefault(code, [])
                if label not in per[code]:
                    per[code].append(label)
            for code, labels in per.items():
                where = "the file's path" if line_no is None else "this line"
                f = finding(code, path, line_no, f"{where} holds {'; '.join(labels)}", shown, key=f"{code}\0{shown}")
                found.append(f)
        return found


def intermediate(files: dict[str, dict]) -> list[dict]:
    found, seen = [], set()

    def add(code, rel, msg, key):
        if key in seen:
            return
        seen.add(key)
        found.append(finding(code, rel, None, msg, rel, key=key))

    for rel in sorted(files):
        info = files[rel]
        parts = PurePosixPath(rel).parts
        dirs, name = parts[:-1], parts[-1]
        low = name.lower()
        ext = low.rsplit(".", 1)[-1] if "." in low.lstrip(".") else ""
        hit = False
        for i, d in enumerate(dirs):
            prefix = "/".join(dirs[:i + 1]) + "/"
            dl = d.lower()
            if dl == "agents-workspace":
                add("OUT-WORKSPACE", rel, f"under {prefix}: intermediate files are never published", prefix)
                hit = True
                break
            if dl in MACHINE_DIRS or dl.endswith(".egg-info"):
                add("OUT-MACHINE-FILE", rel, f"under {prefix}: a cache or build folder made on this machine", prefix)
                hit = True
                break
            if SCRATCH.match(d):
                add("OUT-SCRATCH", rel, f"under {prefix}: a scratch, temporary or debug folder", prefix)
                hit = True
                break
        if hit:
            continue
        if low in MACHINE_FILES or ext in MACHINE_EXT:
            add("OUT-MACHINE-FILE", rel, "a cache, editor, environment or system file made on this machine", rel)
        elif SCRATCH.match(name) or BACKUP.search(name):
            add("OUT-SCRATCH", rel, "named like a scratch, temporary, debug or backup file", rel)
        elif ext in LOG_EXT or low in LOG_NAMES:
            add("OUT-LOG", rel, "a log file", rel)
        elif ext in NOTEBOOK_EXT:
            add("OUT-NOTEBOOK", rel, "a notebook: it often holds outputs and local paths", rel)
        elif ext in DATA_EXT:
            add("OUT-DATA-DUMP", rel, "a data file: check it holds no real data", rel)
        if info.get("size", 0) > LARGE:
            add("OUT-LARGE-FILE", rel, f"{info['size']} bytes, over the {LARGE} byte outgoing limit", rel + "\0size")
    return found


def secrets_to_privacy(findings: list[dict], texts: dict[str, str]) -> list[dict]:
    out = []
    for f in findings:
        if f["code"] == "SEC-EMBEDDED-CREDENTIAL" and not f.get("origin"):
            text = texts.get(f["file"], "")
            lines = text.splitlines()
            line = lines[f["line"] - 1] if f["line"] and f["line"] <= len(lines) else ""
            if FAKE_SECRET_MARK not in line:
                g = finding("PRIV-SECRET", f["file"], f["line"], f["message"] + ": a real credential must never be published; mark a made-up one `check-commit: fake-secret` or build it at run time", f["excerpt"])
                out.append(g)
                continue
        out.append(f)
    return out


def verdict(findings: list[dict]) -> str:
    live = [f for f in findings if not f.get("cleared_by")]
    blocking = [f for f in live if R.RANK[f["severity"]] <= R.RANK["medium"]]
    if any(f["severity"] == "critical" and f["code"] not in R.UNCLEARABLE for f in live):
        return "DO NOT PUBLISH"
    if any(f["code"] in R.UNCLEARABLE for f in live):
        return "FIX BEFORE PUBLISHING"
    if any(f["user_only"] for f in blocking):
        return "NEEDS YOUR DECISION"
    if blocking:
        return "READER MUST JUDGE"
    return "NO FINDINGS"


def default_roots(home: Path, terms: dict) -> list[Path]:
    return [Path(str(home) + r[1:]) if r == "~" or r.startswith("~/") else Path(r) for r in terms["project_roots"]]


def home_collapse(path: str, home: Path) -> str:
    h = str(home)
    return "~" + path[len(h):] if path == h or path.startswith(h + os.sep) else path
