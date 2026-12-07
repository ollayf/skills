from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import deps

MAX_DOWNLOAD = 100 * 1024 * 1024


class FetchError(Exception):
    pass


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="https")
    return env


def git(args: list[str], cwd: Path, binary: bool = False):
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "protocol.file.allow=never", "-c", "core.symlinks=false", *args]
    r = subprocess.run(cmd, cwd=cwd, env=git_env(), capture_output=True, timeout=600)
    if r.returncode != 0:
        raise FetchError(f"git {args[0]} failed: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return r.stdout if binary else r.stdout.decode("utf-8", "replace").strip()


def empty_out(out: Path) -> Path:
    out = out.expanduser().resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise FetchError(f"{out} exists and is not an empty folder")
    out.mkdir(parents=True, exist_ok=True)
    return out


def safe_target(out: Path, rel: str) -> Path:
    if rel.startswith("/") or ".." in Path(rel).parts or "\0" in rel:
        raise FetchError(f"unsafe path in source: {rel!r}")
    real_out = Path(os.path.realpath(out))
    target = real_out / rel
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    real_parent = Path(os.path.realpath(parent))
    if real_parent != real_out and real_out not in real_parent.parents:
        raise FetchError(f"path {rel!r} would be written outside the output folder")
    return target


def repo_url(repo: str) -> str:
    if re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return f"https://github.com/{repo}.git"
    if not repo.startswith("https://"):
        raise FetchError("only https:// repositories or owner/name are accepted")
    return repo


def fetch_git(repo: str, commit: str, path: str, out: Path) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise FetchError("--commit must be a full 40-character commit hash; resolve a branch or tag first")
    out = empty_out(out)
    sub = path.strip("/")
    with tempfile.TemporaryDirectory(prefix="security-scan-skill-git-") as tmp:
        work = Path(tmp)
        git(["init", "-q", "--bare"], work)
        git(["remote", "add", "origin", repo_url(repo)], work)
        git(["fetch", "-q", "--depth", "1", "--no-tags", "origin", commit], work)
        got = git(["rev-parse", "FETCH_HEAD"], work)
        if got != commit:
            raise FetchError(f"fetched {got}, expected {commit}")
        root_tree = git(["rev-parse", f"{commit}^{{tree}}"], work)
        tree = git(["rev-parse", f"{commit}:{sub}"], work) if sub else root_tree
        listing = git(["ls-tree", "-r", "-z", "--full-tree", commit, "--", sub] if sub else ["ls-tree", "-r", "-z", "--full-tree", commit], work, binary=True)
        files, skipped = 0, []
        for entry in listing.split(b"\0"):
            if not entry:
                continue
            meta, name = entry.split(b"\t", 1)
            mode, typ, oid = meta.decode().split()
            full = name.decode("utf-8", "surrogateescape")
            rel = full[len(sub) + 1:] if sub else full
            if typ == "commit":
                skipped.append({"path": rel, "reason": f"submodule at {oid}"})
                safe_target(out, rel + ".SUBMODULE-NOT-FETCHED").write_text(f"submodule {oid}\n")
                continue
            data = git(["cat-file", "blob", oid], work, binary=True)
            if mode == "120000":
                skipped.append({"path": rel, "reason": f"link not extracted (-> {data.decode('utf-8', 'replace')})"})
                continue
            target = safe_target(out, rel)
            target.write_bytes(data)
            os.chmod(target, 0o755 if mode == "100755" else 0o644)
            files += 1
    return {"source": repo, "commit": commit, "path": sub, "tree": tree, "root_tree": root_tree, "files": files, "skipped": skipped, "out": str(out)}


def download(url: str, expect_host: tuple[str, ...]) -> bytes:
    host = urllib.parse.urlsplit(url).hostname or ""
    if not any(host == h or host.endswith("." + h) for h in expect_host):
        raise FetchError(f"refusing download from unexpected host {host}")
    req = urllib.request.Request(url, headers={"User-Agent": deps.USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise FetchError("download larger than 100 MB")
    return data


def extract_tar(data: bytes, out: Path, strip: int) -> tuple[int, list[dict]]:
    files, skipped = 0, []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        for m in tf.getmembers():
            parts = Path(m.name).parts[strip:]
            if not parts:
                continue
            rel = "/".join(parts)
            if m.isdir():
                continue
            if not m.isfile():
                skipped.append({"path": rel, "reason": "link or special entry not extracted" + (f" (-> {m.linkname})" if m.linkname else "")})
                continue
            target = safe_target(out, rel)
            src = tf.extractfile(m)
            target.write_bytes(src.read() if src else b"")
            os.chmod(target, 0o755 if m.mode & stat.S_IXUSR else 0o644)
            files += 1
    return files, skipped


def extract_zip(data: bytes, out: Path) -> tuple[int, list[dict]]:
    files, skipped = 0, []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                skipped.append({"path": info.filename, "reason": "encrypted entry"})
                continue
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                skipped.append({"path": info.filename, "reason": "symlink entry not extracted"})
                continue
            target = safe_target(out, info.filename)
            target.write_bytes(zf.read(info))
            os.chmod(target, 0o755 if (info.external_attr >> 16) & stat.S_IXUSR else 0o644)
            files += 1
    return files, skipped


def fetch_npm(spec: str, out: Path) -> dict:
    name, _, version = spec.rpartition("@")
    if not name or not deps.NPM_EXACT.match(version):
        raise FetchError("give the package as name@exact-version")
    meta = deps.http_json(f"{deps.NPM_URL}/{urllib.parse.quote(name, safe='@')}/{urllib.parse.quote(version)}")
    dist = meta.get("dist", {})
    url = dist.get("tarball", "")
    registry_host = urllib.parse.urlsplit(deps.NPM_URL).hostname or "registry.npmjs.org"
    data = download(url, (registry_host,))
    integrity = dist.get("integrity", "")
    warning = None
    if integrity.startswith("sha512-"):
        if base64.b64encode(hashlib.sha512(data).digest()).decode() != integrity[7:]:
            raise FetchError("tarball does not match the registry's sha512 integrity")
        algorithm = "sha512"
    elif dist.get("shasum"):
        if hashlib.sha1(data).hexdigest() != dist["shasum"]:
            raise FetchError("tarball does not match the registry's shasum")
        algorithm = "sha1"
        warning = ("weak digest: the registry gave only a SHA-1 shasum, so the download was checked against SHA-1, which can be forged; "
                   "the sha256 in this record was computed here, not given by the registry")
        print(f"security-scan-skill fetch: {warning}", file=sys.stderr)
    else:
        raise FetchError("registry gave no integrity value")
    out = empty_out(out)
    files, skipped = extract_tar(data, out, 1)
    scripts = {k: v for k, v in (meta.get("scripts") or {}).items() if k in deps.LIFECYCLE}
    return {"source": f"npm:{name}", "version": version, "tarball": url, "integrity": integrity or dist.get("shasum"), "integrity_algorithm": algorithm, "sha256": hashlib.sha256(data).hexdigest(), "files": files, "skipped": skipped, "install_scripts": scripts, "out": str(out), **({"digest_warning": warning} if warning else {})}


def fetch_pypi(spec: str, out: Path) -> dict:
    m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][0-9A-Za-z.+!-]*)", spec)
    if not m:
        raise FetchError("give the package as name==exact-version")
    name, version = m.groups()
    meta = deps.http_json(f"{deps.PYPI_URL}/pypi/{urllib.parse.quote(name)}/{urllib.parse.quote(version)}/json")
    urls = meta.get("urls", [])
    pick = next((u for u in urls if u.get("packagetype") == "sdist"), None) or next((u for u in urls if u.get("filename", "").endswith("-none-any.whl")), None)
    if not pick:
        raise FetchError("no source distribution or pure-Python wheel for that version")
    data = download(pick["url"], ("files.pythonhosted.org", urllib.parse.urlsplit(deps.PYPI_URL).hostname or "pypi.org"))
    digest = hashlib.sha256(data).hexdigest()
    if digest != pick.get("digests", {}).get("sha256"):
        raise FetchError("download does not match the index's sha256")
    out = empty_out(out)
    if pick["filename"].endswith(".whl") or pick["filename"].endswith(".zip"):
        files, skipped = extract_zip(data, out)
    else:
        files, skipped = extract_tar(data, out, 1)
    return {"source": f"pypi:{name}", "version": version, "file": pick["filename"], "sha256": digest, "yanked": bool(pick.get("yanked")), "files": files, "skipped": skipped, "out": str(out)}


def write_record(record: dict, path: str | None) -> None:
    text = json.dumps(record, indent=2)
    if path:
        Path(path).write_text(text + "\n")
    print(text)
