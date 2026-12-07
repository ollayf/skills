from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pane_record as R

MIN_QUARTER_COLS = 0
TYPED_LINE_LIMIT = 1022
SAFE_COMMAND_BYTES = 1000
TOLERANCE = 0.01
LEAD = "LEAD"
RIGHT_AREA = (Fraction(1, 2), Fraction(0), Fraction(1, 2), Fraction(1))
UNDER_AREA = (Fraction(0), Fraction(1, 2), Fraction(1, 2), Fraction(1, 2))
SURFACE_IN_OUTPUT = re.compile(r"surface:\d+ \(([0-9A-Fa-f-]{36})\)")


class LayoutError(Exception):
    pass


class CmuxError(Exception):
    pass


class Leaf:
    def __init__(self, pane: str):
        self.pane = pane

    def __repr__(self):
        return self.pane


class Split:
    def __init__(self, orient: str, a, b, ratio: float = 0.5):
        self.orient = orient
        self.a = a
        self.b = b
        self.ratio = ratio

    def __repr__(self):
        return f"{self.orient}[{self.a!r}, {self.b!r}]"


def leaves(node) -> list[str]:
    if isinstance(node, Leaf):
        return [node.pane]
    return leaves(node.a) + leaves(node.b)


def contains(node, pane: str) -> bool:
    return pane in leaves(node)


def cols(node) -> int:
    if isinstance(node, Leaf):
        return 1
    if node.orient == "H":
        return cols(node.a) + cols(node.b)
    return max(cols(node.a), cols(node.b))


def rows(node) -> int:
    if isinstance(node, Leaf):
        return 1
    if node.orient == "V":
        return rows(node.a) + rows(node.b)
    return max(rows(node.a), rows(node.b))


def grid_ratio(node: Split) -> Fraction:
    if node.orient == "H":
        return Fraction(cols(node.a), cols(node.a) + cols(node.b))
    return Fraction(rows(node.a), rows(node.a) + rows(node.b))


def target_ratio(node: Split, lead: str):
    if contains(node.a, lead):
        return Fraction(1, 2)
    if contains(node.b, lead):
        return Fraction(1, 2)
    return grid_ratio(node)


def frames(node, area, ratio_of) -> dict:
    out: dict = {}

    def walk(n, x, y, w, h):
        if isinstance(n, Leaf):
            out[n.pane] = (x, y, w, h)
            return
        t = ratio_of(n)
        if n.orient == "H":
            walk(n.a, x, y, w * t, h)
            walk(n.b, x + w * t, y, w * (1 - t), h)
        else:
            walk(n.a, x, y, w, h * t)
            walk(n.b, x, y + h * t, w, h * (1 - t))

    walk(node, *area)
    return out


def replace(node, pane: str, new):
    if isinstance(node, Leaf):
        return new if node.pane == pane else node
    return Split(node.orient, replace(node.a, pane, new), replace(node.b, pane, new), node.ratio)


def split_leaf(node, pane: str, direction: str, new_pane: str):
    orient = "H" if direction == "right" else "V"
    return replace(node, pane, Split(orient, Leaf(pane), Leaf(new_pane)))


def parts(root, lead: str):
    if isinstance(root, Leaf):
        if root.pane != lead:
            raise LayoutError("the team area does not hold the Lead's pane")
        return None, None
    if root.orient == "H" and contains(root.a, lead) and not contains(root.b, lead):
        side = root.a
        if isinstance(side, Leaf):
            return root.b, None
        if side.orient == "V" and isinstance(side.a, Leaf) and side.a.pane == lead:
            return root.b, side.b
    if root.orient == "V" and isinstance(root.a, Leaf) and root.a.pane == lead:
        return None, root.b
    raise LayoutError(f"the team area is not a layout this script builds: {root!r}")


