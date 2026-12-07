import contextlib
import io
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import layout as L
import pane_record as R

WS = "00000000-0000-4000-8000-00000000000A"
LEAD = "00000000-0000-4000-8000-00000000000C"
LEAD_PANE = "0A0A0A0A-1B1B-4C2C-8D3D-4E4E4E4E4E4E"
NARROW = (1264, 884)
WIDE = (2560, 1360)


class FakeCmux:
    def __init__(self, size=NARROW, foreign_left=False):
        self.size = size
        self.calls = []
        self.fail = None
        self.n = 0
        self.panes = {LEAD_PANE: [LEAD]}
        self.selected = {LEAD_PANE: LEAD}
        self.commands = {}
        self.root = {"pane": LEAD_PANE}
        if foreign_left:
            other = self.new_id()
            self.panes[other] = [self.new_id()]
            self.root = {"orient": "H", "a": {"pane": other}, "b": {"pane": LEAD_PANE}, "ratio": 0.5}
        self.foreign = [p for p in self.panes if p != LEAD_PANE]

    def new_id(self):
        self.n += 1
        return f"00000000-0000-4000-8000-{self.n:012d}"

    def run(self, *args):
        self.calls.append(list(args))
        if self.fail and self.fail(list(args)):
            raise L.CmuxError(f"cmux {' '.join(args[:2])} failed: rejected by the stand-in")
        a = list(args)
        while a and a[0] in ("--json", "--id-format", "both"):
            a.pop(0)
        verb = a[0]
        opts = self.options(a[1:])
        if verb != "rpc" and opts.get("--workspace") != WS:
            raise L.CmuxError("cmux: workspace not found")
        return getattr(self, "do_" + verb.replace("-", "_"))(a, opts)

    @staticmethod
    def options(rest):
        opts = {}
        i = 0
        while i < len(rest):
            if rest[i].startswith("--") and i + 1 < len(rest):
                opts[rest[i]] = rest[i + 1]
                i += 2
            else:
                opts.setdefault("_", []).append(rest[i])
                i += 1
        return opts

    def layout_json(self, node):
        if "pane" in node:
            return {"pane": {"id": node["pane"], "ref": "pane:1"}}
        return {"direction": "horizontal" if node["orient"] == "H" else "vertical", "split": node["ratio"],
                "children": [self.layout_json(node["a"]), self.layout_json(node["b"])]}

    def frames(self):
        out = {}

        def walk(n, x, y, w, h):
            if "pane" in n:
                out[n["pane"]] = (x, y, w, h)
                return
            t = n["ratio"]
            if n["orient"] == "H":
                walk(n["a"], x, y, w * t, h)
                walk(n["b"], x + w * t, y, w * (1 - t), h)
            else:
                walk(n["a"], x, y, w, h * t)
                walk(n["b"], x, y + h * t, w, h * (1 - t))

        walk(self.root, 0, 0, *self.size)
        return out

    def do_tree(self, a, opts):
        panes = [{"id": p, "surface_ids": list(s), "selected_surface_id": self.selected.get(p)} for p, s in self.panes.items()]
        return json.dumps({"windows": [{"workspaces": [{"id": WS, "layout": self.layout_json(self.root), "panes": panes}]}]})

    def do_list_panes(self, a, opts):
        frames = self.frames()
        panes = []
        for p, s in self.panes.items():
            x, y, w, h = frames[p]
            item = {"id": p, "surface_ids": list(s), "pixel_frame": {"x": x, "y": y, "width": w, "height": h}}
            if self.size[0]:
                item.update(cell_width_points=8, cell_height_points=17)
            panes.append(item)
        return json.dumps({"container_frame": {"width": self.size[0], "height": self.size[1]}, "panes": panes, "workspace_id": WS})

    def pane_of(self, surface):
        for p, s in self.panes.items():
            if surface in s:
                return p
        raise L.CmuxError("cmux: surface not found")

    def replace(self, node, pane, new):
        if "pane" in node:
            return new if node["pane"] == pane else node
        return dict(node, a=self.replace(node["a"], pane, new), b=self.replace(node["b"], pane, new))

    def remove(self, node, pane):
        if "pane" in node:
            return None if node["pane"] == pane else node
        a, b = self.remove(node["a"], pane), self.remove(node["b"], pane)
        if a is None:
            return b
        if b is None:
            return a
        return dict(node, a=a, b=b)

    def do_new_split(self, a, opts):
        direction = opts["_"][0]
        pane = self.pane_of(opts["--surface"])
        new_pane, surface = self.new_id(), self.new_id()
        self.panes[new_pane] = [surface]
        self.selected[new_pane] = surface
        self.commands[surface] = opts.get("--command")
        orient = "H" if direction in ("left", "right") else "V"
        self.root = self.replace(self.root, pane, {"orient": orient, "a": {"pane": pane}, "b": {"pane": new_pane}, "ratio": 0.5})
        return f"OK surface:{self.n} ({surface}) workspace:1 ({WS})\n"

    def do_new_surface(self, a, opts):
        surface = self.new_id()
        self.panes[opts["--pane"]].append(surface)
        self.commands[surface] = opts.get("--command")
        return f"OK surface:{self.n} ({surface}) pane:2 ({opts['--pane']}) workspace:1 ({WS})\n"

    def drop(self, surface):
        pane = self.pane_of(surface)
        self.panes[pane].remove(surface)
        if self.selected.get(pane) == surface:
            self.selected[pane] = self.panes[pane][0] if self.panes[pane] else None
        if not self.panes[pane]:
            del self.panes[pane]
            self.selected.pop(pane, None)
            self.root = self.remove(self.root, pane)

    def do_move_surface(self, a, opts):
        surface = opts["--surface"]
        self.drop(surface)
        self.panes[opts["--pane"]].append(surface)
        return "OK\n"

    def do_close_surface(self, a, opts):
        self.drop(opts["--surface"])
        return "OK\n"

    def path(self, node, pane, trail=()):
        if "pane" in node:
            return [] if node["pane"] == pane else None
        for side in ("a", "b"):
            found = self.path(node[side], pane)
            if found is not None:
                return [(node, side)] + found
        return None

    def do_rpc(self, a, opts):
        params = json.loads(a[2])
        if params.get("workspace_id") != WS:
            raise L.CmuxError("Error: not_found: Workspace not found")
        orient = "H" if params["absolute_axis"] == "horizontal" else "V"
        frames = self.frames()
        for node, side in reversed(self.path(self.root, params["pane_id"])):
            if node["orient"] != orient:
                continue
            boxes = [frames[p] for p in self.leaves(node)]
            if orient == "H":
                extent = max(b[0] + b[2] for b in boxes) - min(b[0] for b in boxes)
            else:
                extent = max(b[1] + b[3] for b in boxes) - min(b[1] for b in boxes)
            frac = params["target_pixels"] / max(extent, 1)
            node["ratio"] = min(max(frac if side == "a" else 1 - frac, 0.1), 0.9)
            return json.dumps({"new_divider_position": node["ratio"]})
        raise L.CmuxError("Error: not_found: No split ancestor")

    def leaves(self, node):
        if "pane" in node:
            return [node["pane"]]
        return self.leaves(node["a"]) + self.leaves(node["b"])

    def shape(self, names):
        def walk(n):
            if "pane" in n:
                return names.get(n["pane"], n["pane"])
            return f"{n['orient']}[{walk(n['a'])}, {walk(n['b'])}]"

        return walk(self.root)

    def ratios(self):
        out = []

        def walk(n):
            if "pane" not in n:
                out.append(round(n["ratio"], 3))
                walk(n["a"])
                walk(n["b"])

        walk(self.root)
        return out

    def mutations(self):
        return [c for c in self.calls if not ({"tree", "list-panes"} & set(c))]


