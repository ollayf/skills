from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

FORMAT = 1
STATES = ("open", "closed")
AGENTS = ("claude", "codex")
UUID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
PANE_REQUIRED = ("stream", "branch", "worktree", "surface_id", "session_name", "agent", "state", "opened_at")
PANE_OPTIONAL = ("closed_at", "resume", "final_message")


class RecordError(Exception):
    pass


def path_for(main_checkout: str | Path, date: str, name: str) -> Path:
    return Path(main_checkout) / "agents-workspace" / f"team-{date}-{name}.panes.json"


def new(team: str, workspace_id: str, lead_surface_id: str) -> dict:
    data = {"format": FORMAT, "team": team, "workspace_id": workspace_id, "lead_surface_id": lead_surface_id, "panes": []}
    validate(data)
    return data


def validate(data) -> None:
    if not isinstance(data, dict):
        raise RecordError("pane record is not an object")
    if data.get("format") != FORMAT:
        raise RecordError(f"pane record format is {data.get('format')!r}, expected {FORMAT}")
    if not data.get("team") or not isinstance(data["team"], str):
        raise RecordError("pane record needs a team name")
    for key in ("workspace_id", "lead_surface_id"):
        if not isinstance(data.get(key), str) or not UUID.fullmatch(data[key]):
            raise RecordError(f"pane record {key} must be a cmux UUID")
    panes = data.get("panes")
    if not isinstance(panes, list):
        raise RecordError("pane record needs a panes list")
    seen_streams: set[str] = set()
    seen_surfaces: set[str] = set()
    for i, pane in enumerate(panes):
        where = f"pane #{i + 1}"
        if not isinstance(pane, dict):
            raise RecordError(f"{where} is not an object")
        missing = [k for k in PANE_REQUIRED if not pane.get(k)]
        if missing:
            raise RecordError(f"{where} is missing {', '.join(missing)}")
        unknown = [k for k in pane if k not in PANE_REQUIRED + PANE_OPTIONAL]
        if unknown:
            raise RecordError(f"{where} has unknown keys {', '.join(sorted(unknown))}")
        if not UUID.fullmatch(pane["surface_id"]):
            raise RecordError(f"{where} surface_id must be a cmux UUID")
        if pane["surface_id"].lower() == data["lead_surface_id"].lower():
            raise RecordError(f"{where} is the lead's own surface")
        if pane["state"] not in STATES:
            raise RecordError(f"{where} state must be one of {', '.join(STATES)}")
        if pane["agent"] not in AGENTS:
            raise RecordError(f"{where} agent must be one of {', '.join(AGENTS)}")
        if not os.path.isabs(pane["worktree"]):
            raise RecordError(f"{where} worktree must be an absolute path")
        if pane["state"] == "closed" and not pane.get("closed_at"):
            raise RecordError(f"{where} is closed but has no closed_at")
        if pane["stream"] in seen_streams:
            raise RecordError(f"stream {pane['stream']!r} is recorded twice")
        if pane["state"] == "open" and pane["surface_id"].lower() in seen_surfaces:
            raise RecordError(f"surface {pane['surface_id']} is recorded twice as open")
        seen_streams.add(pane["stream"])
        if pane["state"] == "open":
            seen_surfaces.add(pane["surface_id"].lower())


def load(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise RecordError(f"pane record {p} does not exist")
    try:
        data = json.loads(p.read_text())
    except ValueError as e:
        raise RecordError(f"pane record {p} is not valid JSON: {e}") from e
    validate(data)
    return data


def save(path: str | Path, data: dict) -> None:
    validate(data)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".panes-")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, p)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def find(data: dict, stream: str) -> dict:
    for pane in data["panes"]:
        if pane["stream"] == stream:
            return pane
    raise RecordError(f"no pane recorded for stream {stream!r}")


def open_panes(data: dict) -> list[dict]:
    return [p for p in data["panes"] if p["state"] == "open"]


def add_pane(data: dict, *, stream: str, branch: str, worktree: str, surface_id: str, session_name: str, agent: str, opened_at: str) -> dict:
    pane = {
        "stream": stream,
        "branch": branch,
        "worktree": worktree,
        "surface_id": surface_id,
        "session_name": session_name,
        "agent": agent,
        "state": "open",
        "opened_at": opened_at,
    }
    data["panes"].append(pane)
    try:
        validate(data)
    except RecordError:
        data["panes"].pop()
        raise
    return pane


def mark_closed(data: dict, stream: str, *, closed_at: str, resume: str | None = None, final_message: str | None = None) -> dict:
    pane = find(data, stream)
    if pane["state"] == "closed":
        raise RecordError(f"stream {stream!r} is already recorded as closed")
    before = dict(pane)
    pane["state"] = "closed"
    pane["closed_at"] = closed_at
    if resume:
        pane["resume"] = resume
    if final_message:
        pane["final_message"] = final_message
    try:
        validate(data)
    except RecordError:
        pane.clear()
        pane.update(before)
        raise
    return pane


def reopen(data: dict, stream: str, *, surface_id: str, opened_at: str) -> dict:
    pane = find(data, stream)
    if pane["state"] == "open":
        raise RecordError(f"stream {stream!r} is already recorded as open")
    before = dict(pane)
    pane["state"] = "open"
    pane["surface_id"] = surface_id
    pane["opened_at"] = opened_at
    pane.pop("closed_at", None)
    try:
        validate(data)
    except RecordError:
        pane.clear()
        pane.update(before)
        raise
    return pane
