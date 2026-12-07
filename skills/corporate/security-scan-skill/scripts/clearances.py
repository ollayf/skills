from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
from pathlib import Path

import rules as R

DESCRIPTION = ("Clearances for security-scan-skill: the user's recorded decisions to accept one finding, or one outside host, "
               "for exact files. Written by `scan.py clear` after the user says yes; never by an agent on its own.")


class ClearanceError(Exception):
    pass


def load(path: str | None) -> list[dict]:
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        raise ClearanceError(f"clearances file {p} does not exist")
    try:
        data = json.loads(p.read_text())
    except ValueError as e:
        raise ClearanceError(f"clearances file {p} is not valid JSON: {e}") from e
    items = data.get("clearances") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ClearanceError(f"clearances file {p} has no \"clearances\" list")
    for i, c in enumerate(items):
        problems = validate(c)
        if problems:
            raise ClearanceError(f"clearance #{i + 1} in {p}: {'; '.join(problems)}")
    return items


def validate(c) -> list[str]:
    if not isinstance(c, dict):
        return ["not an object"]
    out = []
    if c.get("scope") not in ("host", "finding"):
        out.append("scope must be host or finding")
    if c.get("scope") == "host" and not c.get("host"):
        out.append("host scope needs host")
    if c.get("scope") == "finding" and not c.get("fingerprint"):
        out.append("finding scope needs fingerprint")
    cov = c.get("covers")
    if not isinstance(cov, dict) or not cov.get("source") or not isinstance(cov.get("files"), dict) or not cov["files"]:
        out.append("covers needs source and a files map of path to sha256")
    elif not all(isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v) for v in cov["files"].values()):
        out.append("covers.files values must be sha256 hex digests")
    if not c.get("reason") or not str(c.get("reason")).strip():
        out.append("reason is required")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(c.get("date", ""))):
        out.append("date must be YYYY-MM-DD")
    return out


def finding_hosts(f: dict) -> list[str]:
    hosts = f.get("hosts") or ([f["host"]] if f.get("host") else [])
    return [h.lower() for h in hosts]


def apply(findings: list[dict], clearances: list[dict], source: str | None, file_hashes: dict[str, str]) -> tuple[list[dict], list[dict]]:
    used: dict[str, list[str]] = {}
    stale = []
    host_cover: dict[str, dict[str, str]] = {}
    by_fingerprint: dict[tuple[str, str], str] = {}
    for c in clearances:
        cov = c["covers"]
        if not source or cov["source"] != source:
            continue
        changed = [p for p, h in cov["files"].items() if file_hashes.get(p) != h]
        if changed:
            stale.append({"id": c.get("id"), "scope": c["scope"], "host": c.get("host"), "fingerprint": c.get("fingerprint"), "changed_files": changed, "reason": c["reason"], "date": c["date"]})
        for p, h in cov["files"].items():
            if file_hashes.get(p) != h:
                continue
            if c["scope"] == "host":
                host_cover.setdefault(p, {}).setdefault(str(c["host"]).lower(), c.get("id"))
            else:
                by_fingerprint[(p, c["fingerprint"])] = c.get("id")
    for f in findings:
        if f.get("cleared_by") or f["code"] in R.UNCLEARABLE:
            continue
        cid = by_fingerprint.get((f["file"], f["fingerprint"]))
        hosts = finding_hosts(f)
        cover = host_cover.get(f["file"], {})
        if not cid and hosts and all(h in cover for h in hosts):
            cid = ",".join(dict.fromkeys(cover[h] for h in hosts))
        if cid:
            f["cleared_by"] = cid
            for one in cid.split(","):
                used.setdefault(one, []).append(f"{f['code']} {f['file']}:{f['line']}")
    applied = [{"id": cid, "covered": items} for cid, items in used.items()]
    return applied, stale


def record(path: str, report: dict, host: str | None, fp: str | None, reason: str, date: str | None) -> dict:
    target = report.get("target", {})
    source = target.get("source")
    if not source:
        raise ClearanceError("the report has no source; rerun the scan with --source")
    hashes = {f["path"]: f["sha256"] for f in report.get("files", []) if f.get("sha256")}
    if host:
        matched = [f for f in report["findings"] if host.lower() in finding_hosts(f)]
    else:
        matched = [f for f in report["findings"] if f["fingerprint"] == fp]
    if not matched:
        raise ClearanceError("no finding in the report matches; nothing recorded")
    if any(f["code"] in R.UNCLEARABLE for f in matched):
        raise ClearanceError("privacy findings cannot be cleared: change the skill in this repository, or list a public term under \"allowed\" in the privacy terms file; nothing recorded")
    files = sorted({f["file"] for f in matched if f["file"] in hashes})
    if not files:
        raise ClearanceError("the matching findings are not tied to a hashed file; nothing recorded")
    p = Path(path)
    data = json.loads(p.read_text()) if p.exists() else {"description": DESCRIPTION, "clearances": []}
    items = data.setdefault("clearances", [])
    day = date or dt.date.today().isoformat()
    entry = {
        "id": f"c-{day}-{len(items) + 1}",
        "scope": "host" if host else "finding",
        **({"host": host} if host else {"fingerprint": fp, "code": matched[0]["code"]}),
        "covers": {"source": source, "version": target.get("version"), "files": {f: hashes[f] for f in files}},
        "reason": reason.strip(),
        "date": day,
        "decided_by": "user",
    }
    problems = validate(entry)
    if problems:
        raise ClearanceError("; ".join(problems))
    items.append(entry)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".clearances-")
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, p)
    return {"entry": entry, "covers_findings": [f"{f['code']} {f['file']}:{f['line']}" for f in matched]}
