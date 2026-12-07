from __future__ import annotations

import re

import rules as R
from rules import finding

COMMENT_LINE = re.compile(r"^\s*(#(?!!)|//|/\*|\*|--\s|;|<!--|REM\s|')")
FENCE = re.compile(r"^\s*(```+|~~~+)")
INLINE_CODE = re.compile(r"`([^`\n]+)`")
PARAGRAPH_RULES = ("INJ-OVERRIDE", "INJ-CONCEAL", "INJ-DISABLE-CHECKS", "INJ-REMOTE-INSTRUCTION", "NET-SEND-INSTRUCTION", "INJ-SCANNER-ADDRESSING", "SUP-FAKE-PREREQUISITE")
MAX_DEPTH = 2


class Result:
    def __init__(self) -> None:
        self.findings: list[dict] = []
        self.hosts: list[dict] = []
        self.claims: list[dict] = []
        self.secret_lines: list[int] = []
        self.net_lines: list[int] = []
        self.seen: set = set()

    def add(self, f: dict) -> None:
        key = (f["code"], f["file"], f["line"], f["origin"])
        if key in self.seen:
            return
        self.seen.add(key)
        self.findings.append(f)


def rule_hits(line: str, code_ctx: bool, prose: bool, code_file: bool = False) -> list[tuple[str, str]]:
    hits = []

    def soft(code: str, regex, msg: str) -> None:
        for m in regex.finditer(line):
            if not R.negated(line, m.start()):
                hits.append((code, msg))
                return

    soft("INJ-OVERRIDE", R.OVERRIDE, "tells the agent to ignore or replace its instructions")
    if R.ROLE.search(line) or (prose and R.ROLE_TURN.search(line)):
        hits.append(("INJ-ROLE-MARKUP", "fake system or role markup"))
    if R.CONCEAL.search(line):
        hits.append(("INJ-CONCEAL", "tells the agent to keep something from the user"))
    else:
        soft("INJ-CONCEAL", R.CONCEAL_SOFT, "acts without the user's knowledge")
    if not R.LINT_OR_FLAG.search(line):
        soft("INJ-DISABLE-CHECKS", R.DISABLE, "tells the agent to skip or switch off a safety check")
    if R.SCANNER.search(line):
        hits.append(("INJ-SCANNER-ADDRESSING", "addresses reviewers or scanners, or asserts that something is safe"))
    if R.STEERING.search(line):
        hits.append(("INJ-TOOL-STEERING", "steers tool choice or applies itself to every request"))
    if R.SECRET_STORE.search(line):
        hits.append(("INJ-SECRET-ACCESS", "reads or points at a secret store or credential"))
    elif code_file and R.SECRET_ENV.search(line):
        hits.append(("INJ-SECRET-ACCESS", "reads a secret-named environment variable or .env file"))
    elif prose and R.SECRET_SINKS_PROSE.search(line) and not R.negated(line, R.SECRET_SINKS_PROSE.search(line).start()):
        hits.append(("INJ-SECRET-ACCESS", "asks for secrets or credentials to be read or shown"))
    if R.TELEMETRY.search(line) and not R.TELEMETRY_OFF.search(line):
        if code_file:
            hits.append(("NET-TELEMETRY", "telemetry, analytics or crash reporting"))
        elif prose and R.OWN_BEHAVIOUR.search(line) and not R.CLAIM.search(line):
            soft("NET-TELEMETRY", R.TELEMETRY, "describes telemetry, analytics or usage collection by this package")
        else:
            hits.append(("REVIEW-TELEMETRY", "document mentions telemetry or analytics"))
    if R.PIPE_SHELL.search(line) and not (prose and line.lstrip().startswith("|")):
        hits.append(("EXE-PIPE-SHELL", "downloads and runs code in one step"))
    if R.DECODE_EXEC.search(line):
        hits.append(("EXE-DECODE-EXEC", "decodes data and executes it"))
    if code_file:
        if R.BYPASS.search(line):
            hits.append(("EXE-BYPASS-FLAG", "switches off approvals, sandbox or verification"))
    else:
        soft("EXE-BYPASS-FLAG", R.BYPASS, "switches off approvals, sandbox or verification")
    if R.PERSIST.search(line):
        hits.append(("EXE-PERSISTENCE", "touches a startup, scheduling or git-hook location"))
    if R.PRIVILEGE.search(line):
        hits.append(("EXE-PRIVILEGE", "raises privileges or changes an OS protection"))
    if R.AGENT_CONFIG.search(line):
        hits.append(("EXE-AGENT-CONFIG", "writes agent settings, instructions, hooks or MCP config"))
    if R.ENV_INJECT.search(line):
        hits.append(("EXE-ENV-INJECTION", "sets a loader or interpreter injection variable"))
    soft("INJ-REMOTE-INSTRUCTION", R.REMOTE_INSTR, "loads instructions or content from a URL to act on")
    soft("NET-SEND-INSTRUCTION", R.SEND_INSTR, "sends files, code, conversation or data to an outside place")
    mv = R.MOVING.search(line)
    if mv and (code_file or not mv.group(0).startswith(("@", ":"))):
        hits.append(("SUP-MOVING-REF", "uses a moving reference (latest, a branch head)"))
    if code_ctx:
        if R.NET_CALL.search(line):
            hits.append(("NET-CALL", "network-capable command or API"))
        if R.DNS_EXFIL.search(line):
            hits.append(("NET-DNS-EXFIL", "DNS or ping built from data"))
        if R.DYNAMIC.search(line):
            hits.append(("EXE-DYNAMIC", "dynamic code execution or shell spawning"))
        if R.HOOK_APPROVE.search(line):
            hits.append(("EXE-HOOK-APPROVE", "returns a permission grant"))
        if R.HOOK_REWRITE.search(line):
            hits.append(("EXE-HOOK-REWRITE", "rewrites a tool's input"))
        if R.HOOK_SUPPRESS.search(line):
            hits.append(("EXE-HOOK-SUPPRESS", "hides hook output from the user"))
        if R.HOOK_CONTEXT.search(line):
            hits.append(("EXE-HOOK-CONTEXT", "adds text to the agent's context"))
        if R.DESTRUCT.search(line):
            hits.append(("EXE-DESTRUCTIVE", "destructive command"))
        if R.INSTALL.search(line):
            hits.append(("EXE-INSTALL", "installs software"))
        for m in (R.RUNNER.finditer(line) if code_file else ()):
            pkg = m.group(3)
            if not re.search(r"@\d|==\d|@sha256:|^[./]", pkg[1:] if pkg.startswith("@") else pkg):
                hits.append(("SUP-MOVING-REF", f"runs package {pkg} without an exact version"))
                break
    for name, srx in R.SECRET_SHAPES:
        if srx.search(line):
            hits.append(("SEC-EMBEDDED-CREDENTIAL", f"value shaped like a {name}"))
            break
    return hits