def best_split(region, area, quarters: bool, max_rows: int, splittable=None):
    min_width = Fraction(1, 4) if quarters else Fraction(1, 2)
    best = None
    for index, pane in enumerate(leaves(region)):
        if splittable is not None and pane not in splittable:
            continue
        for direction in ("down", "right"):
            candidate = split_leaf(region, pane, direction, "+")
            if rows(candidate) > max_rows:
                continue
            sizes = frames(candidate, area, grid_ratio).values()
            narrowest = min(w for _, _, w, _ in sizes)
            if narrowest < min_width:
                continue
            smallest = min(w * h for _, _, w, h in sizes)
            key = (smallest, narrowest, index, direction == "down")
            if best is None or key > best[0]:
                best = (key, pane, direction)
    return None if best is None else (best[1], best[2])


def choose(root, lead: str, quarters: bool, splittable=None):
    right, under = parts(root, lead)
    if right is None and under is None:
        return lead, "right"
    if right is None:
        raise LayoutError("nothing is right of the Lead while panes sit under it; run rebalance first")
    hit = best_split(right, RIGHT_AREA, quarters, 2, splittable)
    if hit:
        return hit
    if under is None:
        return lead, "down"
    hit = best_split(under, UNDER_AREA, quarters, 1, splittable)
    if hit:
        return hit
    return best_split(right, RIGHT_AREA, quarters, 3, splittable)


def quarters_allowed(width_cols, min_quarter: int) -> bool:
    if min_quarter <= 0:
        return True
    if width_cols is None:
        return True
    return Fraction(width_cols, 4) >= min_quarter


def build(managers: int, quarters: bool):
    root = Leaf(LEAD)
    steps = []
    hidden = 0
    for i in range(1, managers + 1):
        name = f"M{i}"
        hit = choose(root, LEAD, quarters)
        if hit is None:
            hidden += 1
            last = last_manager_pane(root, LEAD)
            steps.append({"manager": i, "tab_in": last})
            continue
        target, direction = hit
        root = split_leaf(root, target, direction, name)
        steps.append({"manager": i, "split": target, "direction": direction})
    return root, steps, hidden


def capacity(quarters: bool) -> int:
    root = Leaf(LEAD)
    n = 0
    while True:
        hit = choose(root, LEAD, quarters)
        if hit is None:
            return n
        n += 1
        root = split_leaf(root, hit[0], hit[1], f"M{n}")


def full_height_capacity(quarters: bool) -> int:
    root = Leaf(LEAD)
    n = 0
    while True:
        hit = choose(root, LEAD, quarters)
        if hit is None or hit == (LEAD, "down"):
            return n
        n += 1
        root = split_leaf(root, hit[0], hit[1], f"M{n}")


def last_manager_pane(root, lead: str, allowed=None):
    right, under = parts(root, lead)
    for region in (right, under):
        if region is not None:
            mine = [p for p in leaves(region) if allowed is None or p in allowed]
            if mine:
                return mine[-1]
    return None


def plan(managers: int, width_cols, height_rows, min_quarter: int = MIN_QUARTER_COLS) -> dict:
    if managers < 0:
        raise LayoutError("managers must be 0 or more")
    quarters = quarters_allowed(width_cols, min_quarter)
    root, steps, hidden = build(managers, quarters)
    sizes = frames(root, (Fraction(0), Fraction(0), Fraction(1), Fraction(1)), lambda n: target_ratio(n, LEAD))

    def describe(name):
        x, y, w, h = sizes[name]
        item = {"name": name, "x": str(x), "y": str(y), "w": str(w), "h": str(h)}
        if width_cols:
            item["cols"] = round(w * width_cols)
        if height_rows:
            item["rows"] = round(h * height_rows)
        return item

    panes = [describe(name) for name in leaves(root) if name != LEAD]
    panes.sort(key=lambda p: int(p["name"][1:]))
    last = last_manager_pane(root, LEAD)
    return {
        "cols": width_cols,
        "rows": height_rows,
        "min_quarter_cols": min_quarter,
        "quarter_panes": quarters,
        "managers": managers,
        "capacity": capacity(quarters),
        "lead": describe(LEAD),
        "panes": panes,
        "hidden_tabs": hidden,
        "hidden_in": last if hidden else None,
        "steps": steps,
        "tree": repr(root),
    }


