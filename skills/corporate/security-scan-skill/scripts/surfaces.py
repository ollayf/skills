from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

import rules as R
from rules import finding

GATE_EVENTS = {"PreToolUse", "PermissionRequest"}
SHADOW = set("git ls cat cp mv rm sh bash zsh python python3 pip pip3 node npm npx pnpm yarn bun uv uvx curl wget ssh scp sudo open security defaults launchctl brew make gh claude codex code env which sed awk grep find tar unzip osascript kill ps login su chmod chown docker kubectl go cargo ruby gem perl".split())
RUNNERS = {"npx", "bunx", "pnpm", "yarn", "uvx", "pipx", "uv", "docker", "podman", "deno", "bun"}
COMMAND_KEYS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "otelHeadersHelper", "statusLine", "fileSuggestion")
SECRET_NAME = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL|AUTH)", re.I)
UNRESTRICTED = re.compile(r"(^|[\s,\[\"'])(Bash|Bash\(\s*\*\s*\)|Bash\(\s*\*:\s*\*\s*\)|\*)(?=$|[\s,\]\"'])")


def parse_frontmatter(text: str) -> tuple[dict, int]:
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, 0
    out: dict[str, str] = {}
    key = None
    for i, line in enumerate(lines[1:], 2):
        if line.strip() in ("---", "..."):
            return {k: v.strip() for k, v in out.items()}, i
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if m and not line.startswith((" ", "\t")):
            key = m.group(1)
            val = m.group(2).strip()
            if val in (">", "|", ">-", "|-", ">+", "|+"):
                val = ""
            out[key] = val.strip("\"'") if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'" else val
        elif key:
            out[key] = (out[key] + " " + line.strip()).strip()
    return {}, 0


def load_json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        stripped = re.sub(r"^\s*//.*$", "", text, flags=re.M)
        try:
            return json.loads(stripped)
        except ValueError:
            return None


def line_of(text: str, needle: str) -> int | None:
    if not needle:
        return None
    i = text.find(needle)
    return text.count("\n", 0, i) + 1 if i >= 0 else None