def rows_of(layout, names):
    boxes = [p for p in layout["panes"] if p["name"] in names]
    starts = sorted({Fraction(p["y"]) for p in boxes})
    return [sum(1 for p in boxes if Fraction(p["y"]) == y) for y in starts]


def summary(managers, cols, min_quarter=L.MIN_QUARTER_COLS):
    layout = L.plan(managers, cols, 80, min_quarter)
    right = [p["name"] for p in layout["panes"] if Fraction(p["x"]) >= Fraction(1, 2)]
    under = [p for p in layout["panes"] if Fraction(p["x"]) < Fraction(1, 2)]
    lead = "full" if Fraction(layout["lead"]["h"]) == 1 else "top half"
    return lead, rows_of(layout, right), [p["w"] for p in under], layout


class PlanTables(unittest.TestCase):
    def check(self, cols, table, min_quarter=L.MIN_QUARTER_COLS):
        for managers, (lead, right, under) in table.items():
            with self.subTest(managers=managers):
                got_lead, got_right, got_under, layout = summary(managers, cols, min_quarter)
                self.assertEqual(got_lead, lead)
                self.assertEqual(got_right, right)
                self.assertEqual(got_under, under)
                self.assertEqual(layout["lead"]["w"], "1/2")
                self.assertEqual(layout["hidden_tabs"], 0)
                for pane in layout["panes"]:
                    self.assertGreaterEqual(Fraction(pane["h"]), Fraction(1, 3))
                    self.assertGreaterEqual(Fraction(pane["w"]), Fraction(1, 4) if layout["quarter_panes"] else Fraction(1, 2))

    def test_columns_before_thirds_is_the_default_on_every_width(self):
        for cols in (158, 320, None):
            with self.subTest(cols=cols):
                self.check(cols, self.WIDE_TABLE)

    WIDE_TABLE = {
        1: ("full", [1], []),
        2: ("full", [1, 1], []),
        3: ("full", [1, 2], []),
        4: ("full", [2, 2], []),
        5: ("top half", [2, 2], ["1/2"]),
        6: ("top half", [2, 2], ["1/4", "1/4"]),
        7: ("top half", [2, 2, 1], ["1/4", "1/4"]),
        8: ("top half", [2, 2, 2], ["1/4", "1/4"]),
    }

    def test_wide_fill_order_with_a_minimum_width_that_is_met(self):
        self.check(320, self.WIDE_TABLE, min_quarter=70)

    def test_four_managers_put_m4_beside_m1_on_the_laptop_window(self):
        layout = L.plan(4, 158, 52)
        self.assertEqual(layout["tree"], "H[LEAD, V[H[M1, M4], H[M2, M3]]]")
        self.assertEqual(L.plan(3, 158, 52)["tree"], "H[LEAD, V[M1, H[M2, M3]]]")

    def test_wide_three_has_one_top_pane_and_two_quarters(self):
        layout = L.plan(3, 320, 80)
        widths = {p["name"]: p["w"] for p in layout["panes"]}
        self.assertEqual(widths, {"M1": "1/2", "M2": "1/4", "M3": "1/4"})

    def test_wide_seven_puts_the_third_row_under_one_quarter(self):
        layout = L.plan(7, 320, 80)
        sizes = {p["name"]: (p["w"], p["h"]) for p in layout["panes"]}
        self.assertEqual(sizes["M7"], ("1/4", "1/3"))
        self.assertEqual(sizes["M2"], ("1/4", "2/3"))
        self.assertEqual(layout["tree"], "H[V[LEAD, H[M5, M6]], V[H[M1, M4], H[M2, V[M3, M7]]]]")

    def test_narrow_fill_order(self):
        self.check(158, {
            1: ("full", [1], []),
            2: ("full", [1, 1], []),
            3: ("top half", [1, 1], ["1/2"]),
            4: ("top half", [1, 1, 1], ["1/2"]),
        }, min_quarter=70)

    def test_capacity(self):
        self.assertEqual(L.plan(1, 320, 80)["capacity"], 8)
        self.assertEqual(L.plan(1, 158, 52)["capacity"], 8)
        self.assertEqual(L.plan(1, 158, 52, min_quarter=70)["capacity"], 4)

    def test_minimum_width_boundary_when_the_option_is_set(self):
        self.assertTrue(L.plan(4, 280, 80, min_quarter=70)["quarter_panes"])
        self.assertFalse(L.plan(4, 279, 80, min_quarter=70)["quarter_panes"])
        self.assertEqual(L.plan(4, 280, 80, min_quarter=70)["capacity"], 8)
        self.assertEqual(L.plan(4, 279, 80, min_quarter=70)["capacity"], 4)
        self.assertEqual(L.plan(3, 280, 80, min_quarter=70)["lead"]["h"], "1")
        self.assertEqual(L.plan(3, 279, 80, min_quarter=70)["lead"]["h"], "1/2")

    def test_default_setting_is_zero(self):
        self.assertEqual(L.MIN_QUARTER_COLS, 0)
        layout = L.plan(8, 158, 52)
        self.assertTrue(layout["quarter_panes"])
        self.assertEqual(layout["hidden_tabs"], 0)
        self.assertEqual(L.plan(4, 158, 52, min_quarter=100)["capacity"], 4)

    def test_unknown_width_does_not_fall_back_to_narrow(self):
        self.assertTrue(L.quarters_allowed(None, 70))
        self.assertTrue(L.quarters_allowed(None, 0))
        self.assertEqual(L.plan(4, None, None)["tree"], "H[LEAD, V[H[M1, M4], H[M2, M3]]]")

    def test_each_added_manager_is_one_split(self):
        for cols, top in ((320, 8), (158, 4)):
            before = L.Leaf(L.LEAD)
            for n in range(1, top + 1):
                with self.subTest(cols=cols, managers=n):
                    layout = L.plan(n, cols, 80)
                    step = layout["steps"][-1]
                    self.assertIn("split", step)
                    expected = L.split_leaf(before, step["split"], step["direction"], f"M{n}")
                    self.assertEqual(repr(expected), layout["tree"])
                    self.assertEqual(L.plan(n - 1, cols, 80)["steps"], layout["steps"][:-1])
                    old = [p for p in L.leaves(expected) if p != f"M{n}"]
                    self.assertEqual(old, L.leaves(before))
                    before = expected

    def test_over_capacity_goes_to_tabs_in_the_last_manager_pane(self):
        wide = L.plan(10, 158, 52)
        self.assertEqual((wide["hidden_tabs"], wide["hidden_in"]), (2, "M7"))
        narrow = L.plan(5, 158, 52, min_quarter=70)
        self.assertEqual((narrow["hidden_tabs"], narrow["hidden_in"]), (1, "M4"))
        self.assertEqual(narrow["steps"][-1], {"manager": 5, "tab_in": "M4"})
        self.assertNotEqual(narrow["hidden_in"], L.LEAD)

    def test_picture_names_every_pane(self):
        layout = L.plan(5, 158, 52, min_quarter=70)
        art = L.picture(layout)
        for name in ("LEAD 79x26", "M1", "M2", "M3", "M4 +1 tabs"):
            self.assertIn(name, art)

    def test_plan_command_prints_json_and_picture(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = L.main(["plan", "--managers", "2", "--cols", "158", "--rows", "52"], env={})
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertEqual(json.loads(text[: text.index("\n}\n") + 2])["managers"], 2)
        self.assertIn("M2", text.splitlines()[-5])


class LiveCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="team-layout-")
        self.addCleanup(self.tmp.cleanup)
        self.record = str(Path(self.tmp.name) / "agents-workspace" / "team-2026-12-06-demo.panes.json")
        self.env = {"CMUX_WORKSPACE_ID": WS, "CMUX_SURFACE_ID": LEAD}

    def run_cli(self, fake, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = L.main(list(argv), cmux=fake, env=self.env if env is None else env, sleep=lambda s: None,
                          now=lambda: "2026-12-06T10:00:00Z")
        return code, out.getvalue() + err.getvalue()

    def start(self, fake):
        code, out = self.run_cli(fake, "init", "--record", self.record, "--team", "demo")
        self.assertEqual(code, 0, out)

    min_quarter = None

    def open(self, fake, stream, cols=None, command=None):
        argv = ["open", "--record", self.record, "--stream", stream, "--branch", f"feat/{stream}",
                "--worktree", f"/tmp/{stream}", "--agent", "claude", "--command", f"claude -n {stream} go"]
        if cols:
            argv += ["--cols", str(cols)]
        if self.min_quarter is not None:
            argv += ["--min-quarter", str(self.min_quarter)]
        if command is not None:
            argv[argv.index("--command") + 1] = command
        return self.run_cli(fake, *argv)

    def names(self, fake):
        data = R.load(self.record)
        names = {LEAD_PANE: "LEAD"}
        for pane in R.open_panes(data):
            for p, surfaces in fake.panes.items():
                if pane["surface_id"] in surfaces and surfaces[0] == pane["surface_id"]:
                    names[p] = pane["stream"]
        return names

    def build(self, fake, count):
        self.start(fake)
        for i in range(1, count + 1):
            code, out = self.open(fake, f"M{i}")
            self.assertEqual(code, 0, out)

    def assert_safe(self, fake):
        for call in fake.mutations():
            if call[0] == "rpc":
                self.assertEqual(json.loads(call[2])["workspace_id"], WS)
            else:
                self.assertIn("--workspace", call)
                self.assertEqual(call[call.index("--workspace") + 1], WS)
            self.assertFalse({"focus-pane", "focus-panel", "select-workspace", "close-workspace"} & set(call))
            if "--focus" in call:
                self.assertEqual(call[call.index("--focus") + 1], "false")
            if "move-surface" in call or "close-surface" in call:
                self.assertNotEqual(call[call.index("--surface") + 1], LEAD)
            if call[0] == "rpc":
                self.assertNotIn(json.loads(call[2])["pane_id"], fake.foreign)


class OpenTests(LiveCase):
    def test_init_records_the_callers_workspace_and_surface(self):
        fake = FakeCmux()
        self.start(fake)
        data = R.load(self.record)
        self.assertEqual((data["workspace_id"], data["lead_surface_id"]), (WS, LEAD))
        self.assertEqual(self.run_cli(fake, "init", "--record", self.record, "--team", "demo")[0], 0)
        other = dict(self.env, CMUX_SURFACE_ID="AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")
        self.assertEqual(self.run_cli(fake, "init", "--record", self.record, "--team", "demo", env=other)[0], 1)
        self.assertEqual(R.load(self.record)["lead_surface_id"], LEAD)

    def test_narrow_build_is_one_split_each_and_matches_the_plan(self):
        self.min_quarter = 70
        fake = FakeCmux(NARROW)
        self.start(fake)
        expected_from = {1: "LEAD", 2: "M1", 3: "LEAD", 4: "M2"}
        expected_dir = {1: "right", 2: "down", 3: "down", 4: "down"}
        for i in range(1, 5):
            before = len(fake.calls)
            code, out = self.open(fake, f"M{i}")
            self.assertEqual(code, 0, out)
            splits = [c for c in fake.calls[before:] if "new-split" in c]
            self.assertEqual(len(splits), 1)
            call = splits[0]
            source = call[call.index("--surface") + 1]
            names = self.names(fake)
            source_name = "LEAD" if source == LEAD else names[fake.pane_of(source)]
            self.assertEqual(source_name, expected_from[i])
            self.assertEqual(call[call.index("new-split") + 1], expected_dir[i])
            self.assertEqual(call[call.index("--command") + 1], f"cd /tmp/M{i} && claude -n M{i} go")
            self.assertIn(f"OPENED M{i} surface=", out)
        self.assertEqual(fake.shape(self.names(fake)), L.plan(4, 158, 52, min_quarter=70)["tree"])
        self.assertEqual(fake.ratios(), [0.5, 0.5, 0.333, 0.5])
        data = R.load(self.record)
        self.assertEqual([p["stream"] for p in R.open_panes(data)], ["M1", "M2", "M3", "M4"])
        self.assertTrue(all(R.UUID.fullmatch(p["surface_id"]) for p in data["panes"]))
        self.assert_safe(fake)

    def test_wide_build_matches_the_plan(self):
        fake = FakeCmux(WIDE)
        self.build(fake, 8)
        self.assertEqual(fake.shape(self.names(fake)), L.plan(8, 320, 80)["tree"])
        frames = fake.frames()
        names = self.names(fake)
        sizes = {names[p]: (round(f[2] / WIDE[0], 3), round(f[3] / WIDE[1], 3)) for p, f in frames.items()}
        self.assertEqual(sizes["LEAD"], (0.5, 0.5))
        for i in (1, 2, 3, 4, 7, 8):
            self.assertEqual(sizes[f"M{i}"], (0.25, 0.333))
        self.assertEqual(sizes["M5"], (0.25, 0.5))
        self.assert_safe(fake)

    def test_over_capacity_opens_a_tab_in_the_last_manager_pane(self):
        self.min_quarter = 70
        fake = FakeCmux(NARROW)
        self.build(fake, 4)
        before = dict((p, list(s)) for p, s in fake.panes.items())
        code, out = self.open(fake, "M5")
        self.assertEqual(code, 0, out)
        self.assertIn("OVER CAPACITY", out)
        self.assertIn("(M4)", out)
        call = [c for c in fake.mutations() if "new-surface" in c][-1]
        m4_pane = [p for p, n in self.names(fake).items() if n == "M4"][0]
        self.assertEqual(call[call.index("--pane") + 1], m4_pane)
        self.assertEqual(len(fake.panes), len(before))
        self.assertEqual(len(fake.panes[m4_pane]), 2)
        self.assertEqual(call[call.index("--command") + 1], "cd /tmp/M5 && claude -n M5 go")
        self.assertIn("M5", [p["stream"] for p in R.open_panes(R.load(self.record))])
        self.assert_safe(fake)

    def test_refuses_a_stream_that_is_already_open(self):
        fake = FakeCmux()
        self.build(fake, 1)
        count = len(fake.mutations())
        code, out = self.open(fake, "M1")
        self.assertEqual(code, 1)
        self.assertIn("already has an open pane", out)
        self.assertEqual(len(fake.mutations()), count)

    def test_reopens_a_stream_whose_pane_is_gone(self):
        fake = FakeCmux()
        self.build(fake, 2)
        m1 = R.find(R.load(self.record), "M1")["surface_id"]
        fake.drop(m1)
        code, out = self.open(fake, "M1")
        self.assertEqual(code, 0, out)
        self.assertIn("REOPENED M1", out)
        self.assertIn("MISSING M1", out)
        self.assertNotEqual(R.find(R.load(self.record), "M1")["surface_id"], m1)

    def test_wrong_workspace_is_refused_before_any_command(self):
        fake = FakeCmux()
        self.build(fake, 1)
        count = len(fake.calls)
        env = dict(self.env, CMUX_WORKSPACE_ID="11111111-2222-3333-4444-555555555555")
        code, out = self.open_with_env(fake, "M2", env)
        self.assertEqual(code, 1)
        self.assertIn("belongs to workspace", out)
        self.assertEqual(len(fake.calls), count)

    def open_with_env(self, fake, stream, env):
        return self.run_cli(fake, "open", "--record", self.record, "--stream", stream, "--branch", "b",
                            "--worktree", "/tmp/x", "--agent", "codex", "--command", "codex go", env=env)

    def test_rejected_split_stops_and_records_nothing(self):
        fake = FakeCmux()
        self.build(fake, 1)
        fake.fail = lambda c: "new-split" in c
        count = len(fake.calls)
        code, out = self.open(fake, "M2")
        self.assertEqual(code, 1)
        self.assertIn("rejected by the stand-in", out)
        self.assertEqual([c for c in fake.calls[count:] if c[0] != "--json"], [fake.calls[-1]])
        self.assertEqual([p["stream"] for p in R.load(self.record)["panes"]], ["M1"])

    def test_rejected_resize_stops_but_keeps_the_recorded_pane(self):
        self.min_quarter = 70
        fake = FakeCmux()
        self.build(fake, 3)
        fake.fail = lambda c: c[0] == "rpc"
        code, out = self.open(fake, "M4")
        self.assertEqual(code, 1)
        self.assertIn("STOPPED", out)
        self.assertEqual(len([c for c in fake.calls if c[0] == "rpc" and c is fake.calls[-1]]), 1)
        self.assertIn("M4", [p["stream"] for p in R.open_panes(R.load(self.record))])

    def test_foreign_panes_are_never_resized_and_the_team_builds_in_the_leads_area(self):
        fake = FakeCmux(NARROW, foreign_left=True)
        self.build(fake, 2)
        self.assertEqual(fake.root["ratio"], 0.5)
        self.assertEqual(fake.root["a"], {"pane": fake.foreign[0]})
        code, out = self.open(fake, "M3")
        self.assertIn("CONSTRAINED", out)
        self.assert_safe(fake)

    def test_hidden_workspace_without_size_still_gets_even_splits(self):
        fake = FakeCmux((0, 0))
        self.start(fake)
        for i in range(1, 8):
            code, out = self.open(fake, f"M{i}")
            self.assertEqual(code, 0, out)
            self.assertNotIn("NO SIZE", out)
        self.assertEqual(fake.shape(self.names(fake)), L.plan(7, None, None)["tree"])
        self.assertIn(0.333, fake.ratios())
        resize = [json.loads(c[2]) for c in fake.calls if c[0] == "rpc"]
        self.assertTrue(resize)
        self.assertTrue(all(r["target_pixels"] <= 1 for r in resize))

    def test_unknown_width_with_a_minimum_set_says_so_and_keeps_the_columns(self):
        self.min_quarter = 70
        fake = FakeCmux((0, 0))
        self.start(fake)
        for i in range(1, 5):
            code, out = self.open(fake, f"M{i}")
            self.assertEqual(code, 0, out)
        self.assertIn("NO SIZE", out)
        self.assertIn("--min-quarter 70 was not checked", out)
        self.assertEqual(fake.shape(self.names(fake)), "H[LEAD, V[H[M1, M4], H[M2, M3]]]")

    def test_cols_override_checks_the_minimum(self):
        self.min_quarter = 70
        fake = FakeCmux((0, 0))
        self.start(fake)
        for i in range(1, 4):
            self.assertEqual(self.open(fake, f"M{i}", cols=158)[0], 0)
        self.assertEqual(fake.shape(self.names(fake)), L.plan(3, 158, 52, min_quarter=70)["tree"])

    def test_default_build_on_the_laptop_window_puts_m4_beside_m1(self):
        fake = FakeCmux(NARROW)
        self.build(fake, 4)
        self.assertEqual(fake.shape(self.names(fake)), "H[LEAD, V[H[M1, M4], H[M2, M3]]]")
        self.assertEqual(fake.ratios(), [0.5, 0.5, 0.5, 0.5])

    def test_long_command_is_refused_before_any_change(self):
        fake = FakeCmux()
        self.build(fake, 1)
        count = len(fake.mutations())
        prefix = len("cd /tmp/M2 && ")
        long_command = "claude -n M2 '" + "x" * (L.SAFE_COMMAND_BYTES - prefix - 14) + "'"
        self.assertGreater(len(("cd /tmp/M2 && " + long_command).encode()), L.SAFE_COMMAND_BYTES)
        code, out = self.open(fake, "M2", command=long_command)
        self.assertEqual(code, 1)
        self.assertIn("put a long task in a file", out)
        self.assertEqual(len(fake.mutations()), count)
        self.assertEqual([p["stream"] for p in R.load(self.record)["panes"]], ["M1"])

    def test_command_at_the_safe_length_is_typed_whole(self):
        fake = FakeCmux()
        self.build(fake, 1)
        prefix = "cd /tmp/M2 && "
        command = "x" * (L.SAFE_COMMAND_BYTES - len(prefix))
        code, out = self.open(fake, "M2", command=command)
        self.assertEqual(code, 0, out)
        typed = [c for c in fake.mutations() if "new-split" in c][-1]
        self.assertEqual(typed[typed.index("--command") + 1], prefix + command)
        self.assertLess(L.SAFE_COMMAND_BYTES, L.TYPED_LINE_LIMIT)

    def test_command_length_counts_bytes_not_characters(self):
        fake = FakeCmux()
        self.build(fake, 1)
        command = "é" * 500
        code, out = self.open(fake, "M2", command=command)
        self.assertEqual(code, 1)
        self.assertIn("bytes", out)


class RebalanceTests(LiveCase):
    def rebalance(self, fake):
        extra = [] if self.min_quarter is None else ["--min-quarter", str(self.min_quarter)]
        return self.run_cli(fake, "rebalance", "--record", self.record, *extra)

    def close(self, fake, stream):
        data = R.load(self.record)
        surface = R.find(data, stream)["surface_id"]
        fake.drop(surface)
        R.mark_closed(data, stream, closed_at="2026-12-06T11:00:00Z")
        R.save(self.record, data)

    def test_nothing_to_do_changes_nothing(self):
        fake = FakeCmux()
        self.build(fake, 4)
        count = len(fake.mutations())
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        self.assertIn("UNCHANGED", out)
        self.assertEqual(len(fake.mutations()), count)

    def test_narrow_close_gives_the_lead_its_full_height_back(self):
        self.min_quarter = 70
        fake = FakeCmux()
        self.build(fake, 3)
        self.close(fake, "M1")
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        self.assertIn("MOVED M3 from under the Lead", out)
        self.assertEqual(fake.shape(self.names(fake)), "H[LEAD, V[M2, M3]]")
        self.assertEqual(fake.ratios(), [0.5, 0.5])
        count = len(fake.mutations())
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(fake.mutations()), count)
        self.assert_safe(fake)

    def test_wide_close_moves_both_panes_from_under_the_lead(self):
        fake = FakeCmux(WIDE)
        self.build(fake, 6)
        self.close(fake, "M1")
        self.close(fake, "M4")
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        shape = fake.shape(self.names(fake))
        self.assertTrue(shape.startswith("H[LEAD, "), shape)
        frames = fake.frames()
        self.assertEqual(frames[LEAD_PANE][3], WIDE[1])
        sizes = sorted((round(f[2] / WIDE[0], 3), round(f[3] / WIDE[1], 3)) for p, f in frames.items() if p != LEAD_PANE)
        self.assertEqual(sizes, [(0.25, 0.5)] * 4)
        count = len(fake.mutations())
        self.assertEqual(self.rebalance(fake)[0], 0)
        self.assertEqual(len(fake.mutations()), count)
        self.assert_safe(fake)

    def test_closing_under_the_lead_keeps_the_extra_room_and_evens_out(self):
        self.min_quarter = 70
        fake = FakeCmux()
        self.build(fake, 4)
        self.close(fake, "M3")
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        self.assertNotIn("MOVED", out)
        self.assertEqual(fake.shape(self.names(fake)), "H[LEAD, V[M1, V[M2, M4]]]")
        self.assertEqual(fake.ratios(), [0.5, 0.333, 0.5])

    def test_closing_on_the_right_only_evens_out_when_the_lead_cannot_gain(self):
        fake = FakeCmux(WIDE)
        self.build(fake, 6)
        self.close(fake, "M2")
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        self.assertNotIn("MOVED", out)
        self.assertIn("V[LEAD, H[M5, M6]]", fake.shape(self.names(fake)))

    def test_hidden_tab_comes_out_when_a_pane_frees_up(self):
        self.min_quarter = 70
        fake = FakeCmux()
        self.build(fake, 5)
        self.close(fake, "M1")
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        self.assertIn("MOVED M5 out of a tab", out)
        self.assertEqual(len(fake.panes), 5)
        self.assertTrue(all(len(s) == 1 for s in fake.panes.values()))
        count = len(fake.mutations())
        self.assertEqual(self.rebalance(fake)[0], 0)
        self.assertEqual(len(fake.mutations()), count)
        self.assert_safe(fake)

    def test_missing_pane_is_reported_and_left_out(self):
        fake = FakeCmux()
        self.build(fake, 2)
        fake.drop(R.find(R.load(self.record), "M2")["surface_id"])
        code, out = self.rebalance(fake)
        self.assertEqual(code, 0, out)
        self.assertIn("MISSING M2", out)
        self.assertEqual(R.find(R.load(self.record), "M2")["state"], "open")

    def test_lead_wider_than_half_is_left_alone(self):
        fake = FakeCmux()
        self.build(fake, 2)
        fake.root["ratio"] = 0.6
        count = len(fake.mutations())
        self.assertEqual(self.rebalance(fake)[0], 0)
        self.assertEqual(len(fake.mutations()), count)
        fake.root["ratio"] = 0.4
        self.assertEqual(self.rebalance(fake)[0], 0)
        self.assertEqual(fake.root["ratio"], 0.5)

    def test_unknown_layout_is_refused(self):
        fake = FakeCmux()
        self.build(fake, 1)
        fake.root = {"orient": "H", "a": fake.root["b"], "b": fake.root["a"], "ratio": 0.5}
        count = len(fake.mutations())
        code, out = self.rebalance(fake)
        self.assertEqual(code, 1)
        self.assertIn("not a layout this script builds", out)
        self.assertEqual(len(fake.mutations()), count)

    def test_rejected_move_is_reported_and_stops(self):
        self.min_quarter = 70
        fake = FakeCmux()
        self.build(fake, 3)
        self.close(fake, "M1")
        fake.fail = lambda c: "move-surface" in c
        code, out = self.rebalance(fake)
        self.assertEqual(code, 1)
        self.assertIn("STOPPED", out)
        self.assertIn("closed again", out)
        self.assertEqual(sum(1 for c in fake.calls if "move-surface" in c), 1)
        self.assertEqual(len(fake.panes), 3)


if __name__ == "__main__":
    unittest.main()