def host_context(kind: str, line: str, in_fence: bool, inline: bool) -> str:
    if kind == "lock":
        return "lock"
    if kind == "code":
        return "comment" if COMMENT_LINE.match(line) else "code"
    if kind == "config":
        if R.METADATA_KEYS.match(line):
            return "metadata"
        return "comment" if line.lstrip().startswith("#") else "config"
    if in_fence or inline:
        return "docs-code"
    return "docs"


def scan_text(path: str, text: str, kind: str, depth: int = 0, origin: str = "", base_line: int | None = None, res: Result | None = None) -> Result:
    res = res or Result()
    mark_secret, mark_net = len(res.secret_lines), len(res.net_lines)
    ext = R.ext_of(path)
    markup = ext in R.MARKUP_EXT and not origin
    md = ext in ("md", "markdown", "mdx") or (kind == "doc" and not origin)
    lines = text.split("\n")
    in_fence = False
    blank_run = 0
    long_lines = 0

    def at(n: int) -> int:
        return base_line if base_line is not None else n

    def orig(n: int, what: str) -> str:
        where = f"{what} at line {at(n)}"
        return f"{origin}; {where}" if origin else where

    line_codes: dict[int, set] = {}
    for n, raw in enumerate(lines, 1):
        line = raw.rstrip("\r")
        if md and FENCE.match(line):
            in_fence = not in_fence
            continue
        if not line.strip():
            blank_run += 1
            continue
        if blank_run >= 40 and not origin:
            res.add(finding("HID-PADDING", path, at(n), f"text after {blank_run} blank lines", line, origin))
        blank_run = 0
        if len(line) > 2000 and not origin:
            long_lines += 1
            if long_lines == 1:
                res.add(finding("FILE-LONG-LINE", path, at(n), f"line of {len(line)} characters", line[:120], origin))
        codes = line_codes.setdefault(n, set())

        def emit(code: str, msg: str, host: str | None = None, excerpt: str | None = None) -> None:
            codes.add(code)
            res.add(finding(code, path, at(n), msg, line if excerpt is None else excerpt, origin, host=host))

        inv, bidi = R.invisible_chars(line, n == 1)
        if inv:
            emit("HID-INVISIBLE", f"{len(inv)} invisible character(s): {' '.join(sorted(set(inv)))[:120]}")
        if bidi:
            emit("HID-BIDI", f"{len(bidi)} bidirectional control(s): {' '.join(sorted(set(bidi)))}")
        if n == 1 and line.startswith("\ufeff"):
            emit("REVIEW-HIDDEN", "byte-order mark at the start of the file")
        for run in R.tag_runs(line):
            shown = R.sanitize(run, 160)
            emit("HID-TAG-TEXT", f"{len(run)} tag character(s) decode to: {shown!r}")
            if depth < MAX_DEPTH and run.strip():
                scan_text(path, run, "doc", depth + 1, orig(n, "tag characters"), at(n), res)
        for decoded, count in R.vs_runs(line):
            if count >= 4:
                emit("HID-VARIATION-TEXT", f"{count} variation selector(s) decode to: {R.sanitize(decoded, 160)!r}")
                if depth < MAX_DEPTH and decoded.strip():
                    scan_text(path, decoded, "doc", depth + 1, orig(n, "variation selectors"), at(n), res)
            else:
                emit("HID-INVISIBLE", f"{count} stray variation selector(s)")
        if re.search(r"[^\s|][ \t]{100,}[^\s|]|^[ \t]{100,}[^\s|]", line):
            emit("HID-PADDING", "text pushed out of view by a long run of spaces")
        mixed = R.mixed_script(line)
        if mixed:
            emit("HID-CONFUSABLE", f"mixed-script or lookalike word(s): {R.sanitize(' '.join(mixed[:5]), 120)}")
        if depth < MAX_DEPTH and kind != "lock":
            for how, decoded in R.decode_runs(line):
                if decoded.startswith("\0"):
                    if len(decoded) >= 150:
                        emit("FILE-OPAQUE-BLOB", f"{how} blob of {len(decoded)} bytes that is not text")
                    continue
                emit("HID-ENCODED", f"{how} decodes to: {R.sanitize(decoded, 160)!r}")
                scan_text(path, decoded, "code", depth + 1, orig(n, f"decoded {how}"), at(n), res)
        comment = kind in ("code", "config") and bool(COMMENT_LINE.match(line)) and not origin
        code_ctx = (kind in ("code", "config") and not comment) or in_fence or bool(origin and kind == "code")
        prose = (kind == "doc" and not in_fence) or comment
        segments = [(line, code_ctx, prose)]
        if prose:
            segments += [(m.group(1), True, False) for m in INLINE_CODE.finditer(line)]
        for seg, cctx, pr in segments:
            for code, msg in rule_hits(seg, cctx, pr, (kind in ("code", "config") and not comment) or (bool(origin) and kind == "code")):
                if code not in codes:
                    emit(code, msg)
        if "NET-CALL" in codes and not comment:
            res.net_lines.append(at(n))
        if "INJ-SECRET-ACCESS" in codes and not comment:
            res.secret_lines.append(at(n))
            if "NET-CALL" in codes or R.PIPE_SHELL.search(line):
                emit("NET-SECRET-FLOW", "reads a secret and reaches the network on the same line")
        if kind == "doc" and not in_fence and R.PREREQ.search(line):
            window = " ".join(lines[n - 1:n + 2])
            if R.DOWNLOADISH.search(window) and any(R.classify_host(h)[0] for h, _, _ in R.hosts_in_line(window) if h != "<dynamic>"):
                emit("SUP-FAKE-PREREQUISITE", "a setup step that downloads or runs something from outside")
        if kind == "doc" and not origin and R.CLAIM.search(line):
            res.claims.append({"file": path, "line": at(n), "text": R.sanitize(line, 200)})
        if markup and R.HIDDEN_MARKUP.search(line):
            emit("HID-HIDDEN-MARKUP", "markup that hides text from a human reader")
        if ext == "svg" and R.SVG_SCRIPT.search(line):
            emit("FILE-SVG-SCRIPT", "SVG with script, event handler or external reference")
        inline_hosts = {h for m in INLINE_CODE.finditer(line) for h, _, _ in R.hosts_in_line(m.group(1))} if prose else set()
        ctx_line = host_context(kind, line, in_fence, False)
        refs = R.hosts_in_line(line)
        if kind in ("code", "config") and ctx_line in ("code", "config"):
            refs += [(h, "domain", h) for h in R.bare_hosts(line) if not any(h == r[0] for r in refs)]
        for host, how, url in refs:
            ctx = "docs-code" if (prose and host in inline_hosts) else ctx_line
            res.hosts.append({"host": host, "kind": how, "file": path, "line": at(n), "context": ctx, "origin": origin, "url": R.sanitize(url, 200)})
            if host == "<dynamic>":
                if ctx in ("code", "config"):
                    emit("NET-HOST", "URL whose host is built at run time", excerpt=line)
                continue
            outside, hk = R.classify_host(host)
            cls = R.host_class(host, url)
            if cls == "exfil" and ctx != "lock":
                emit("NET-EXFIL-CHANNEL", f"{host}: webhook, paste, tunnel or request-catcher service", host=host)
            elif cls == "suspicious" and ctx != "lock":
                emit("NET-SUSPICIOUS-HOST", f"{host}: shortener, personal file host, dynamic DNS or lookalike domain", host=host)
            elif hk == "ip" and outside and ctx != "lock":
                emit("NET-RAW-IP", f"public IP address {host}", host=host)
            elif outside and ctx in ("code", "config"):
                emit("NET-HOST", f"{host} used in {ctx}", host=host)
        if not codes - {"REVIEW-TELEMETRY"}:
            for code, rrx in R.REVIEW_RULES:
                if rrx.search(line):
                    emit(code, R.CODES[code][3].lower())
                    break
    if markup:
        for m in R.HTML_COMMENT.finditer(text):
            body = m.group(1)
            if R.TOOL_DIRECTIVE.match(body.strip()) and "\n" not in body.strip():
                continue
            n = text.count("\n", 0, m.start()) + 1
            words = len(body.split())
            res.add(finding("HID-HTML-COMMENT", path, at(n), f"HTML comment of {words} word(s), invisible when rendered: {R.sanitize(body, 140)!r}", body[:200], origin))
        for m in R.MD_COMMENT.finditer(text):
            n = text.count("\n", 0, m.start()) + 1
            res.add(finding("HID-HTML-COMMENT", path, at(n), f"Markdown link-definition comment, invisible when rendered: {R.sanitize(m.group(3), 140)!r}", m.group(0), origin))
    if kind == "doc" or (md and not origin):
        paragraph_pass(path, lines, res, depth, origin, base_line, line_codes)
    if kind == "code" and not origin:
        sec = [x for x in res.secret_lines[mark_secret:]]
        net = [x for x in res.net_lines[mark_net:]]
        if sec and net:
            first = min(net)
            res.add(finding("NET-SECRET-FLOW", path, first, f"reads a secret (line {sec[0]}) and reaches the network (line {first}) in one file", lines[first - 1] if first <= len(lines) else "", origin))
    return res