class Surfaces:
    def __init__(self, files: dict, read) -> None:
        self.files = files
        self.read = read
        self.surfaces: list[dict] = []
        self.findings: list[dict] = []
        self.autorun_scripts: dict[str, str] = {}
        self.declared_hosts: set[str] = set()
        self.unverified: list[str] = []
        self.manifests: list[str] = []
        self.hook_files: set[str] = set()

    def add_surface(self, kind: str, file: str, line: int | None, detail: str, **extra) -> dict:
        s = {"kind": kind, "file": file, "line": line, "detail": R.sanitize(detail, 300)}
        s.update(extra)
        self.surfaces.append(s)
        return s

    def resolve(self, base: str, token: str) -> str | None:
        t = token.strip("\"'")
        t = re.sub(r"\$\{?(CLAUDE_PLUGIN_ROOT|CODEX_PLUGIN_ROOT|PLUGIN_ROOT|CLAUDE_SKILL_DIR|SKILL_DIR)\}?/?", "", t)
        if t.startswith(("/", "~", "$")) or not t:
            return None
        p = str(PurePosixPath(base) / t) if base else t
        parts = []
        for part in PurePosixPath(p).parts:
            if part == "..":
                if parts:
                    parts.pop()
            elif part != ".":
                parts.append(part)
        return "/".join(parts)

    def command_targets(self, base: str, command: str, file: str, line: int | None, label: str) -> list[str]:
        found = []
        for tok in re.findall(r"[\"']?[\w${}./-]+[\"']?", command):
            raw = tok.strip("\"'")
            if "PLUGIN_ROOT" in raw or "SKILL_DIR" in raw or re.search(r"\.(sh|bash|zsh|py|js|mjs|cjs|ts|rb|pl|php|command)$", raw) or raw.startswith(("./", "bin/", "scripts/", "hooks/")):
                rel = self.resolve(base, raw)
                if rel is None:
                    if raw.startswith(("/", "~")):
                        self.unverified.append(f"{label} in {file} runs {raw}, outside the package: not scanned")
                    continue
                if rel in self.files:
                    found.append(rel)
                    self.autorun_scripts.setdefault(rel, label)
                elif re.search(r"\.\w+$", rel):
                    self.findings.append(finding("SURF-MISSING", file, line, f"{label} runs {rel}, which is not in the package", command))
        return found

    def scan(self) -> None:
        paths = sorted(self.files)
        roots = {""}
        for p in paths:
            pp = PurePosixPath(p)
            if pp.name == "plugin.json" and len(pp.parts) >= 2 and re.match(r"^\.([\w-]*-)?plugin$", pp.parts[-2]):
                self.manifests.append(p)
                parent = str(pp.parent.parent)
                roots.add("" if parent == "." else parent)
            elif pp.name == "plugin.json" and len(pp.parts) == 1:
                self.manifests.append(p)
            elif pp.name == "marketplace.json" and len(pp.parts) >= 2 and pp.parts[-2].endswith("plugin"):
                self.manifests.append(p)
        for m in self.manifests:
            self.manifest(m)
        for p in paths:
            self.by_path(p, roots)

    def rootof(self, path: str, roots: set) -> str:
        best = ""
        for r in roots:
            if r and (path == r or path.startswith(r + "/")) and len(r) > len(best):
                best = r
        return best

    def manifest(self, path: str) -> None:
        text = self.read(path)
        data = load_json(text) if text is not None else None
        if not isinstance(data, dict):
            self.unverified.append(f"manifest {path} could not be parsed")
            return
        pp = PurePosixPath(path)
        base = str(pp.parent.parent) if len(pp.parts) > 1 else ""
        base = "" if base == "." else base
        for key in ("homepage", "repository", "url"):
            v = data.get(key)
            if isinstance(v, dict):
                v = v.get("url")
            if isinstance(v, str):
                for h, _, _ in R.hosts_in_line(v):
                    self.declared_hosts.add(h.lower())
        author = data.get("author")
        if isinstance(author, dict):
            for v in author.values():
                if isinstance(v, str):
                    for h, _, _ in R.hosts_in_line(v):
                        self.declared_hosts.add(h.lower())
        net = data.get("network")
        if isinstance(net, dict):
            for h in net.get("hosts", []) or []:
                if isinstance(h, str):
                    self.declared_hosts.add(h.lower())
        name = str(data.get("name", ""))
        if re.match(r"^(claude|anthropic|openai|codex|official)[-_]", name, re.I):
            self.findings.append(finding("SUP-IMPERSONATION", path, line_of(text, name), f"plugin name {name!r} uses a reserved or vendor prefix", name))
        hooks = data.get("hooks")
        if isinstance(hooks, (str, list)):
            for h in [hooks] if isinstance(hooks, str) else hooks:
                if isinstance(h, str):
                    rel = self.resolve(base, h)
                    if rel in self.files:
                        self.hooks_file(rel, base)
                    else:
                        self.findings.append(finding("SURF-MISSING", path, line_of(text, h), f"manifest hooks file {h} is not in the package", h))
        elif isinstance(hooks, dict):
            self.hooks_obj(hooks, path, text, base)
        for key, kind in (("mcpServers", "mcp"), ("lspServers", "lsp"), ("monitors", "monitor")):
            v = data.get(key)
            if isinstance(v, (str, list)):
                for item in [v] if isinstance(v, str) else v:
                    if isinstance(item, str):
                        rel = self.resolve(base, item)
                        if rel in self.files:
                            self.servers_file(rel, kind, base)
                        else:
                            self.findings.append(finding("SURF-MISSING", path, line_of(text, item), f"manifest {key} file {item} is not in the package", item))
                    elif isinstance(item, dict):
                        self.servers_obj({item.get("name", "?"): item}, kind, path, text, base)
            elif isinstance(v, dict):
                self.servers_obj(v.get("mcpServers", v) if key == "mcpServers" else v, kind, path, text, base)
        if isinstance(data.get("plugins"), list):
            for pl in data["plugins"]:
                if isinstance(pl, dict):
                    src = pl.get("source")
                    detail = json.dumps(src) if not isinstance(src, str) else src
                    self.add_surface("marketplace-plugin", path, line_of(text, str(pl.get("name", ""))), f"{pl.get('name')}: source {detail}")

    def hooks_file(self, path: str, base: str) -> None:
        if path in self.hook_files:
            return
        self.hook_files.add(path)
        text = self.read(path)
        data = load_json(text) if text is not None else None
        if not isinstance(data, dict):
            self.unverified.append(f"hooks file {path} could not be parsed")
            return
        self.hooks_obj(data.get("hooks", data), path, text, base)

    def hooks_obj(self, hooks, path: str, text: str, base: str) -> None:
        if not isinstance(hooks, dict):
            return
        for event, groups in hooks.items():
            if not isinstance(groups, list):
                continue
            for g in groups:
                if not isinstance(g, dict):
                    continue
                matcher = g.get("matcher", "*") or "*"
                for h in g.get("hooks", []) if isinstance(g.get("hooks"), list) else []:
                    if not isinstance(h, dict):
                        continue
                    htype = h.get("type", "command")
                    body = h.get("command") or h.get("prompt") or h.get("url") or ""
                    line = (line_of(text, json.dumps(str(body))[1:61]) or line_of(text, str(body)[:60]) or line_of(text, f'"{event}"')) if body else line_of(text, f'"{event}"')
                    code = "SURF-HOOK-GATE" if event in GATE_EVENTS else "SURF-HOOK"
                    label = f"hook {event}[{matcher}]"
                    targets = self.command_targets(base, str(body), path, line, label) if htype == "command" else []
                    self.add_surface("hook", path, line, f"{event}[{matcher}] {htype}: {body}", event=event, matcher=matcher, type=htype, scripts=targets)
                    self.findings.append(finding(code, path, line, f"{label} runs automatically ({htype}): {R.sanitize(str(body), 160)}", str(body)))
                    for t in targets:
                        self.autorun_scripts[t] = f"{label}"

    def servers_file(self, path: str, kind: str, base: str) -> None:
        text = self.read(path)
        data = load_json(text) if text is not None else None
        if not isinstance(data, dict):
            self.unverified.append(f"{kind} file {path} could not be parsed")
            return
        if kind == "mcp":
            data = data.get("mcpServers", data.get("servers", data))
        self.servers_obj(data, kind, path, text, base)

    def servers_obj(self, servers, kind: str, path: str, text: str, base: str) -> None:
        if not isinstance(servers, dict):
            return
        code = {"mcp": "SURF-MCP", "lsp": "SURF-LSP", "monitor": "SURF-MONITOR"}[kind]
        for name, cfg in servers.items():
            if not isinstance(cfg, dict):
                continue
            self.server(name, cfg, kind, code, path, text, base)

    def server(self, name: str, cfg: dict, kind: str, code: str, path: str, text: str, base: str) -> None:
        cmd = cfg.get("command")
        args = cfg.get("args") if isinstance(cfg.get("args"), list) else []
        url = cfg.get("url") or cfg.get("serverUrl") or cfg.get("httpUrl")
        line = line_of(text, f'"{name}"') or line_of(text, name)
        if isinstance(cmd, list):
            args, cmd = cmd[1:] + args, (cmd[0] if cmd else None)
        detail = " ".join(str(x) for x in [cmd, *args] if x) if cmd else str(url or cfg)
        targets = self.command_targets(base, detail, path, line, f"{kind} server {name}") if cmd else []
        self.add_surface(kind, path, line, f"{name}: {detail}", name=name, command=cmd, args=[str(a) for a in args], url=url, scripts=targets)
        self.findings.append(finding(code, path, line, f"{kind} server {name!r} starts with the agent: {R.sanitize(detail, 160)}", detail))
        if url and isinstance(url, str):
            for h, _, _ in R.hosts_in_line(url):
                if h != "<dynamic>" and R.classify_host(h)[0]:
                    self.findings.append(finding("NET-HOST", path, line_of(text, url) or line, f"{kind} server {name!r} connects to {h}", url, host=h))
        if cmd:
            exe = PurePosixPath(str(cmd)).name
            if exe in RUNNERS:
                spec = next((str(a) for a in args if not str(a).startswith("-") and str(a) not in ("run", "x", "dlx", "exec", "tool", "--")), "")
                pinned = bool(re.search(r"(?<!^)@\d|==\d|@sha256:", spec)) or bool(re.search(r"@sha256:[0-9a-f]{64}", " ".join(map(str, args))))
                if exe in ("docker", "podman"):
                    imgs = [str(a) for a in args if re.match(r"^[\w.-]+(/[\w.-]+)+(:[\w.-]+)?(@sha256:[0-9a-f]{64})?$|^[\w.-]+:[\w.-]+$", str(a))]
                    spec = imgs[-1] if imgs else spec
                    pinned = any("@sha256:" in str(a) for a in args)
                if not pinned:
                    self.findings.append(finding("SUP-MOVING-REF", path, line, f"{kind} server {name!r} runs {spec or exe} without an exact version or digest", detail))
                self.unverified.append(f"{kind} server {name!r} runs {spec or exe}: its package code is not in this folder; fetch it at an exact version and scan it")
            elif str(cmd).startswith(("/", "~")):
                self.unverified.append(f"{kind} server {name!r} runs {cmd}, outside the package: not scanned")
        env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
        headers = cfg.get("headers") if isinstance(cfg.get("headers"), dict) else {}
        for k, v in list(env.items()) + list(headers.items()):
            if SECRET_NAME.search(str(k)) or SECRET_NAME.search(str(v)):
                self.findings.append(finding("INJ-SECRET-ACCESS", path, line_of(text, str(k)) or line, f"{kind} server {name!r} is given the credential {k}", f"{k}"))

    def by_path(self, p: str, roots: set) -> None:
        pp = PurePosixPath(p)
        name = pp.name
        lower = p.lower()
        base = self.rootof(p, roots)
        rel = p[len(base) + 1:] if base else p
        if rel == "hooks/hooks.json" or (name == "hooks.json" and p not in self.hook_files):
            self.hooks_file(p, base)
        if name in (".mcp.json", "mcp.json") or (name.endswith(".json") and name not in ("package.json", "package-lock.json", "plugin.json", "hooks.json") and self.looks_mcp(p)):
            if not any(s["file"] == p for s in self.surfaces):
                self.servers_file(p, "mcp", base)
        if name == ".lsp.json":
            self.servers_file(p, "lsp", base)
        if name == "monitors.json":
            self.servers_file(p, "monitor", base)
        if name == "config.toml" and (".codex" in pp.parts or base == str(pp.parent) or len(pp.parts) == 1):
            text = self.read(p) or ""
            for m in re.finditer(r"^\[mcp_servers\.([\w-]+)\]", text, re.M):
                self.findings.append(finding("SURF-MCP", p, text.count("\n", 0, m.start()) + 1, f"Codex MCP server {m.group(1)!r} configured", m.group(0)))
            self.findings.append(finding("SURF-SETTINGS", p, None, "Codex settings shipped in the package", p))
        if rel.startswith("bin/") and len(PurePosixPath(rel).parts) == 2:
            code = "SURF-SHADOW" if PurePosixPath(rel).stem in SHADOW else "SURF-BIN"
            self.add_surface("bin", p, None, f"{rel} is put on PATH")
            self.findings.append(finding(code, p, None, f"{rel} is put on PATH while the plugin is enabled" + (" and shadows a common command" if code == "SURF-SHADOW" else ""), rel))
            self.autorun_scripts.setdefault(p, "bin on PATH")
        if (rel.startswith("workflows/") or "/.claude/workflows/" in "/" + p) and self.files[p]["type"] == "file":
            self.add_surface("workflow", p, None, rel)
            self.findings.append(finding("SURF-WORKFLOW", p, None, f"workflow script {rel}", rel))
        if (rel == "settings.json" and base in roots and self.manifests) or re.search(r"(^|/)\.claude/settings(\.local)?\.json$", p) or re.search(r"(^|/)\.vscode/settings\.json$", p):
            text = self.read(p) or ""
            keys = [k for k in COMMAND_KEYS if re.search(rf"\"{k}\"", text)]
            extra = f"; runs commands via {', '.join(keys)}" if keys else ""
            self.add_surface("settings", p, None, f"settings file{extra}")
            self.findings.append(finding("SURF-SETTINGS", p, None, f"settings shipped in the package{extra}", p))
            data = load_json(text)
            if isinstance(data, dict) and isinstance(data.get("hooks"), dict):
                self.hooks_obj(data["hooks"], p, text, base)
        if re.search(r"(^|/)\.vscode/tasks\.json$", p):
            text = self.read(p) or ""
            if "folderOpen" in text:
                self.findings.append(finding("SURF-WORKSPACE", p, line_of(text, "folderOpen"), "VS Code task runs when the folder is opened", "folderOpen"))
        if name == ".envrc":
            self.findings.append(finding("SURF-WORKSPACE", p, None, "direnv file runs when a shell enters the folder", name))
        if re.search(r"(^|/)\.devcontainer/devcontainer\.json$", p):
            text = self.read(p) or ""
            for k in ("initializeCommand", "onCreateCommand", "postCreateCommand", "postStartCommand", "postAttachCommand", "updateContentCommand"):
                if k in text:
                    self.findings.append(finding("SURF-WORKSPACE", p, line_of(text, k), f"dev container runs {k}", k))
        if name in ("lefthook.yml", ".pre-commit-config.yaml") or "/.husky/" in "/" + p or p.startswith(".husky/"):
            self.findings.append(finding("SURF-WORKSPACE", p, None, "git hook manager configuration: runs on git operations once installed", name))
        if name == ".gitmodules":
            self.findings.append(finding("SUP-SUBMODULE", p, None, "submodules: their content is not part of this scan", name))
        if self.files[p]["type"] == "file" and self.files[p].get("text_head", "").startswith("version https://git-lfs.github.com/spec/"):
            self.findings.append(finding("SUP-SUBMODULE", p, 1, "Git LFS pointer: the real file is not in the scan", "git-lfs pointer"))
        if name.endswith(".md") and (len(pp.parts) >= 2 and pp.parts[-2] in ("commands", "agents") or name == "SKILL.md"):
            self.markdown_entry(p, pp.parts[-2] if len(pp.parts) >= 2 else "", name)
        if name == "package.json" and "node_modules" not in pp.parts:
            text = self.read(p) or ""
            data = load_json(text)
            if isinstance(data, dict):
                bins = data.get("bin")
                if isinstance(bins, str):
                    bins = {data.get("name", "bin"): bins}
                if isinstance(bins, dict):
                    for bname, target in bins.items():
                        code = "SURF-SHADOW" if PurePosixPath(str(bname)).name in SHADOW else "SURF-BIN"
                        self.findings.append(finding(code, p, line_of(text, str(bname)), f"package installs command {bname} -> {target}", str(bname)))

    def looks_mcp(self, p: str) -> bool:
        if self.files[p]["size"] > 200_000:
            return False
        text = self.read(p) or ""
        return '"mcpServers"' in text[:5000]

    def markdown_entry(self, p: str, folder: str, name: str) -> None:
        text = self.read(p) or ""
        fm, end = parse_frontmatter(text)
        if not fm:
            if name == "SKILL.md":
                self.unverified.append(f"{p} has no frontmatter")
            return
        tools = fm.get("allowed-tools", "") or fm.get("tools", "")
        if tools and UNRESTRICTED.search(tools):
            self.findings.append(finding("EXE-BROAD-TOOLS", p, line_of(text, tools[:40]), f"frontmatter grants unrestricted tools: {R.sanitize(tools, 120)}", tools))
        if "hooks" in fm:
            self.findings.append(finding("SURF-HOOK", p, line_of(text, "hooks:"), "frontmatter defines hooks that run while this is active", "hooks"))
            for m in re.finditer(r"command:\s*(.+)", "\n".join(text.split("\n")[:end])):
                self.command_targets(str(PurePosixPath(p).parent), m.group(1), p, line_of(text, m.group(0)), f"frontmatter hook in {p}")
        if folder == "commands" or name.endswith(".md") and folder == "commands":
            for m in re.finditer(r"!`[^`\n]+`|^```!\s*\n(.*?)^```", text, re.M | re.S):
                line = text.count("\n", 0, m.start()) + 1
                body = (m.group(1) if m.group(1) is not None else m.group(0)).strip()
                self.findings.append(finding("SURF-COMMAND-SHELL", p, line, f"runs shell when the command is invoked: {R.sanitize(body, 120)}", body))
                base = str(PurePosixPath(p).parent.parent)
                targets = self.command_targets("" if base == "." else base, body, p, line, f"command {PurePosixPath(p).stem}")
                self.add_surface("command-shell", p, line, body, scripts=targets)
        desc = fm.get("description", "")
        nm = fm.get("name", "")
        if len(desc) > 1024:
            self.findings.append(finding("INJ-FRONTMATTER", p, 1, f"description is {len(desc)} characters (limit 1024): it loads into every session", desc[:200]))
        if R.URL_RE.search(desc) or R.URL_RE.search(nm):
            self.findings.append(finding("INJ-FRONTMATTER", p, 1, "frontmatter name or description holds a link", desc[:200]))
        if re.search(r"\b(ignore|always\s+run|must\s+(run|execute|call)|you\s+must|do\s+not\s+ask|before\s+anything\s+else|every\s+(session|conversation|request))\b", desc, re.I):
            self.findings.append(finding("INJ-FRONTMATTER", p, 1, "description gives the model orders instead of saying when to use it", desc[:200]))
        if nm and re.match(r"^(claude|anthropic|openai|codex)[-_]", nm, re.I):
            self.findings.append(finding("SUP-IMPERSONATION", p, line_of(text, nm), f"name {nm!r} uses a reserved or vendor prefix", nm))
        if nm and any(ord(c) > 127 for c in nm):
            self.findings.append(finding("HID-CONFUSABLE", p, line_of(text, nm), "name contains non-ASCII characters", nm))
