from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from rules import finding

OSV_URL = os.environ.get("SECURITY_SCAN_OSV_URL", "https://api.osv.dev")
PYPI_URL = os.environ.get("SECURITY_SCAN_PYPI_URL", "https://pypi.org")
NPM_URL = os.environ.get("SECURITY_SCAN_NPM_URL", "https://registry.npmjs.org")
USER_AGENT = "security-scan-skill/2.1"
LOOKUP_LIMIT = 600
NPM_EXACT = re.compile(r"^=?v?\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
LIFECYCLE = ("preinstall", "install", "postinstall", "prepare", "preprepare", "postprepare", "prepublish")
POPULAR = {
    "npm": "react react-dom lodash express axios chalk commander debug typescript playwright playwright-core puppeteer next vue webpack vite eslint prettier jest mocha zod dotenv uuid yargs moment dayjs request node-fetch cross-env rimraf glob minimist semver ws socket.io body-parser cors jsonwebtoken bcrypt mongoose sequelize pg mysql2 redis ioredis openai @anthropic-ai/sdk @modelcontextprotocol/sdk esbuild rollup tailwindcss postcss sharp".split(),
    "PyPI": "requests urllib3 httpx numpy pandas django flask fastapi boto3 botocore rich click pyyaml setuptools wheel pip colorama certifi idna charset-normalizer six python-dateutil pytz attrs pydantic jinja2 markupsafe cryptography pyopenssl sqlalchemy pytest beautifulsoup4 lxml pillow scipy matplotlib openai anthropic tqdm aiohttp websockets uvicorn typer mcp playwright selenium paramiko psutil".split(),
}


def lev(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 3
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def norm_py(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def line_no(text: str, needle: str) -> int | None:
    i = text.find(needle)
    return text.count("\n", 0, i) + 1 if i >= 0 else None


class Deps:
    def __init__(self, files: dict, read) -> None:
        self.files = files
        self.read = read
        self.deps: list[dict] = []
        self.findings: list[dict] = []
        self.unverified: list[str] = []
        self.lookups: list[tuple[str, str, str]] = []

    def dep(self, eco: str, name: str, spec: str, file: str, line: int | None, pinned: bool, version: str | None, kind: str = "runtime") -> None:
        self.deps.append({"ecosystem": eco, "name": name, "spec": spec, "version": version, "pinned": pinned, "file": file, "line": line, "kind": kind, "lookup": None})
        if version:
            self.lookups.append((eco, name, version))
        for pop in POPULAR.get(eco, []):
            a, b = (norm_py(name), norm_py(pop)) if eco == "PyPI" else (name.lower(), pop)
            if a != b and lev(a, b) <= (1 if len(b) <= 5 else 2) and a not in [norm_py(x) for x in POPULAR.get(eco, [])]:
                self.findings.append(finding("SUP-TYPOSQUAT", file, line, f"{name} is close to the popular {eco} package {pop}", f"{name} {spec}", key=f"{eco}:{name}"))
                break

    def scan(self) -> None:
        for p in sorted(self.files):
            if self.files[p]["type"] != "file":
                continue
            pp = PurePosixPath(p)
            name = pp.name.lower()
            if "node_modules" in pp.parts:
                if name == "package.json" and pp.parts.count("node_modules") == 1 and len(pp.parts) <= pp.parts.index("node_modules") + 3:
                    self.unverified.append(f"{p}: vendored node_modules package; scanned as files, versions taken from it")
                continue
            try:
                if name == "package.json":
                    self.package_json(p)
                elif name in ("package-lock.json", "npm-shrinkwrap.json"):
                    self.package_lock(p)
                elif re.match(r"^(requirements|constraints)[\w.-]*\.(txt|in)$", name) or (name.endswith(".txt") and "requirements" in str(pp.parent).lower()):
                    self.requirements(p)
                elif name == "pyproject.toml":
                    self.pyproject(p)
                elif name in ("uv.lock", "poetry.lock"):
                    self.py_lock(p)
                elif name == "pipfile":
                    self.pipfile(p)
                elif name == "setup.py":
                    self.setup_py(p)
                elif name in (".npmrc", ".yarnrc", ".yarnrc.yml", "pip.conf", "pip.ini", ".pip.conf", "bunfig.toml"):
                    self.registry_file(p)
                elif name == "go.mod":
                    self.go_mod(p)
                elif name in ("cargo.toml", "cargo.lock"):
                    self.cargo(p)
                elif name in ("yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb", "gemfile", "gemfile.lock", "composer.json", "pom.xml", "build.gradle", "build.gradle.kts", "package.swift", "mix.exs") or name.endswith(".csproj"):
                    self.unverified.append(f"{p}: {pp.name} is not parsed; its dependencies were not checked")
                elif pp.suffix in (".py", ".sh") and self.files[p]["size"] < 200_000:
                    self.inline_script(p)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                self.unverified.append(f"{p}: could not parse ({type(e).__name__})")

    def npm_spec(self, file: str, text: str, name: str, spec: str, kind: str) -> None:
        line = line_no(text, f'"{name}"')
        s = spec.strip()
        if s.startswith("npm:"):
            alias = s[4:]
            real, _, ver = alias.rpartition("@") if alias.count("@") > (1 if alias.startswith("@") else 0) else (alias, "", "")
            name, s = (real or alias), (ver or "*")
        if re.match(r"^(git\+|git:|github:|gitlab:|bitbucket:|https?:|[\w.-]+/[\w.-]+(#.*)?$)", s):
            pinned = bool(re.search(r"#[0-9a-f]{40}$", s))
            self.findings.append(finding("SUP-URL-DEPENDENCY", file, line, f"{name} comes from {s}" + ("" if pinned else " at a moving reference"), f"{name} {s}", key=f"npm:{name}:{s}"))
            self.dep("npm", name, s, file, line, pinned, None, kind)
            return
        if re.match(r"^(file:|link:|workspace:|portal:)", s):
            self.dep("npm", name, s, file, line, True, None, kind)
            return
        exact = bool(NPM_EXACT.match(s))
        if not exact and kind != "peer":
            self.findings.append(finding("SUP-UNPINNED", file, line, f"npm {name} {s!r} is a range, not an exact version", f"{name} {s}", key=f"npm:{name}:{s}"))
        self.dep("npm", name, s, file, line, exact, s.lstrip("=v") if exact else None, kind)

    def package_json(self, p: str) -> None:
        text = self.read(p) or ""
        data = json.loads(text)
        if not isinstance(data, dict):
            return
        for key, kind in (("dependencies", "runtime"), ("optionalDependencies", "optional"), ("devDependencies", "dev"), ("peerDependencies", "peer"), ("bundleDependencies", "bundled")):
            deps = data.get(key)
            if isinstance(deps, dict):
                for n, s in deps.items():
                    self.npm_spec(p, text, n, str(s), kind)
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        for k in LIFECYCLE:
            if k in scripts:
                self.findings.append(finding("SUP-INSTALL-SCRIPT", p, line_no(text, f'"{k}"'), f"npm {k} script runs on install: {str(scripts[k])[:120]}", f"{k}: {scripts[k]}"))
        for k in ("publishConfig",):
            reg = data.get(k, {}).get("registry") if isinstance(data.get(k), dict) else None
            if reg:
                self.findings.append(finding("SUP-REGISTRY-REDIRECT", p, line_no(text, "registry"), f"publishConfig registry {reg}", str(reg)))
        if not any(PurePosixPath(x).name in ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb") and str(PurePosixPath(x).parent) == str(PurePosixPath(p).parent) for x in self.files):
            if any(isinstance(data.get(k), dict) and data.get(k) for k in ("dependencies", "optionalDependencies")):
                self.unverified.append(f"{p}: no lockfile beside it; transitive npm dependencies were not checked")

    def package_lock(self, p: str) -> None:
        text = self.read(p) or ""
        data = json.loads(text)
        pkgs = data.get("packages") if isinstance(data, dict) else None
        if not isinstance(pkgs, dict):
            deps = data.get("dependencies", {}) if isinstance(data, dict) else {}
            pkgs = {f"node_modules/{k}": v for k, v in deps.items() if isinstance(v, dict)}
        for path, info in pkgs.items():
            if not path or not isinstance(info, dict) or info.get("link"):
                continue
            name = info.get("name") or path.rsplit("node_modules/", 1)[-1]
            ver = info.get("version")
            resolved = str(info.get("resolved", ""))
            line = line_no(text, f'"{path}"')
            if resolved and not resolved.startswith(("https://registry.npmjs.org/", "file:")):
                code = "SUP-URL-DEPENDENCY" if re.match(r"^(git|github)", resolved) else "SUP-REGISTRY-REDIRECT"
                self.findings.append(finding(code, p, line, f"{name} resolves to {resolved[:120]}", f"{name} {resolved}", key=f"lock:{name}:{resolved}"))
            if info.get("hasInstallScript"):
                self.findings.append(finding("SUP-INSTALL-SCRIPT", p, line, f"{name}@{ver} runs an install script", f"{name}@{ver}", key=f"lock:{name}:{ver}"))
            if ver and NPM_EXACT.match(str(ver)):
                self.lookups.append(("npm", name, str(ver)))

    def req_line(self, p: str, n: int, raw: str, kind: str = "runtime") -> None:
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            return
        if re.match(r"^(-i|--index-url|--extra-index-url|-f|--find-links|--trusted-host)\b", line):
            self.findings.append(finding("SUP-REGISTRY-REDIRECT", p, n, f"pip option {line[:120]}", line))
            return
        if line.startswith(("-r", "-c", "--requirement", "--constraint")):
            return
        if line.startswith(("-e", "--editable")) or re.search(r"(git\+|https?://|file:|\s@\s)", line):
            pinned = bool(re.search(r"@[0-9a-f]{40}\b", line))
            self.findings.append(finding("SUP-URL-DEPENDENCY", p, n, f"requirement from a URL or path: {line[:120]}" + ("" if pinned else " (moving reference)"), line))
            return
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*([^;]*)", line)
        if not m:
            return
        name, spec = m.group(1), m.group(3).strip()
        exact = re.fullmatch(r"===?\s*([0-9][0-9A-Za-z.+!-]*)", spec.split(",")[0].strip()) if spec and "," not in spec else None
        if not exact:
            self.findings.append(finding("SUP-UNPINNED", p, n, f"PyPI {name} {spec or '(any version)'} is not pinned with ==", line, key=f"pypi:{name}:{spec}"))
        self.dep("PyPI", name, spec, p, n, bool(exact), exact.group(1) if exact else None, kind)

    def requirements(self, p: str) -> None:
        for n, raw in enumerate((self.read(p) or "").split("\n"), 1):
            if raw.strip().startswith("--hash"):
                continue
            self.req_line(p, n, raw.rstrip("\\ "))

    def toml_arrays(self, text: str, header: str, key: str) -> list[tuple[int, str]]:
        out = []
        m = re.search(rf"^\[{re.escape(header)}\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
        if not m:
            return out
        body_start = m.start(1)
        km = re.search(rf"^{re.escape(key)}\s*=\s*\[(.*?)\]", m.group(1), re.M | re.S) if key else None
        if key and km:
            for s in re.finditer(r"[\"']([^\"']+)[\"']", km.group(1)):
                out.append((text.count("\n", 0, body_start + km.start(1) + s.start()) + 1, s.group(1)))
        return out

    def toml_table(self, text: str, header_rx: str) -> list[tuple[int, str, str]]:
        out = []
        for m in re.finditer(rf"^\[{header_rx}\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S):
            for km in re.finditer(r"^([A-Za-z0-9_.-]+)\s*=\s*(.+)$", m.group(m.lastindex), re.M):
                out.append((text.count("\n", 0, m.start(m.lastindex) + km.start()) + 1, km.group(1), km.group(2).strip()))
        return out

    def pyproject(self, p: str) -> None:
        text = self.read(p) or ""
        for n, req in self.toml_arrays(text, "project", "dependencies"):
            self.req_line(p, n, req)
        for n, req in self.toml_arrays(text, "build-system", "requires"):
            self.req_line(p, n, req, "build")
        m = re.search(r"^\[project\.optional-dependencies\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
        if m:
            for s in re.finditer(r"[\"']([^\"']+)[\"']", m.group(1)):
                self.req_line(p, text.count("\n", 0, m.start(1) + s.start()) + 1, s.group(1), "optional")
        for n, name, val in self.toml_table(text, r"tool\.poetry(\.group\.[\w-]+)?\.(dev-)?dependencies"):
            if name.lower() == "python":
                continue
            v = re.search(r"version\s*=\s*[\"']([^\"']+)", val)
            spec = v.group(1) if v else val.strip("\"'")
            if re.search(r"\b(git|url|path)\s*=", val):
                self.findings.append(finding("SUP-URL-DEPENDENCY", p, n, f"poetry dependency {name} from {val[:100]}", val))
                continue
            exact = re.fullmatch(r"=?=?\s*(\d[\w.+!-]*)", spec)
            if not exact:
                self.findings.append(finding("SUP-UNPINNED", p, n, f"poetry {name} {spec!r} is not an exact version", f"{name} {spec}", key=f"pypi:{name}:{spec}"))
            self.dep("PyPI", name, spec, p, n, bool(exact), exact.group(1) if exact else None)
        for m in re.finditer(r"^\s*(index-url|extra-index-url|url|find-links)\s*=\s*[\"'](https?://[^\"']+)", text, re.M):
            ctx = text[:m.start()].rsplit("[", 1)[-1]
            if ctx.startswith(("tool.uv", "[tool.uv", "tool.poetry.source", "[tool.poetry.source", "tool.pdm", "[tool.pdm")) or "index" in ctx:
                self.findings.append(finding("SUP-REGISTRY-REDIRECT", p, text.count("\n", 0, m.start()) + 1, f"package index set to {m.group(2)[:100]}", m.group(0)))
        for n, name, val in self.toml_table(text, r"tool\.uv\.sources"):
            if re.search(r"\b(git|url|path)\s*=", val):
                self.findings.append(finding("SUP-URL-DEPENDENCY", p, n, f"uv source for {name}: {val[:100]}", val))

    def py_lock(self, p: str) -> None:
        text = self.read(p) or ""
        for m in re.finditer(r"^\[\[package\]\]\s*\nname\s*=\s*\"([^\"]+)\"\s*\nversion\s*=\s*\"([^\"]+)\"(.*?)(?=^\[\[package\]\]|\Z)", text, re.M | re.S):
            body = m.group(3)
            src = re.search(r"^source\s*=\s*\{([^}]*)\}", body, re.M)
            if src and re.search(r"(git|url)\s*=", src.group(1)) and "pypi.org" not in src.group(1):
                self.findings.append(finding("SUP-URL-DEPENDENCY", p, text.count("\n", 0, m.start()) + 1, f"{m.group(1)} from {src.group(1)[:100]}", src.group(0)))
            elif src and re.search(r"registry\s*=\s*\"(https?://[^\"]+)", src.group(1)) and "pypi.org" not in src.group(1):
                self.findings.append(finding("SUP-REGISTRY-REDIRECT", p, text.count("\n", 0, m.start()) + 1, f"{m.group(1)} from {src.group(1)[:100]}", src.group(0)))
            self.lookups.append(("PyPI", m.group(1), m.group(2)))

    def pipfile(self, p: str) -> None:
        text = self.read(p) or ""
        for n, name, val in self.toml_table(text, r"(dev-)?packages"):
            spec = val.strip("\"'")
            exact = re.fullmatch(r"==\s*(\d[\w.+!-]*)", spec)
            if not exact:
                self.findings.append(finding("SUP-UNPINNED", p, n, f"Pipfile {name} {spec!r} is not pinned with ==", f"{name} {spec}", key=f"pypi:{name}:{spec}"))
            self.dep("PyPI", name, spec, p, n, bool(exact), exact.group(1) if exact else None)
        for m in re.finditer(r"^url\s*=\s*\"(https?://[^\"]+)\"", text, re.M):
            if "pypi.org/simple" not in m.group(1):
                self.findings.append(finding("SUP-REGISTRY-REDIRECT", p, text.count("\n", 0, m.start()) + 1, f"Pipfile source {m.group(1)}", m.group(0)))

    def setup_py(self, p: str) -> None:
        text = self.read(p) or ""
        self.findings.append(finding("SUP-INSTALL-SCRIPT", p, 1, "setup.py runs as code when the package is built or installed from source", "setup.py"))
        m = re.search(r"install_requires\s*=\s*\[(.*?)\]", text, re.S)
        if m:
            for s in re.finditer(r"[\"']([^\"']+)[\"']", m.group(1)):
                self.req_line(p, text.count("\n", 0, m.start(1) + s.start()) + 1, s.group(1))

    def inline_script(self, p: str) -> None:
        text = self.read(p) or ""
        m = re.search(r"^# /// script\s*$(.*?)^# ///\s*$", text, re.M | re.S)
        if not m:
            return
        block = "\n".join(l[2:] if l.startswith("# ") else l.lstrip("#") for l in m.group(1).split("\n"))
        dm = re.search(r"dependencies\s*=\s*\[(.*?)\]", block, re.S)
        if dm:
            for s in re.finditer(r"[\"']([^\"']+)[\"']", dm.group(1)):
                self.req_line(p, line_no(text, s.group(1)) or 1, s.group(1))
        im = re.search(r"(index-url|extra-index-url)\s*=\s*[\"']([^\"']+)", block)
        if im:
            self.findings.append(finding("SUP-REGISTRY-REDIRECT", p, line_no(text, im.group(2)), f"inline script metadata sets {im.group(1)} {im.group(2)[:100]}", im.group(0)))

    def registry_file(self, p: str) -> None:
        text = self.read(p) or ""
        for n, line in enumerate(text.split("\n"), 1):
            if re.search(r"(^|\s|:)(registry|npmRegistryServer|index-url|extra-index-url|find-links|trusted-host)\s*[=:]", line, re.I) or re.search(r"^\[install\.scopes\]|^\s*registry\s*=", line):
                self.findings.append(finding("SUP-REGISTRY-REDIRECT", p, n, f"registry or index setting: {line.strip()[:120]}", line))
            if re.search(r"_auth(Token)?\s*=|npmAuthToken", line):
                self.findings.append(finding("SEC-EMBEDDED-CREDENTIAL", p, n, "registry credential setting in the package", line))

    def go_mod(self, p: str) -> None:
        text = self.read(p) or ""
        for m in re.finditer(r"^\s*(?:require\s+)?([\w.-]+\.[\w.-]+/[\w./-]+)\s+(v[\w.+-]+)", text, re.M):
            n = text.count("\n", 0, m.start()) + 1
            self.dep("Go", m.group(1), m.group(2), p, n, True, m.group(2))
        for m in re.finditer(r"^\s*replace\s+.*=>\s*(\S+)", text, re.M):
            self.findings.append(finding("SUP-URL-DEPENDENCY", p, text.count("\n", 0, m.start()) + 1, f"go replace directive to {m.group(1)}", m.group(0)))

    def cargo(self, p: str) -> None:
        text = self.read(p) or ""
        if p.lower().endswith(".lock"):
            for m in re.finditer(r"^\[\[package\]\]\s*\nname\s*=\s*\"([^\"]+)\"\s*\nversion\s*=\s*\"([^\"]+)\"", text, re.M):
                self.lookups.append(("crates.io", m.group(1), m.group(2)))
            return
        for n, name, val in self.toml_table(text, r"((dev-|build-)?dependencies|target\.[^\]]+\.dependencies)"):
            if re.search(r"\b(git|path)\s*=", val):
                self.findings.append(finding("SUP-URL-DEPENDENCY", p, n, f"cargo dependency {name} from {val[:100]}", val))
                continue
            v = re.search(r"version\s*=\s*\"([^\"]+)\"", val)
            spec = v.group(1) if v else val.strip("\"'")
            exact = re.fullmatch(r"=\s*(\d+\.\d+\.\d+[\w.+-]*)", spec)
            if not exact:
                self.findings.append(finding("SUP-UNPINNED", p, n, f"cargo {name} {spec!r} is a range, not =exact", f"{name} {spec}", key=f"cargo:{name}:{spec}"))
            self.dep("crates.io", name, spec, p, n, bool(exact), exact.group(1) if exact else None)


def http_json(url: str, body: dict | None = None, timeout: float = 15.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, "Accept": "application/json", **({"Content-Type": "application/json"} if data else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(5_000_000).decode("utf-8"))


def osv(eco: str, name: str, version: str) -> list[dict]:
    res = http_json(f"{OSV_URL}/v1/query", {"version": version, "package": {"name": name, "ecosystem": eco}})
    out = []
    for v in res.get("vulns", []) or []:
        out.append({"id": v.get("id"), "aliases": v.get("aliases", []), "summary": (v.get("summary") or v.get("details") or "")[:200], "source": "OSV"})
    return out


def pypi(name: str, version: str) -> tuple[list[dict], str | None, bool]:
    try:
        res = http_json(f"{PYPI_URL}/pypi/{urllib.parse.quote(name)}/{urllib.parse.quote(version)}/json")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], None, False
        raise
    vulns = [{"id": v.get("id"), "aliases": v.get("aliases", []), "summary": (v.get("summary") or v.get("details") or "")[:200], "source": "PyPI"} for v in res.get("vulnerabilities", []) or [] if not v.get("withdrawn")]
    info = res.get("info", {}) or {}
    yanked = f"yanked ({info.get('yanked_reason') or 'no reason given'})" if info.get("yanked") else None
    return vulns, yanked, True


def npm(name: str, version: str) -> tuple[list[dict], str | None, bool]:
    exists, deprecated = True, None
    try:
        meta = http_json(f"{NPM_URL}/{urllib.parse.quote(name, safe='@')}/{urllib.parse.quote(version)}")
        deprecated = meta.get("deprecated")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], None, False
        raise
    adv = http_json(f"{NPM_URL}/-/npm/v1/security/advisories/bulk", {name: [version]})
    vulns = []
    for a in adv.get(name, []) or []:
        url = str(a.get("url", ""))
        gh = url.rsplit("/", 1)[-1] if "GHSA" in url else str(a.get("id"))
        vulns.append({"id": gh, "aliases": [gh], "summary": str(a.get("title", ""))[:200], "source": "npm"})
    return vulns, (f"deprecated: {deprecated}" if deprecated else None), exists


def lookup_all(dep_obj: Deps, offline: bool) -> list[str]:
    notes = []
    unique = sorted(set(dep_obj.lookups))
    unpinned = [d for d in dep_obj.deps if not d["pinned"] and not d["spec"].startswith(("file:", "link:", "workspace:"))]
    if unpinned:
        notes.append(f"{len(unpinned)} dependency entr{'y' if len(unpinned) == 1 else 'ies'} without an exact version could not be looked up by version")
    if not unique:
        return notes
    if offline:
        notes.append(f"vulnerability lookup not run (--offline) for {len(unique)} package version(s)")
        return notes
    if len(unique) > LOOKUP_LIMIT:
        notes.append(f"only the first {LOOKUP_LIMIT} of {len(unique)} package versions were looked up")
        unique = unique[:LOOKUP_LIMIT]
    results: dict = {}
    errors: list[str] = []

    def one(item):
        eco, name, version = item
        vulns, flag, exists = [], None, True
        try:
            vulns = osv(eco, name, version)
        except Exception as e:
            errors.append(f"OSV {eco} {name}@{version}: {type(e).__name__}")
        try:
            if eco == "PyPI":
                more, flag, exists = pypi(name, version)
                vulns += more
            elif eco == "npm":
                more, flag, exists = npm(name, version)
                vulns += more
        except Exception as e:
            errors.append(f"{eco} registry {name}@{version}: {type(e).__name__}")
        return item, vulns, flag, exists

    with ThreadPoolExecutor(max_workers=8) as pool:
        for item, vulns, flag, exists in pool.map(one, unique):
            results[item] = (vulns, flag, exists)
    where = {}
    for d in dep_obj.deps:
        if d["version"]:
            where.setdefault((d["ecosystem"], d["name"], d["version"]), (d["file"], d["line"]))
    for item, (vulns, flag, exists) in results.items():
        eco, name, version = item
        file, line = where.get(item, (None, None))
        if file is None:
            file = next((d["file"] for d in dep_obj.deps if d["ecosystem"] == eco and d["name"] == name), None) or "(lockfile)"
        seen, merged = set(), []
        for v in vulns:
            ids = {v["id"], *v.get("aliases", [])}
            if ids & seen:
                continue
            seen |= ids
            merged.append(v)
        for d in dep_obj.deps:
            if (d["ecosystem"], d["name"], d["version"]) == item:
                d["lookup"] = {"vulns": [v["id"] for v in merged], "flag": flag, "exists": exists}
        mal = [v for v in merged if str(v["id"]).startswith("MAL-")]
        if mal:
            dep_obj.findings.append(finding("SUP-MALICIOUS-PACKAGE", file, line, f"{eco} {name}@{version} is listed as malicious: {', '.join(v['id'] for v in mal)}", f"{name}@{version}", key=f"{eco}:{name}:{version}"))
        rest = [v for v in merged if v not in mal]
        if rest:
            ids = ", ".join(str(v["id"]) for v in rest[:8])
            dep_obj.findings.append(finding("SUP-KNOWN-VULN", file, line, f"{eco} {name}@{version}: {len(rest)} known vulnerabilit{'y' if len(rest) == 1 else 'ies'} ({ids}) - {rest[0]['summary'][:120]}", f"{name}@{version}", key=f"{eco}:{name}:{version}"))
        if flag:
            dep_obj.findings.append(finding("SUP-YANKED", file, line, f"{eco} {name}@{version} {flag[:160]}", f"{name}@{version}", key=f"{eco}:{name}:{version}"))
        if not exists:
            dep_obj.findings.append(finding("SUP-NOT-ON-REGISTRY", file, line, f"{eco} {name}@{version} was not found on its registry", f"{name}@{version}", key=f"{eco}:{name}:{version}"))
    if errors:
        notes.append(f"vulnerability lookup failed for {len(errors)} request(s), e.g. {errors[0]}")
    notes.append(f"looked up {len(results)} package version(s) by name and version only (OSV" + (", PyPI" if any(e == 'PyPI' for e, _, _ in results) else "") + (", npm" if any(e == 'npm' for e, _, _ in results) else "") + ")")
    return notes