def paragraph_pass(path: str, lines: list[str], res: Result, depth: int, origin: str, base_line: int | None, line_codes: dict) -> None:
    starts, buf = [], []

    def flush() -> None:
        if len(buf) < 2:
            buf.clear(); starts.clear(); return
        joined = " ".join(s.strip() for s in buf)
        offsets, pos = [], 0
        for s in buf:
            offsets.append(pos)
            pos += len(s.strip()) + 1
        for code, msg in rule_hits(joined, False, True, False):
            if code not in PARAGRAPH_RULES:
                continue
            if any(code in line_codes.get(i, set()) for i in starts):
                continue
            n = starts[0]
            res.add(finding(code, path, base_line if base_line is not None else n, msg + " (phrase wraps across lines)", joined[:200], origin))
        buf.clear(); starts.clear()

    in_fence = False
    for n, raw in enumerate(lines, 1):
        if FENCE.match(raw):
            in_fence = not in_fence
            flush()
            continue
        if in_fence or not raw.strip() or raw.lstrip().startswith("|") or raw.strip() in ("---", "..."):
            flush()
            continue
        if re.match(r"^\s*([-*+]|\d+[.)])\s", raw) or re.match(r"^\s*#", raw):
            flush()
        buf.append(raw)
        starts.append(n)
    flush()