def picture(layout: dict, width: int = 64, height: int = 16) -> str:
    grid = [[" "] * (width + 1) for _ in range(height + 1)]
    boxes = [layout["lead"]] + layout["panes"]
    for box in boxes:
        x0 = round(Fraction(box["x"]) * width)
        y0 = round(Fraction(box["y"]) * height)
        x1 = round((Fraction(box["x"]) + Fraction(box["w"])) * width)
        y1 = round((Fraction(box["y"]) + Fraction(box["h"])) * height)
        for x in range(x0, x1 + 1):
            for y in (y0, y1):
                grid[y][x] = "+" if grid[y][x] in "+|" or x in (x0, x1) else "-"
        for y in range(y0 + 1, y1):
            for x in (x0, x1):
                grid[y][x] = "+" if grid[y][x] in "+-" else "|"
        label = box["name"]
        if box is not layout["lead"] and layout["hidden_tabs"] and box["name"] == layout["hidden_in"]:
            label += f" +{layout['hidden_tabs']} tabs"
        if "cols" in box:
            label += f" {box['cols']}x{box.get('rows', '?')}"
        cy = (y0 + y1) // 2
        cx = max(x0 + 1, (x0 + x1) // 2 - len(label) // 2)
        for i, ch in enumerate(label[: max(0, x1 - cx)]):
            grid[cy][cx + i] = ch
    return "\n".join("".join(row).rstrip() for row in grid)


class Cmux:
    def __init__(self, binary: str = "cmux"):
        self.binary = binary

    def run(self, *args: str) -> str:
        try:
            proc = subprocess.run([self.binary, *args], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise CmuxError(f"cmux {' '.join(args[:2])} failed: {e}") from e
        out = proc.stdout.strip()
        if proc.returncode != 0 or out.startswith("Error"):
            message = (proc.stderr.strip() or out).splitlines()
            raise CmuxError(f"cmux {' '.join(args[:2])} failed: {message[-1] if message else proc.returncode}")
        return proc.stdout


class Workspace:
    def __init__(self, cmux, workspace_id: str, sleep=time.sleep):
        self.cmux = cmux
        self.id = workspace_id
        self.sleep = sleep
        self.mutations = 0

    def read(self):
        raw = self.cmux.run("--json", "--id-format", "both", "tree", "--workspace", self.id)
        data = json.loads(raw)
        entry = None
        for window in data.get("windows", []):
            for ws in window.get("workspaces", []):
                if str(ws.get("id", "")).lower() == self.id.lower():
                    entry = ws
        if entry is None:
            raise LayoutError(f"workspace {self.id} is not open in cmux")
        geometry = json.loads(self.cmux.run("--json", "--id-format", "both", "list-panes", "--workspace", self.id))
        return State(entry, geometry)

    def mutate(self, *args: str) -> str:
        if "--workspace" not in args or args[args.index("--workspace") + 1] != self.id:
            raise LayoutError(f"refusing a cmux command that does not name workspace {self.id}")
        self.mutations += 1
        return self.cmux.run(*args)

    def resize(self, pane: str, axis: str, target: float) -> dict:
        params = {"workspace_id": self.id, "pane_id": pane, "absolute_axis": axis, "target_pixels": target}
        self.mutations += 1
        return json.loads(self.cmux.run("rpc", "pane.resize", json.dumps(params)))

    def wait_for(self, surface: str, tries: int = 25):
        for _ in range(tries):
            state = self.read()
            pane = state.pane_of(surface)
            if pane and state.in_layout(pane):
                return state, pane
            self.sleep(0.2)
        raise LayoutError(f"surface {surface} did not appear in workspace {self.id}")


def parse_layout(node):
    if "pane" in node:
        return Leaf(str(node["pane"]["id"]).upper())
    kids = node.get("children") or []
    if len(kids) == 1:
        return parse_layout(kids[0])
    if len(kids) != 2:
        raise LayoutError("cmux returned a split with an unexpected number of children")
    orient = "H" if node.get("direction") == "horizontal" else "V"
    return Split(orient, parse_layout(kids[0]), parse_layout(kids[1]), float(node.get("split", 0.5)))


class State:
    def __init__(self, entry: dict, geometry: dict):
        self.root = parse_layout(entry["layout"])
        self.surfaces: dict[str, list[str]] = {}
        self.selected: dict[str, str] = {}
        for pane in entry.get("panes", []):
            pid = str(pane["id"]).upper()
            self.surfaces[pid] = [str(s).upper() for s in pane.get("surface_ids", [])]
            if pane.get("selected_surface_id"):
                self.selected[pid] = str(pane["selected_surface_id"]).upper()
        self.frames: dict[str, tuple] = {}
        self.cell = None
        for pane in geometry.get("panes", []):
            f = pane.get("pixel_frame") or {}
            self.frames[str(pane["id"]).upper()] = (f.get("x", 0), f.get("y", 0), f.get("width", 0), f.get("height", 0))
            if pane.get("cell_width_points") and pane.get("cell_height_points"):
                self.cell = (pane["cell_width_points"], pane["cell_height_points"])

    def pane_of(self, surface: str):
        surface = surface.upper()
        for pane, items in self.surfaces.items():
            if surface in items:
                return pane
        return None

    def in_layout(self, pane: str) -> bool:
        return pane in leaves(self.root)

    def surface_for(self, pane: str) -> str:
        return self.selected.get(pane) or self.surfaces[pane][0]

    def extent(self, node):
        boxes = [self.frames.get(p, (0, 0, 0, 0)) for p in leaves(node)]
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes)
        y1 = max(b[1] + b[3] for b in boxes)
        return max(x1 - x0, 0), max(y1 - y0, 0)


def path_to(node, pane: str, path=()):
    if isinstance(node, Leaf):
        return path if node.pane == pane else None
    return path_to(node.a, pane, path + (0,)) or path_to(node.b, pane, path + (1,))


def at(node, path):
    for step in path:
        node = node.a if step == 0 else node.b
    return node


def team_root(root, panes: list[str]):
    paths = [path_to(root, p) for p in panes]
    common = paths[0]
    for p in paths[1:]:
        n = 0
        while n < min(len(common), len(p)) and common[n] == p[n]:
            n += 1
        common = common[:n]
    return at(root, common)


def anchor(node: Split):
    def free_leaf(n):
        if isinstance(n, Leaf):
            return n.pane
        if n.orient == node.orient:
            return None
        return free_leaf(n.a) or free_leaf(n.b)

    for side, child in ((0, node.a), (1, node.b)):
        pane = free_leaf(child)
        if pane:
            return side, pane
    return None


class Team:
    def __init__(self, record_path: str, cmux=None, env=None, sleep=time.sleep, now=None, min_quarter=MIN_QUARTER_COLS, cols=None):
        self.record_path = record_path
        self.record = R.load(record_path)
        self.env = os.environ if env is None else env
        caller = self.env.get("CMUX_WORKSPACE_ID")
        if caller and caller.lower() != self.record["workspace_id"].lower():
            raise LayoutError(
                f"the Pane record belongs to workspace {self.record['workspace_id']}, but this session runs in {caller}; "
                "run layout.py from the Lead's workspace"
            )
        self.ws = Workspace(cmux or Cmux(), self.record["workspace_id"], sleep)
        self.now = now or (lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.min_quarter = min_quarter
        self.cols_override = cols
        self.notes: list[str] = []
        self.lead_surface = self.record["lead_surface_id"].upper()

    def look(self):
        state = self.ws.read()
        lead = state.pane_of(self.lead_surface)
        if lead is None:
            raise LayoutError(f"the Lead's surface {self.lead_surface} is not in workspace {self.ws.id}")
        team_surfaces: dict[str, str] = {}
        missing = []
        for pane in R.open_panes(self.record):
            where = state.pane_of(pane["surface_id"])
            if where is None:
                missing.append(pane["stream"])
            else:
                team_surfaces[pane["surface_id"].upper()] = where
        team_panes = []
        for where in team_surfaces.values():
            if where not in team_panes and where != lead:
                team_panes.append(where)
        foreign = [p for p in leaves(state.root) if p != lead and p not in team_panes]
        root = team_root(state.root, [lead] + team_panes)
        return state, lead, team_surfaces, team_panes, foreign, root, missing

    def report_context(self, state, lead, foreign, missing, root):
        for stream in missing:
            self.notes.append(
                f"MISSING {stream}: recorded open but its surface is not in the workspace; it is left out of the layout"
            )
        if foreign:
            self.notes.append(
                f"CONSTRAINED: the workspace holds {len(foreign)} pane(s) the team did not open; "
                "the team builds inside the Lead's own area and never moves or resizes them"
            )
        return self.width(state, root)

    def width(self, state, root):
        if self.cols_override:
            return self.cols_override
        w, _ = state.extent(root)
        if state.cell and w > 0:
            return int(w // state.cell[0])
        if self.min_quarter > 0:
            self.notes.append(
                f"NO SIZE: the workspace has no size yet (never shown), so --min-quarter {self.min_quarter} was not checked "
                "and quarter panes are used; pass --cols to check it"
            )
        return None

    def uneven(self, root, lead, foreign) -> list:
        found = []

        def walk(node, path):
            if isinstance(node, Leaf):
                return
            if not any(p in foreign for p in leaves(node)):
                wanted = None
                if contains(node.a, lead):
                    if node.ratio < 0.5 - TOLERANCE:
                        wanted = 0.5
                elif contains(node.b, lead):
                    if node.ratio > 0.5 + TOLERANCE:
                        wanted = 0.5
                else:
                    t = float(grid_ratio(node))
                    if abs(node.ratio - t) > TOLERANCE:
                        wanted = t
                if wanted is not None:
                    found.append((path, wanted, node))
            walk(node.a, path + (0,))
            walk(node.b, path + (1,))

        walk(root, ())
        return found

    def even(self) -> list[str]:
        state, lead, _, _, foreign, root, _ = self.look()
        done = []
        for path, wanted, _ in self.uneven(root, lead, foreign):
            state, lead, _, _, foreign, root, _ = self.look()
            node = at(root, path)
            hit = anchor(node)
            if hit is None:
                self.notes.append(f"UNEVEN: no pane can set the split {node!r}; left as it is")
                continue
            side, pane = hit
            width, height = state.extent(node)
            extent = width if node.orient == "H" else height
            share = wanted if side == 0 else 1 - wanted
            axis = "horizontal" if node.orient == "H" else "vertical"
            self.ws.resize(pane, axis, round(share * max(extent, 1), 4))
            done.append(f"{self.label(state, node.a, lead)} {'|' if node.orient == 'H' else 'over'} {self.label(state, node.b, lead)} at {wanted:.3f}")
        return done

    def label(self, state, node, lead) -> str:
        names = []
        for pane in leaves(node):
            if pane == lead:
                names.append("Lead")
            else:
                names.append("+".join(self.stream_of(s) for s in state.surfaces.get(pane, [])) or "?")
        return names[0] if len(names) == 1 else "(" + ", ".join(names) + ")"

    def verify(self) -> list[str]:
        state, lead, _, _, foreign, root, _ = self.look()
        return [f"{node!r} is at {node.ratio:.3f}, wanted {wanted:.3f}" for _, wanted, node in self.uneven(root, lead, foreign)]

    def place(self, state, target_pane, direction, lead, command=None) -> tuple:
        source = self.lead_surface if target_pane == lead else state.surface_for(target_pane)
        args = ["--id-format", "both", "new-split", direction, "--workspace", self.ws.id, "--surface", source]
        if command:
            args += ["--command", command]
        args += ["--focus", "false"]
        out = self.ws.mutate(*args)
        found = SURFACE_IN_OUTPUT.search(out)
        if not found:
            raise CmuxError(f"cmux new-split printed no surface id: {out.strip()}")
        surface = found.group(1).upper()
        state, pane = self.ws.wait_for(surface)
        return surface, pane, state

    def move_into_split(self, state, surface, target_pane, direction, lead):
        placeholder, pane, state = self.place(state, target_pane, direction, lead)
        try:
            self.ws.mutate("move-surface", "--workspace", self.ws.id, "--surface", surface, "--pane", pane, "--focus", "false")
        except CmuxError as e:
            try:
                self.ws.mutate("close-surface", "--workspace", self.ws.id, "--surface", placeholder)
                left = "the empty pane made for it was closed again"
            except CmuxError:
                left = f"the empty pane made for it is still open (surface {placeholder})"
            raise CmuxError(f"{e}; {left}") from e
        self.ws.mutate("close-surface", "--workspace", self.ws.id, "--surface", placeholder)
        for _ in range(25):
            state = self.ws.read()
            if state.pane_of(placeholder) is None and state.pane_of(surface) == pane:
                return pane
            self.ws.sleep(0.2)
        raise LayoutError(f"moving surface {surface} did not settle")

    def stream_of(self, surface):
        for pane in self.record["panes"]:
            if pane["surface_id"].upper() == surface and pane["state"] == "open":
                return pane["stream"]
        return surface

    def open(self, stream, branch, worktree, agent, command) -> int:
        command = f"cd {shlex.quote(worktree)} && {command}"
        size = len(command.encode("utf-8"))
        if size > SAFE_COMMAND_BYTES:
            raise LayoutError(
                f"the launch command is {size} bytes with its cd prefix; cmux types it into the new shell, which drops "
                f"everything past {TYPED_LINE_LIMIT} bytes and leaves a half-typed line. Keep it to "
                f"{SAFE_COMMAND_BYTES} bytes or fewer: put a long task in a file and have the prompt point at it"
            )
        existing = next((p for p in self.record["panes"] if p["stream"] == stream), None)
        state, lead, team_surfaces, team_panes, foreign, root, missing = self.look()
        if existing and existing["state"] == "open" and existing["surface_id"].upper() in team_surfaces:
            raise LayoutError(f"stream {stream!r} already has an open pane ({existing['surface_id']})")
        width = self.report_context(state, lead, foreign, missing, root)
        quarters = quarters_allowed(width, self.min_quarter)
        hit = choose(root, lead, quarters, set(team_panes) | {lead})
        if hit is None:
            target = last_manager_pane(root, lead, set(team_panes))
            if target is None:
                raise LayoutError("no Manager pane can take a tab")
            out = self.ws.mutate("--id-format", "both", "new-surface", "--workspace", self.ws.id, "--pane", target,
                                 "--type", "terminal", "--command", command, "--focus", "false")
            found = SURFACE_IN_OUTPUT.search(out)
            if not found:
                raise CmuxError(f"cmux new-surface printed no surface id: {out.strip()}")
            surface = found.group(1).upper()
            state, pane = self.ws.wait_for(surface)
            hosts = [self.stream_of(s) for s in state.surfaces.get(pane, []) if s != surface]
            where = f"tab in {', '.join(hosts) or pane}"
            self.notes.append(
                f"OVER CAPACITY: {len(team_panes)} panes is the most this window holds; close Managers that are Absolutely done first. "
                f"{stream} opened as a hidden tab in the last Manager pane ({', '.join(hosts)}); name it in the status table"
            )
        else:
            target, direction = hit
            surface, pane, state = self.place(state, target, direction, lead, command)
            where = f"split {direction} of {'the Lead' if target == lead else ', '.join(self.stream_of(s) for s in state.surfaces.get(target, []))}"
        self.record_open(existing, stream, branch, worktree, agent, surface)
        failed = self.settle()
        print(f"OPENED {stream} surface={surface} pane={pane} ({where})")
        self.print_notes()
        return 1 if failed else 0

    def record_open(self, existing, stream, branch, worktree, agent, surface):
        stamp = self.now()
        if existing is None:
            R.add_pane(self.record, stream=stream, branch=branch, worktree=worktree, surface_id=surface,
                       session_name=stream, agent=agent, opened_at=stamp)
        else:
            if existing["state"] == "open":
                R.mark_closed(self.record, stream, closed_at=stamp)
                self.notes.append(f"REOPENED {stream}: its recorded surface was gone; the record now names the new one")
            R.reopen(self.record, stream, surface_id=surface, opened_at=stamp)
        R.save(self.record_path, self.record)

    def settle(self) -> bool:
        try:
            done = self.even()
        except CmuxError as e:
            self.notes.append(f"STOPPED: {e}; the pane is open and recorded, but the sizes are not even")
            return True
        if done:
            self.notes.append("EVENED " + "; ".join(done))
        off = self.verify()
        for item in off:
            self.notes.append(f"UNEVEN: {item}")
        return bool(off)

    def rebalance(self) -> int:
        state, lead, team_surfaces, team_panes, foreign, root, missing = self.look()
        width = self.report_context(state, lead, foreign, missing, root)
        quarters = quarters_allowed(width, self.min_quarter)
        moved = []
        try:
            right, under = parts(root, lead)
            wanted = min(len(team_surfaces), capacity(quarters))
            if under is not None and wanted <= full_height_capacity(quarters):
                moved += self.reflow(lead, right, under, quarters, set(team_panes))
            moved += self.release_tabs(lead, quarters)
        except (CmuxError, LayoutError) as e:
            self.notes.append(f"STOPPED: {e}")
            self.print_moves(moved)
            self.print_notes()
            return 1
        failed = self.settle()
        self.print_moves(moved)
        if not moved and not any(n.startswith("EVENED") for n in self.notes):
            print("UNCHANGED: the team panes already match the layout")
        self.print_notes()
        return 1 if failed else 0

    def reflow(self, lead, right, under, quarters, team):
        if any(pane not in team for pane in leaves(under)):
            self.notes.append("KEPT: a pane the team did not open sits under the Lead; nothing was moved")
            return []
        plan_right = right
        targets = []
        for pane in leaves(under):
            if plan_right is None:
                hit = (lead, "right")
            else:
                hit = best_split(plan_right, RIGHT_AREA, quarters, 2, team) or best_split(plan_right, RIGHT_AREA, quarters, 3, team)
            if hit is None:
                self.notes.append("KEPT: the right half has no room for the panes under the Lead; they stay")
                return []
            targets.append((pane, hit[0], hit[1]))
            plan_right = Leaf(pane) if plan_right is None else split_leaf(plan_right, hit[0], hit[1], pane)
            team = team | {pane}
        actual: dict[str, str] = {}
        steps = []
        for pane, target, direction in targets:
            state = self.ws.read()
            surfaces = list(state.surfaces.get(pane, []))
            new_pane = self.move_into_split(state, surfaces[0], actual.get(target, target), direction, lead)
            for extra in surfaces[1:]:
                self.ws.mutate("move-surface", "--workspace", self.ws.id, "--surface", extra, "--pane", new_pane, "--focus", "false")
            actual[pane] = new_pane
            steps.append(f"MOVED {', '.join(self.stream_of(s) for s in surfaces)} from under the Lead to the right half")
        return steps

    def release_tabs(self, lead, quarters):
        steps = []
        while True:
            state, lead, team_surfaces, team_panes, foreign, root, _ = self.look()
            crowded = None
            for pane in team_panes:
                ours = [s for s in state.surfaces.get(pane, []) if s in team_surfaces]
                if len(ours) > 1:
                    crowded = (pane, ours[-1])
            if crowded is None:
                return steps
            hit = choose(root, lead, quarters, set(team_panes) | {lead})
            if hit is None:
                return steps
            surface = crowded[1]
            self.move_into_split(state, surface, hit[0], hit[1], lead)
            steps.append(f"MOVED {self.stream_of(surface)} out of a tab into its own pane")

    @staticmethod
    def print_moves(moved):
        for line in moved:
            print(line)

    def print_notes(self):
        for note in self.notes:
            print(note)


def init(record_path: str, team: str, env=None, cmux=None) -> int:
    env = os.environ if env is None else env
    workspace = env.get("CMUX_WORKSPACE_ID")
    surface = env.get("CMUX_SURFACE_ID")
    if not workspace or not surface:
        raise LayoutError("CMUX_WORKSPACE_ID and CMUX_SURFACE_ID are not set; run init from the Lead's cmux terminal")
    path = Path(record_path)
    if path.exists():
        data = R.load(path)
        if data["workspace_id"].lower() == workspace.lower() and data["lead_surface_id"].lower() == surface.lower():
            print(f"EXISTS {path} (same workspace and Lead; unchanged)")
            return 0
        raise LayoutError(f"{path} already exists for another workspace or Lead; it was not changed")
    state = Workspace(cmux or Cmux(), workspace).read()
    if state.pane_of(surface) is None:
        raise LayoutError(f"surface {surface} is not in workspace {workspace}")
    R.save(path, R.new(team, workspace.upper(), surface.upper()))
    print(f"CREATED {path} workspace={workspace.upper()} lead={surface.upper()}")
    return 0


def plan_command(args, env, cmux) -> int:
    width, height = args.cols, args.rows
    if width is None or height is None:
        workspace = env.get("CMUX_WORKSPACE_ID")
        if not workspace:
            raise LayoutError("pass --cols and --rows, or run inside cmux")
        state = Workspace(cmux or Cmux(), workspace).read()
        w, h = state.extent(state.root)
        if state.cell and w > 0:
            width = width or int(w // state.cell[0])
            height = height or int(h // state.cell[1])
    layout = plan(args.managers, width, height, args.min_quarter)
    print(json.dumps(layout, indent=2))
    print(picture(layout))
    return 0


def parser():
    p = argparse.ArgumentParser(prog="layout.py", description="Place a cmux agent team's panes.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="start a Pane record from the caller's workspace and surface")
    s.add_argument("--record", required=True)
    s.add_argument("--team", required=True)
    s = sub.add_parser("plan", help="print the target layout; changes nothing")
    s.add_argument("--managers", type=int, required=True)
    s.add_argument("--cols", type=int)
    s.add_argument("--rows", type=int)
    s.add_argument("--min-quarter", type=int, default=MIN_QUARTER_COLS)
    s = sub.add_parser("open", help="open the next Manager pane where the plan puts it")
    for name in ("record", "stream", "branch", "worktree", "command"):
        s.add_argument(f"--{name}", required=True)
    s.add_argument("--agent", required=True, choices=R.AGENTS)
    s.add_argument("--cols", type=int)
    s.add_argument("--min-quarter", type=int, default=MIN_QUARTER_COLS)
    s = sub.add_parser("rebalance", help="re-flow the open team panes for the current count")
    s.add_argument("--record", required=True)
    s.add_argument("--cols", type=int)
    s.add_argument("--min-quarter", type=int, default=MIN_QUARTER_COLS)
    return p


def main(argv=None, cmux=None, env=None, sleep=time.sleep, now=None) -> int:
    args = parser().parse_args(argv)
    env = os.environ if env is None else env
    try:
        if args.cmd == "init":
            return init(args.record, args.team, env, cmux)
        if args.cmd == "plan":
            return plan_command(args, env, cmux)
        team = Team(args.record, cmux, env, sleep, now, args.min_quarter, args.cols)
        if args.cmd == "open":
            if not os.path.isabs(args.worktree):
                raise LayoutError("--worktree must be an absolute path")
            return team.open(args.stream, args.branch, args.worktree, args.agent, args.command)
        return team.rebalance()
    except (LayoutError, R.RecordError, CmuxError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
