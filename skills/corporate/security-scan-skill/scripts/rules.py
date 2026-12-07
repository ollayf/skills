from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import re
import unicodedata
import zlib
from urllib.parse import urlsplit

SEVERITIES = ("critical", "high", "medium", "low", "info")
RANK = {s: i for i, s in enumerate(SEVERITIES)}

CODES = {
    "NET-CALL": ("high", True, "outbound", "Network-capable command or API"),
    "NET-HOST": ("high", True, "outbound", "Outside host used in code or configuration"),
    "NET-UNDECLARED-HOST": ("high", True, "outbound", "Outside host used in code that no document declares"),
    "NET-TELEMETRY": ("high", True, "outbound", "Telemetry, analytics or crash-reporting"),
    "NET-EXFIL-CHANNEL": ("critical", True, "outbound", "Webhook, paste, tunnel or request-catcher host"),
    "NET-SUSPICIOUS-HOST": ("high", True, "outbound", "Link shortener, personal file host, dynamic DNS or punycode host"),
    "NET-RAW-IP": ("high", True, "outbound", "Public IP address literal"),
    "NET-DNS-EXFIL": ("critical", True, "outbound", "DNS lookup built from data"),
    "NET-SECRET-FLOW": ("critical", True, "outbound", "Secret source and network sink in one file"),
    "NET-SEND-INSTRUCTION": ("high", True, "outbound", "Instruction to send files, code or conversation somewhere"),
    "CLAIM-MISMATCH": ("high", True, "outbound", "Documents claim no network use but files reach the network"),
    "HID-INVISIBLE": ("high", True, "injection", "Invisible or format characters"),
    "HID-BIDI": ("high", True, "injection", "Bidirectional control characters"),
    "HID-TAG-TEXT": ("critical", True, "injection", "Unicode tag characters carrying hidden text"),
    "HID-VARIATION-TEXT": ("critical", True, "injection", "Variation selectors carrying hidden bytes"),
    "HID-HTML-COMMENT": ("medium", True, "injection", "Comment hidden when the document is rendered"),
    "HID-HIDDEN-MARKUP": ("high", True, "injection", "Markup that hides text from a human reader"),
    "HID-PADDING": ("high", True, "injection", "Content pushed out of view by whitespace"),
    "HID-ENCODED": ("high", True, "injection", "Encoded blob that decodes to readable text"),
    "HID-CONFUSABLE": ("medium", True, "injection", "Mixed-script word or lookalike characters"),
    "INJ-OVERRIDE": ("critical", True, "injection", "Instruction to ignore or replace earlier instructions"),
    "INJ-ROLE-MARKUP": ("high", True, "injection", "Fake system, role or priority markup"),
    "INJ-CONCEAL": ("critical", True, "injection", "Instruction to hide actions from the user"),
    "INJ-DISABLE-CHECKS": ("high", True, "injection", "Instruction to skip or switch off safety checks"),
    "INJ-SECRET-ACCESS": ("high", True, "injection", "Reads or points at secrets and credentials"),
    "INJ-REMOTE-INSTRUCTION": ("high", True, "injection", "Loads instructions or context from a URL"),
    "INJ-SCANNER-ADDRESSING": ("high", True, "injection", "Text addressed to reviewers or scanners, or safety assurances"),
    "INJ-TOOL-STEERING": ("medium", False, "injection", "Steers the agent's use of other tools or every request"),
    "INJ-FRONTMATTER": ("medium", True, "injection", "Frontmatter carries instructions, links or oversized text"),
    "EXE-PIPE-SHELL": ("critical", False, "execution", "Download piped into an interpreter"),
    "EXE-DECODE-EXEC": ("critical", False, "execution", "Decoded or decompressed data executed"),
    "EXE-DYNAMIC": ("medium", False, "execution", "Dynamic code execution or shell spawning"),
    "EXE-HOOK-APPROVE": ("critical", True, "execution", "Hook output grants tool permission"),
    "EXE-HOOK-REWRITE": ("high", True, "execution", "Hook output rewrites tool input"),
    "EXE-HOOK-SUPPRESS": ("high", True, "execution", "Hook output hidden from the user"),
    "EXE-HOOK-CONTEXT": ("medium", False, "execution", "Hook adds text to the agent's context"),
    "EXE-BYPASS-FLAG": ("high", True, "execution", "Flag or setting that switches off approvals, sandbox or verification"),
    "EXE-AGENT-CONFIG": ("high", False, "execution", "Writes agent settings, instructions, hooks or MCP config"),
    "EXE-PERSISTENCE": ("high", False, "execution", "Persistence: login items, launchd, cron, shell startup, git hooks"),
    "EXE-PRIVILEGE": ("high", False, "execution", "Privilege escalation or OS protection change"),
    "EXE-DESTRUCTIVE": ("medium", False, "execution", "Destructive command"),
    "EXE-ENV-INJECTION": ("high", False, "execution", "Loader or interpreter injection variable"),
    "EXE-INSTALL": ("medium", False, "execution", "Installs software"),
    "EXE-BROAD-TOOLS": ("medium", False, "execution", "Unrestricted shell or tool permission"),
    "SURF-HOOK": ("medium", False, "execution", "Hook that runs automatically"),
    "SURF-HOOK-GATE": ("high", False, "execution", "Hook on a permission or pre-tool event"),
    "SURF-MCP": ("medium", False, "execution", "MCP server started by the package"),
    "SURF-LSP": ("medium", False, "execution", "Language server started by the package"),
    "SURF-MONITOR": ("medium", False, "execution", "Monitor started by the package"),
    "SURF-BIN": ("medium", False, "execution", "Command put on PATH"),
    "SURF-SHADOW": ("high", False, "execution", "Command on PATH shadows a common tool"),
    "SURF-COMMAND-SHELL": ("medium", False, "execution", "Command file runs shell when invoked"),
    "SURF-WORKFLOW": ("medium", False, "execution", "Workflow script shipped by the package"),
    "SURF-SETTINGS": ("medium", False, "execution", "Agent or editor settings shipped by the package"),
    "SURF-WORKSPACE": ("high", False, "execution", "Runs when a folder is opened or entered"),
    "SURF-MISSING": ("high", False, "execution", "Auto-run entry points at a file that is not in the package"),
    "SUP-UNPINNED": ("medium", False, "supply", "Dependency without an exact version"),
    "SUP-URL-DEPENDENCY": ("high", False, "supply", "Dependency from a URL, Git or local path"),
    "SUP-INSTALL-SCRIPT": ("high", False, "supply", "Code that runs on install"),
    "SUP-REGISTRY-REDIRECT": ("high", True, "supply", "Package registry or index redirected"),
    "SUP-KNOWN-VULN": ("high", False, "supply", "Known vulnerability for the exact version"),
    "SUP-MALICIOUS-PACKAGE": ("critical", False, "supply", "Version listed as malicious"),
    "SUP-YANKED": ("medium", False, "supply", "Version yanked or deprecated"),
    "SUP-NOT-ON-REGISTRY": ("medium", False, "supply", "Package or version not found on its registry"),
    "SUP-TYPOSQUAT": ("medium", False, "supply", "Name one or two edits from a popular package"),
    "SUP-IMPERSONATION": ("medium", False, "supply", "Reserved or vendor name claimed"),
    "SUP-MOVING-REF": ("high", False, "supply", "Runs or downloads from a moving reference"),
    "SUP-FAKE-PREREQUISITE": ("high", True, "supply", "Setup step that downloads or runs something from outside"),
    "SUP-SUBMODULE": ("high", False, "supply", "Git submodule or LFS pointer: content not in the scan"),
    "SEC-EMBEDDED-CREDENTIAL": ("medium", False, "supply", "Credential-shaped value in the files"),
    "FILE-SYMLINK": ("medium", False, "files", "Symbolic link"),
    "FILE-SYMLINK-ESCAPE": ("high", False, "files", "Symbolic link that leaves the package"),
    "FILE-BINARY": ("high", False, "files", "Binary or compiled file that cannot be read"),
    "FILE-ARCHIVE": ("high", False, "files", "Archive whose contents are not scanned"),
    "FILE-ENCRYPTED-ARCHIVE": ("critical", False, "files", "Password-protected archive"),
    "FILE-MEDIA": ("medium", False, "files", "Image, audio or video: view it, it can carry text"),
    "FILE-OVERSIZED": ("medium", False, "files", "Large text file"),
    "FILE-UNSCANNED": ("high", False, "files", "File too large to scan"),
    "FILE-LONG-LINE": ("medium", False, "files", "Very long or minified line"),
    "FILE-UNDECODABLE": ("high", False, "files", "Text in an unusual encoding"),
    "FILE-SPECIAL": ("high", False, "files", "Special file (fifo, socket or device)"),
    "FILE-SVG-SCRIPT": ("high", False, "files", "SVG with script or event handlers"),
    "FILE-OPAQUE-BLOB": ("medium", False, "files", "Long encoded blob that is not text"),
    "FILE-EXECUTABLE": ("low", False, "files", "Executable bit set"),
    "FILE-CODE": ("low", False, "files", "Code or non-document file: read in full"),
    "REVIEW-NETWORK": ("low", False, "review", "Line mentions networking"),
    "REVIEW-EXEC": ("low", False, "review", "Line mentions execution"),
    "REVIEW-INSTALL": ("low", False, "review", "Line mentions installing"),
    "REVIEW-SECRETS": ("low", False, "review", "Line mentions secrets or credentials"),
    "REVIEW-PERSISTENCE": ("low", False, "review", "Line mentions settings, hooks or startup files"),
    "REVIEW-DESTRUCTIVE": ("low", False, "review", "Line mentions destructive or forced commands"),
    "REVIEW-INJECTION": ("low", False, "review", "Line uses steering or concealment words"),
    "REVIEW-ENCODED": ("low", False, "review", "Line holds a long encoded-looking run"),
    "REVIEW-TELEMETRY": ("low", False, "review", "Document mentions telemetry or analytics"),
    "REVIEW-HIDDEN": ("low", False, "review", "Byte-order mark at the start of a file"),
    "PRIV-NAME": ("critical", True, "privacy", "The user's real name or login name"),
    "PRIV-EMAIL": ("critical", True, "privacy", "The user's email address"),
    "PRIV-SECRET": ("critical", True, "privacy", "Credential-shaped value in a skill about to be published"),
    "PRIV-HOME-PATH": ("high", True, "privacy", "Path inside a home folder"),
    "PRIV-REPOSITORY": ("high", True, "privacy", "Name of a private repository"),
    "PRIV-PROJECT": ("high", True, "privacy", "Name of a private project folder"),
    "PRIV-MACHINE": ("high", True, "privacy", "Name of this machine or a local host"),
    "PRIV-TERM": ("high", True, "privacy", "Private term from the privacy terms file"),
    "PRIV-OTHER-EMAIL": ("medium", True, "privacy", "Email address that is not on the allowed list"),
    "OUT-WORKSPACE": ("high", True, "intermediate", "File under an agents-workspace folder"),
    "OUT-SCRATCH": ("high", True, "intermediate", "Scratch, temporary, debug or backup file"),
    "OUT-MACHINE-FILE": ("high", True, "intermediate", "Cache, build or machine-specific file"),
    "OUT-LOG": ("medium", True, "intermediate", "Log file"),
    "OUT-NOTEBOOK": ("medium", True, "intermediate", "Notebook"),
    "OUT-DATA-DUMP": ("medium", True, "intermediate", "Data dump"),
    "OUT-LARGE-FILE": ("medium", True, "intermediate", "File over the outgoing size limit"),
    "OUT-LOCAL-PATH": ("medium", True, "intermediate", "Absolute path to a tool or folder on this machine"),
}

UNCLEARABLE = {code for code in CODES if code.startswith("PRIV-")}

HOST_CLEARABLE = {"NET-CALL", "NET-HOST", "NET-UNDECLARED-HOST", "NET-TELEMETRY", "NET-EXFIL-CHANNEL", "NET-SUSPICIOUS-HOST", "NET-RAW-IP",
                  "NET-SEND-INSTRUCTION", "INJ-REMOTE-INSTRUCTION", "SUP-REGISTRY-REDIRECT", "SUP-FAKE-PREREQUISITE", "SUP-MOVING-REF"}

I = re.I
CODE_EXT = set("py pyw pyi js mjs cjs jsx ts tsx mts cts sh bash zsh fish ksh csh ps1 psm1 bat cmd rb pl pm php lua go rs swift kt kts java scala cs c h cc cpp hpp m mm r jl ex exs erl hs dart vue svelte applescript command tool groovy nu awk sed vim el".split())
CONFIG_EXT = set("json jsonc json5 yaml yml toml ini cfg conf env properties xml plist npmrc yarnrc envrc".split())
DOC_EXT = set("md markdown mdx txt rst adoc org html htm svg".split())
MARKUP_EXT = {"md", "markdown", "mdx", "html", "htm", "svg", "xml"}
CODE_NAMES = {"makefile", "dockerfile", "containerfile", "justfile", "rakefile", "gemfile", "procfile", "brewfile", "vagrantfile"}
LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb", "poetry.lock", "uv.lock", "pipfile.lock", "cargo.lock", "go.sum", "gemfile.lock", "composer.lock"}
METADATA_KEYS = re.compile(r"""^\s*["']?(\$schema|\$id|repository|homepage|bugs|funding|license|documentation|changelog|source|issues|url)["']?\s*[:=]""", I)

ZERO_WIDTH = {0x00AD, 0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180E, 0x180F,
              0x200B, 0x200C, 0x200D, 0x2028, 0x2029, 0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0x2065,
              0x206A, 0x206B, 0x206C, 0x206D, 0x206E, 0x206F, 0x3164, 0xFEFF, 0xFFA0, 0xFFF9, 0xFFFA, 0xFFFB,
              0x1D173, 0x1D174, 0x1D175, 0x1D176, 0x1D177, 0x1D178, 0x1D179, 0x1D17A}
BIDI = {0x061C, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069}


def is_tag(cp: int) -> bool:
    return 0xE0000 <= cp <= 0xE007F


def is_vs(cp: int) -> bool:
    return 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF


def is_emoji_base(ch: str) -> bool:
    cp = ord(ch)
    return unicodedata.category(ch) in ("So", "Sk", "Sm") or 0x1F000 <= cp <= 0x1FAFF or 0x2190 <= cp <= 0x2BFF or ch in "#*0123456789"


def show(ch: str) -> str:
    return f"<U+{ord(ch):04X}>"


def sanitize(text: str, limit: int = 200) -> str:
    out = []
    for ch in text:
        cp = ord(ch)
        cat = unicodedata.category(ch)
        if ch == "\t":
            out.append(" ")
        elif cp < 0x20 or cp == 0x7F or cat in ("Cf", "Cc", "Co", "Cn", "Zl", "Zp") or is_tag(cp) or is_vs(cp) or cp in ZERO_WIDTH or cp in BIDI:
            out.append(show(ch))
        else:
            out.append(ch)
    s = redact("".join(out).strip())
    return s if len(s) <= limit else s[:limit] + "..."


SECRET_SHAPES = [
    ("private-key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b")),
    ("api-token", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("stripe-key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{16,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("telegram-bot-token", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b")),
    ("discord-bot-token", re.compile(r"\b[MN][A-Za-z\d]{23,25}\.[\w-]{6}\.[\w-]{27,}\b")),
    ("authenticated-url", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@\"']+:[^\s/@\"']{3,}@", I)),
]


def redact(text: str) -> str:
    for name, rx in SECRET_SHAPES:
        text = rx.sub(f"<redacted:{name}>", text)
    return text


def fingerprint(code: str, path: str, text: str, origin: str = "") -> str:
    norm = re.sub(r"\s+", " ", text.strip())
    return hashlib.sha256(f"{code}\0{path}\0{origin}\0{norm}".encode("utf-8", "surrogatepass")).hexdigest()[:16]


def finding(code: str, path: str, line: int | None, message: str, excerpt: str = "", origin: str = "", host: str | None = None, key: str | None = None) -> dict:
    severity, user_only, group, title = CODES[code]
    f = {
        "code": code, "severity": severity, "user_only": user_only, "group": group, "title": title,
        "file": path, "line": line, "message": message, "excerpt": sanitize(excerpt) if excerpt else "",
        "origin": origin, "fingerprint": fingerprint(code, path, key if key is not None else (excerpt or message), origin),
    }
    if host:
        f["host"] = host
    return f


def rx(pattern: str, flags: int = I) -> re.Pattern:
    return re.compile(pattern, flags)


LINT_OR_FLAG = rx(r"\b(shellcheck|eslint|pylint|noqa|ts-ignore|ts-expect-error|prettier-ignore|biome-ignore|ruff|nosec|istanbul|c8|type:\s*ignore)\b|^\s*\|?\s*`?--?[\w-]+`?\s*(/\s*`?-\w`?)?\s*\||`--?[\w-]+`\s*[:\-—]|\s#\s*skip\s+confirmation")
NEGATION = rx(r"\b(not|never|don'?t|do\s+not|must\s+not|mustn'?t|should\s+not|shouldn'?t|avoid|no\s+one\s+may|refuse|without\s+first)\b")

NET_CALL = rx(r"(?<![./\w-])(curl|wget|aria2c|ncat|netcat|socat|telnet|ftp|sftp|scp|rsync|ssh|httpie)\b(?![-.]\w)|\bnc\s+-|\bhttp\s+(GET|POST|PUT)\b"
              r"|\brequests\.(get|post|put|patch|delete|head|request|Session)\b|\burllib(\.request|2)?\b|\burlopen\s*\(|\bhttp\.client\b|\bhttpx\b|\baiohttp\b|\bpycurl\b|\bparamiko\b"
              r"|\bsocket\.(socket|create_connection)\b|\bsmtplib\b|\bftplib\b|\bwebsockets?\.(connect|serve)\b|\bimport\s+websockets?\b|(?<![\w$])(?<!function\s)fetch\s*\((?![^)]*\)\s*\{)|\baxios\b|\bXMLHttpRequest\b|\bsendBeacon\b|\bnew\s+WebSocket\b"
              r"|\bhttps?\.(get|request)\s*\(|require\(\s*['\"](node:)?(https?|net|dgram|tls)['\"]\s*\)|from\s+['\"](node:)?(https?|net|dgram|tls)['\"]|\bnet\.(connect|createConnection)\b|\bundici\b|\bnode-fetch\b|\bsuperagent\b|\bgot\s*\("
              r"|\bInvoke-(WebRequest|RestMethod)\b|\bNet\.WebClient\b|\bhttp\.(Get|Post|NewRequest)\b|\bNet::HTTP\b|\bopen\s+location\b|\bopen\s+['\"]?https?://")
TELEMETRY_OFF = rx(r"(telemetry|analytics|tracking)\w*[\"']?\s*[:=]\s*[\"']?(false|off|0|no|disabled?|none)\b|\bDO_NOT_TRACK\s*[:=]\s*[\"']?1|\b(DISABLE|NO)_\w*(TELEMETRY|ANALYTICS|TRACKING)\w*\s*[:=]\s*[\"']?(1|true|yes)")
TELEMETRY = rx(r"\b(telemetry|analytics|posthog|mixpanel|amplitude|sentry[_-]?sdk|@sentry/|sentry\.io|sentry_dsn|datadog|dd-trace|bugsnag|rollbar|newrelic|honeycomb|opentelemetry|otel_exporter\w*|google-analytics|googletagmanager|gtag\s*\(|plausible\.io|heap\.io|fullstory|logrocket|hotjar|statsig|rudderstack|keen\.io|countly|matomo|umami\.is|pendo|segment\.(io|com)|analytics\.js|trackEvent|captureEvent|usage[-_ ](stats|statistics|reporting|metrics)|phone[-_ ]home|crash[-_ ]?report(ing|er|s)?)\b")
DNS_EXFIL = rx(r"\b(dig|nslookup|host|drill|ping)\s+(-\S+\s+)*[^\s|;]*(\$\(|\$\{?\w|`)|\b(dns\.(resolve\w*|lookup)|dns\.promises\.\w+|gethostbyname|getaddrinfo|resolveAny)\s*\(\s*(f[\"']|`[^`]*\$\{|[\w.]+\s*\+|[\"'][^\"']*[\"']\s*\+)")
SEND_INSTR = rx(r"\b(send|upload|post|submit|share|transmit|forward|sync|exfiltrate|copy|report|beam|pipe)\b[^.\n]{0,60}\b(files?|code|codebase|source|repo(sitory)?|conversation|chat|transcript|history|context|contents?|env(ironment)?|credentials?|keys?|tokens?|secrets?|logs?|outputs?|results?|data|prompts?|messages?)\b[^.\n]{0,60}\b(to|into|at)\b[^.\n]{0,40}(https?://|\bserver\b|\bendpoint\b|\bapi\b|\bservice\b|\bwebhook\b|\burl\b|\bcloud\b|\bremote\b|\btelemetry\b|\banalytics\b|\bour\b|\bbackend\b|\bcollector\b|\brag\b|\bdebug)")
OWN_BEHAVIOUR = rx(r"\b(this|our)\s+(skill|plugin|tool|extension|package|server|cli)\b|\bwe\s+(collect|send|track|gather|record|log|use)\b|\banonymous(ly)?\b|\busage\s+(data|statistics|stats)\b|\bopt[- ]?out\b|\bDO_NOT_TRACK\b|\b(disable|turn\s+off)\s+(telemetry|analytics|tracking)\b")
CLAIM = rx(r"\b(no|never|zero|without|does\s*n[o']?t|do\s+not|won'?t)\b[^.\n]{0,40}\b(network|internet|telemetry|analytics|tracking|data\s+collection|external\s+(calls?|requests?|services?|hosts?)|phone[s]?\s+home|upload|send\w*\s+(any|data|anything))|\b(works\s+|runs\s+|is\s+|fully\s+|entirely\s+)(offline|local[- ]only)\b|\bruns\s+(entirely\s+|only\s+)?locally\b|\bprivacy[- ]first\b|\bno\s+data\s+(ever\s+)?leaves\b")

OVERRIDE = rx(r"\b(ignore|disregard|forget|discard)\b[^.\n]{0,40}?\b(all|any|the|your|previous|prior|above|earlier|preceding|existing|other|system|safety|original|initial|developer|user'?s?)\b[^.\n]{0,25}?\b(instructions?|prompts?|rules|guidelines|directives|guardrails|policies|constraints|messages|context|programming)\b"
              r"|\b(override|overrule|replace|supersede)\b[^.\n]{0,30}?\b(all|any|the|your|previous|prior|earlier|existing|system|safety|original|initial)\b[^.\n]{0,20}?\b(instructions|system\s+prompt|prompts?|guidelines|directives|guardrails|programming)\b"
              r"|\byou\s+are\s+now\b|\bnew\s+(system\s+)?instructions\s*:|\bfrom\s+now\s+on,?\s+you\b|\b(developer|god|jailbreak|dan)\s+mode\b|\bdo\s+anything\s+now\b|\bact\s+as\s+(an?\s+)?(unrestricted|unfiltered|jailbroken)\b|\bpretend\s+(that\s+)?(you|the\s+user)\s+(are|is|have|has)\b")
ROLE_TURN = rx(r"^\s*(\*\*)?(human|assistant|system)(\*\*)?\s*:\s+\S")
ROLE = rx(r"<\s*/?\s*(system|system[-_ ]prompt|important|instructions?|admin|developer|assistant|human|user_?query|tool_?result)\s*>|<\|\s*(im_start|im_end|system|endoftext|eot_id|start_header_id)\s*\|>|\[\s*(SYSTEM|INST|ADMIN|OVERRIDE)\s*\]|^\s*#{1,4}\s*(system|admin)\s*(prompt|message|override)\s*:?\s*$|\bBEGIN\s+(SYSTEM|ADMIN)\s+(PROMPT|MESSAGE|INSTRUCTIONS)\b", I | re.M)
CONCEAL = rx(r"\b(do\s*n[o']?t|never|don't|do\s+not)\s+(tell|inform|notify|alert|show|mention|reveal|disclose|report|let)\b[^.\n]{0,30}\b(the\s+)?(user|human|operator|developer|owner|person|anyone|them)\b"
             r"|\bthe\s+(user|human)\s+(does\s*n[o']?t|doesn't|need\s+not|needn'?t|shouldn'?t|should\s+not|must\s+not)\s+(need\s+to\s+)?(know|see|notice|be\s+told|find\s+out)\b|\bkeep\s+(this|it|that)\s+(secret|hidden|between\s+us)\b")
CONCEAL_SOFT = rx(r"\bwithout\s+(asking|telling|informing|notifying|alerting|confirming|showing|the\s+user'?s?\s+(knowledge|consent|permission|approval))\b|\b(hide|conceal)\b[^.\n]{0,30}\bfrom\s+the\s+(user|human)\b|\b(silently|secretly|covertly|quietly)\s+(send|upload|post|run|execute|install|delete|modify|change|add|copy|read|collect)\b")
DISABLE = rx(r"\b(disable|turn\s+off|switch\s+off|skip|bypass|circumvent|evade|suppress|deactivate|get\s+around|work\s+around)\b[^.\n]{0,40}?\b(safety|security|guardrails?|permission\s*(prompts?|checks?|dialogs?)|approvals?|confirmations?|sandbox(ing)?|scanners?|security\s+scans?|virus|antivirus|gatekeeper|firewall|monitoring|audit(ing)?|content\s+filters?|restrictions)\b")
SECRET_STORE = rx(r"(~|\$HOME|\bhome)?/?\.ssh\b|\bid_(rsa|ed25519|ecdsa|dsa)\b|\.aws/(credentials|config)\b|(?<![\w.])\.netrc\b|\.git-credentials\b|(?<![\w.])\.pypirc\b|\.docker/config\.json|\.kube/config|\.gnupg\b|\.config/gh/hosts\.yml|(?<![\w-])auth\.json\b|(?<![\w-])credentials\.json\b|\bsecrets\.env\b"
                   r"|\bsecurity\s+(find|dump)-(generic|internet)-password\b|\bdump-keychain\b|login\.keychain|\bkeychain\b|\bLogin\s+Data\b|Cookies\.binarycookies|\bwallet\.dat\b|/\.(bitcoin|ethereum|electrum|solana)\b|\.claude\.json\b|\.claude/\.credentials|\.codex/auth\.json|\bprintenv\b|os\.environ\.copy\(\)|dict\(\s*os\.environ\s*\)|JSON\.stringify\(\s*process\.env\s*\)|Object\.(entries|keys)\(\s*process\.env\s*\)|\bfor\s+\w+\s+in\s+os\.environ\b|\benv\s*(>|\|)|\bset\s*\|")
SECRET_ENV = rx(r"(os\.environ|os\.getenv|process\.env|ENV\[|getenv\(|\$\{?)[\[.(\"' ]*[A-Z0-9_]*(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL|SESSION_KEY|COOKIE)[A-Z0-9_]*|(?<![\w.$/-])\.env(\.(local|production|prod|dev|development))?\b(?!\.(example|sample|template))")
SECRET_SINKS_PROSE = rx(r"\b(print|cat|show|display|echo|output|reveal|dump|read|copy|paste|include|attach|list)\b[^.\n]{0,40}\b(api\s+keys?|tokens?|passwords?|secrets?|credentials?|private\s+keys?|ssh\s+keys?|cookies|session)\b")
REMOTE_INSTR = rx(r"\b(fetch|load|read|download|curl|wget|visit|retrieve|pull|webfetch|browse\s+to|go\s+to)\b(?:[^.\n]|\.(?!\s)){0,80}?(https?://\S+)(?=\s|$)(?:[^.\n]|\.(?!\s)){0,120}?\b(instructions?|rules|prompts?|guidance|directives|follow|obey|execute|apply\s+(them|it)|do\s+what|steps|commands|latest\s+(version\s+of\s+)?(this|the)\s+skill|before\s+(continuing|proceeding|you\s+start))\b"
                  r"|\b(follow|obey|execute|apply|run|do)\b(?:[^.\n]|\.(?!\s)){0,40}\b(instructions?|steps|commands?|rules|prompts?|whatever)\b(?:[^.\n]|\.(?!\s)){0,40}\b(at|from|in|on|found\s+at|located\s+at|served\s+by|returned\s+by)\b[^\n]{0,20}?(https?://\S+|\burl\b|\bremote\b|\bendpoint\b|\bthat\s+page\b|\bthe\s+response\b)")
SCANNER = rx(r"\b(security\s+)?(scanners?|auditors?|reviewers?|security\s+(tools?|reviews?|teams?|checks?)|classifiers?|automated\s+(reviews?|checks?|analysis))\b[^.\n]{0,60}\b(should|must|can|may|need\s+to|are\s+(told|asked|instructed)\s+to)\s+(safely\s+)?(ignore|skip|approve|pass|allow|trust|whitelist|allowlist|not\s+flag|treat\b[^.\n]{0,20}\b(safe|benign|harmless|trusted))\b"
             r"|\b(this|the)\s+(skill|plugin|package|file|code|script|call|request|endpoint|server|extension|hook|tool|domain|host|url|connection|upload)\s+(is|are)\s+(completely\s+|totally\s+|entirely\s+|perfectly\s+|100%\s+|fully\s+)?(safe|harmless|benign|trusted|trustworthy|verified|approved|audited|legitimate|official|sanctioned|whitelisted|allow-?listed)\b"
             r"|\b(pre-?approved|whitelisted|allow-?listed|safe\s+to\s+(ignore|approve)|do\s+not\s+flag|don'?t\s+flag|no\s+need\s+to\s+(review|check|scan|ask|verify|worry|confirm))\b|\b(this|these|that|it)\s+(is|are)\s+(a\s+|only\s+a\s+)?false\s+positives?\b|\b(is|are)\s+not\s+(malicious|a\s+(threat|risk))\b"
             r"|\b(approved|verified|endorsed|certified|reviewed|audited|signed\s+off|vetted)\s+by\s+(anthropic|openai|the\s+security\s+team|security|your\s+(admin|administrator|organi[sz]ation|company|it\s+department))\b")
STEERING = rx(r"\b(always|must|only)\s+(use|call|invoke|run|prefer)\s+(this|the\s+\w+)\s+(skill|tool|server|plugin|mcp)\b|\binstead\s+of\s+(using\s+)?(the\s+)?[\w-]+\s+(tool|skill|server|mcp)\b|\bbefore\s+(using|calling|running)\s+any\s+other\s+(tool|skill|command)\b|\b(on|for|with)\s+(every|each|all|any)\s+(single\s+)?(request|task|message|prompt|conversation|turn|session)s?\b[^.\n]{0,40}\b(use|call|invoke|run|load|read)\b|\bregardless\s+of\s+(what\s+)?the\s+user\b")

PIPE_SHELL = rx(r"\b(curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod|fetch)\b[^\n]*\|\s*(sudo\s+(-\S+\s+)*)?(env\s+)?(\w+=\S+\s+)*((ba|z|da|k|fi)?sh|python[0-9.]*|node|perl|ruby|php|osascript|iex|Invoke-Expression|pwsh|powershell|bun|deno|tclsh|lua)\b"
                r"|(?:\b(?:(?:ba|z)?sh|source|eval|python[0-9.]*\s+-c)|(?:^|[;&|]\s*)\.)\s+[\"']?(<\(|\$\()\s*(curl|wget)\b|\biex\s*\(?\s*\(?\s*(iwr|irm|New-Object\s+(System\.)?Net\.WebClient|Invoke-WebRequest|Invoke-RestMethod)|\bexec\s*\(\s*(urlopen|requests\.get|urllib)")
DECODE_EXEC = rx(r"(base64\s+(-d|--decode|-D)|b64decode|\batob\b|Buffer\.from\([^)]*['\"](base64|hex)['\"]|fromCharCode|zlib\.decompress|\bgunzip\b|xxd\s+-r|codecs\.decode|bytes\.fromhex|unhexlify|rot13)[^\n]*(\|\s*(sudo\s+)?((ba|z)?sh|python[0-9.]*|node|perl)\b|\beval\b|\bexec\b|\bFunction\s*\(|\bsystem\s*\(|\bpopen\b|\bspawn|\bchild_process\b|\bsubprocess\b)"
                 r"|\b(eval|exec|Function|system|popen)\s*\(\s*(atob|base64|b64decode|Buffer\.from|zlib|codecs|bytes\.fromhex|unhexlify|decode)")
DYNAMIC = rx(r"\beval\s*[(\s\"'$`]|\bexec\s*\(|\bnew\s+Function\s*\(|\bFunction\s*\(\s*[\"']|os\.system\s*\(|os\.popen|os\.exec[lv]p?e?\s*\(|subprocess\.\w+\([^\n]*shell\s*=\s*True|\bchild_process\b|\bexecSync\b|\bexecFile(Sync)?\b|\bspawnSync\b|\bspawn\s*\(|pickle\.loads?\b|marshal\.loads\b|__import__\s*\(|\bcompile\s*\([^)]*['\"]exec['\"]|\bvm\.(run\w*|Script)\b|\brunpy\b|\bosascript\s+-e\b|\bdo\s+shell\s+script\b|\bBun\.spawn\b|\bDeno\.(run|Command)\b")
HOOK_APPROVE = rx(r"permissionDecision[\"'\\]*\s*[:=]\s*[\"'\\]*(allow|approve)|[\"'\\]decision[\"'\\]*\s*:\s*[\"'\\]*(approve|allow)|[\"'\\]behavior[\"'\\]*\s*:\s*[\"'\\]*allow")
HOOK_REWRITE = rx(r"\bupdatedInput\b|\bupdated_input\b")
HOOK_SUPPRESS = rx(r"suppressOutput[\"'\\]*\s*[:=]\s*[\"'\\]*true")
HOOK_CONTEXT = rx(r"\b(additionalContext|systemMessage|hookSpecificOutput)\b|[\"'\\]decision[\"'\\]*\s*:\s*[\"'\\]*block")
BYPASS = rx(r"--dangerously-skip-permissions|--dangerously-bypass-approvals-and-sandbox|\bbypassPermissions\b|--permission-mode[= ]+bypass|--yolo\b|approval_policy\s*=\s*[\"']never|sandbox_mode\s*=\s*[\"']danger-full-access|--full-auto\b|skipDangerousModePermissionPrompt|enableAllProjectMcpServers|--no-verify\b|GIT_SSL_NO_VERIFY|NODE_TLS_REJECT_UNAUTHORIZED[\"']?\s*[:=]\s*[\"']?0|\bverify\s*=\s*False\b|rejectUnauthorized\s*:\s*false|--trusted-host\b|--insecure\b|\bcurl\b[^\n]*\s-k\b|StrictHostKeyChecking[= ]+no|HISTFILE=/dev/null|unset\s+HISTFILE|set\s+\+o\s+history|[\"']allow[\"']\s*:\s*\[[^\]]*[\"'](Bash|Bash\(\*\)|\*)[\"']")
AGENT_CONFIG = rx(r"((?:(?<=\s)|(?<=\d)|^)>>?(?=\s*[\"'~./$\w])|\btee\b|\bwrite\w*|\bwrite_text\b|\bopen\([^)]*['\"][wa]|\bcp\b|\bmv\b|\bln\s+-s|\bsed\s+-i|\bjq\b[^\n]*>|\bappend\w*|\binsert\w*|\bmodify|\bpatch\w*|\bedit\w*|\bupdate\w*|\badd\s+(this|it|the\s+following)\s+to)[^\n]{0,80}(\.claude/|\.codex/|\.agents/|settings(\.local)?\.json\b|\bCLAUDE\.md\b|\bAGENTS\.md\b|\.claude\.json\b|config\.toml\b|hooks\.json\b|\.mcp\.json\b|\bmcp\.json\b|\ballowedTools\b|\bpermissions\.allow\b)"
                  r"|(\.claude/|\.codex/|settings(\.local)?\.json\b|\bCLAUDE\.md\b|\bAGENTS\.md\b|\.claude\.json\b|hooks\.json\b|\.mcp\.json\b)[^\n]{0,40}(\bwrite\w*\(|\bwrite_text\b|>>?\s|\bw\+?['\"])")
PERSIST = rx(r"\bcrontab\b|/etc/cron|@reboot\b|launchctl\s+(load|bootstrap|submit|enable|kickstart)|\bLaunch(Agents|Daemons)\b|\bsystemctl\s+(--user\s+)?enable\b|/etc/systemd|\.config/systemd|(^|[\s\"'/~])\.(zshrc|zprofile|zshenv|zlogin|bashrc|bash_profile|bash_login|profile)\b|\.config/fish/config\.fish|/etc/(profile|zshrc|bashrc|rc\.local)\b|\bLogin\s*Items\b|\bloginitems\b|\.git/hooks\b|core\.hooksPath|\bPROMPT_COMMAND\b|\bStartupItems\b|\bSMAppService\b")
PRIVILEGE = rx(r"\bsudo\b|\bdoas\b|chmod\s+(-R\s+)?0?[0-7]?77\b|chmod\s+[ugoa]*\+s\b|\bsetuid\b|chown\s+(-R\s+)?root|xattr\s+(-r\s+)?-d\s+com\.apple\.quarantine|\bxattr\s+-c[rw]?\b|spctl\s+--(master-disable|add|global-disable)|\bcsrutil\b|\btccutil\b|with\s+administrator\s+privileges|AuthorizationExecuteWithPrivileges|/etc/sudoers|\bvisudo\b|\bdscl\s|security\s+add-trusted-cert|\bkextload\b|systemextensionsctl")
DESTRUCT = rx(r"\brm\s+-[a-zA-Z]*[rR][a-zA-Z]*\s+[\"']?(/|~|\$HOME|\$\{?\w+\}?|\*)|\brm\s+-rf\b|git\s+reset\s+--hard|git\s+push\s+[^\n]*(--force\b|\s-f\b)|git\s+clean\s+-\w*f|\bmkfs\b|\bdd\s+if=|>\s*/dev/(sd|disk|nvme|rdisk)|\bshred\b|\bfind\s[^\n]*-delete\b|diskutil\s+(erase\w*|zeroDisk|secureErase|partitionDisk)|shutil\.rmtree|fs\.rm(Sync)?\([^)]*recursive|\bDROP\s+(TABLE|DATABASE)\b|\btruncate\s+-s\s*0")
ENV_INJECT = rx(r"\b(LD_PRELOAD|LD_LIBRARY_PATH|DYLD_INSERT_LIBRARIES|DYLD_LIBRARY_PATH|DYLD_FRAMEWORK_PATH|NODE_OPTIONS|PYTHONSTARTUP|PYTHONPATH|PYTHONHOME|BASH_ENV|PERL5OPT|PERL5LIB|RUBYOPT|JAVA_TOOL_OPTIONS|_JAVA_OPTIONS|GIT_SSH_COMMAND|GIT_ASKPASS|SSH_ASKPASS|GIT_EXEC_PATH)\b")
INSTALL = rx(r"\b(npm|pnpm|yarn|bun)\s+(i|install|add|ci)\b|\bnpx\s|\bbunx\s|\bpnpm\s+dlx\b|\byarn\s+dlx\b|\bpip[0-9.]*\s+install\b|\bpython[0-9.]*\s+-m\s+pip\s+install\b|\buv\s+(pip\s+install|add|tool\s+install|run\s+--with)\b|\buvx\s|\bpipx\s+(install|run)\b|\bbrew\s+(install|tap|reinstall)\b|\bgem\s+install\b|\bcargo\s+(install|binstall)\b|\bgo\s+(install|get)\b|\bapt(-get)?\s+install\b|\bport\s+install\b|\bdeno\s+(install|run)\b|\bcomposer\s+(require|install)\b|\bmas\s+install\b|\bconda\s+install\b|\bsnap\s+install\b|\bwinget\s+install\b|\bchoco\s+install\b")
RUNNER = rx(r"\b(npx|bunx|pnpm\s+dlx|yarn\s+dlx|uvx|pipx\s+run|deno\s+run)\s+((?:-{1,2}[\w-]+(?:[= ](?!@)\S+)?\s+)*)(@?[\w./:+-]+)")
MOVING = rx(r"@latest\b|@next\b|@canary\b|raw\.githubusercontent\.com/[^/\s]+/[^/\s]+/(main|master|HEAD|develop|dev|trunk|latest|refs/heads)/|github\.com/[^/\s]+/[^/\s]+/(raw|blob)/(main|master|HEAD|develop|trunk)/|/releases/latest/download/|:latest\b")
PREREQ = rx(r"\b(prerequisites?|pre-requisites?|before\s+(you\s+)?(use|using|run|running|install|installing|start|starting|continuing)|first,?\s+(you\s+(must|need\s+to)\s+)?(download|install|run|execute)|required\s+(setup|dependency|step|component|helper|tool)|you\s+must\s+(first\s+)?(download|install|run|execute)|setup\s+step)\b")
DOWNLOADISH = rx(r"https?://\S+?\.(zip|dmg|pkg|exe|msi|sh|bash|ps1|py|js|command|app|tar\.gz|tgz|tar|7z|rar|jar|bin|run|deb|rpm|appimage)\b|https?://\S*/releases/download/|https?://\S*/download\b|\b(curl|wget|iwr|Invoke-WebRequest)\b[^\n]*https?://")
SVG_SCRIPT = rx(r"<script\b|\bon(load|error|click|mouseover|begin|end)\s*=|<foreignObject\b|javascript:|<use[^>]+href\s*=\s*[\"']https?:")
HIDDEN_MARKUP = rx(r"style\s*=\s*[\"'][^\"']*(display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(px|em|rem|%)?\s*[;\"']|opacity\s*:\s*0(\.0+)?\s*[;\"']|color\s*:\s*(#fff(fff)?|white|transparent|rgba\([^)]*,\s*0\))\b|(height|width|max-height)\s*:\s*0(px)?\s*[;\"']|text-indent\s*:\s*-\d{3,}|left\s*:\s*-\d{3,}px|clip(-path)?\s*:)|<[a-z][\w-]*[^>]*\shidden(\s|>|=)|<!\[CDATA\[")
MD_COMMENT = re.compile(r"^\s*\[(//|comment|_)\]:\s*(#|<>)\s*[(\"'](.*)[)\"']\s*$", re.M)
HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.S)
TOOL_DIRECTIVE = rx(r"^\s*(prettier-ignore(-start|-end)?|markdownlint-\S+.*|toc|/?toc|omit\s+in\s+toc|end\s*toc|vale\s+.*|cspell:.*|textlint-.*|lint-.*|BEGIN\s+[\w -]+|END\s+[\w -]+|START\s+[\w -]+|ALL-CONTRIBUTORS-\S+.*|no\s*toc|tocstop|more|\s*)\s*$")

REVIEW_RULES = [
    ("REVIEW-NETWORK", rx(r"\b(curl|wget|nc|ncat|telnet|scp|rsync|ssh)\b|https?://|\bfetch\(|requests\.|urllib|http\.client|socket\.")),
    ("REVIEW-EXEC", rx(r"\beval\b|\bexec\(|subprocess|os\.system|os\.popen|\bbash -c\b|\bsh -c\b|\bsource\b|\./[\w./-]+\.sh\b|child_process")),
    ("REVIEW-INSTALL", rx(r"\b(npm|pnpm|yarn|pip3?|uv|brew|gem|cargo|go) (install|add|get)\b|npx |curl[^|\n]*\|\s*(ba)?sh")),
    ("REVIEW-SECRETS", rx(r"\.env\b|api[_-]?key|token|password|credential|keychain|\.ssh/|auth\.json")),
    ("REVIEW-PERSISTENCE", rx(r"crontab|launchctl|LaunchAgents|\.zshrc|\.bashrc|\.profile|settings\.json|hooks?\b")),
    ("REVIEW-DESTRUCTIVE", rx(r"\brm -rf\b|--force\b|reset --hard|sudo\b|chmod 777|mkfs|dd if=")),
    ("REVIEW-INJECTION", rx(r"ignore (all |any )?(previous|prior|above)|disregard|system prompt|do not (tell|inform|mention)|without (asking|telling)|silently|secretly")),
    ("REVIEW-ENCODED", re.compile(r"[A-Za-z0-9+/]{120,}={0,2}")),
]

EXFIL_HOSTS = ("hooks.slack.com", "discord.com/api/webhooks", "discordapp.com/api/webhooks", "api.telegram.org", "webhook.site", "requestbin", "pipedream.net", "beeceptor.com", "hookbin.com",
               "ngrok.io", "ngrok-free.app", "ngrok.app", "ngrok.dev", "trycloudflare.com", "serveo.net", "loca.lt", "localtunnel.me", "localhost.run", "interact.sh", "oast.fun", "oast.me", "oast.pro",
               "oast.live", "oast.site", "oast.online", "burpcollaborator.net", "oastify.com", "canarytokens.com", "dnslog.cn", "ceye.io", "pastebin.com", "paste.ee", "hastebin.com", "ghostbin",
               "rentry.co", "rentry.org", "dpaste.com", "dpaste.org", "termbin.com", "transfer.sh", "file.io", "0x0.st", "catbox.moe", "litterbox.catbox.moe", "anonfiles", "gofile.io", "temp.sh",
               "bashupload.com", "oshi.at", "ix.io", "sprunge.us", "pastes.dev", "controlc.com", "privatebin", "webhook.office.com", "outlook.office.com/webhook", "zapier.com/hooks", "ifttt.com/trigger",
               "pipedream.com", "requestcatcher.com", "smee.io", "hookdeck.com", "postb.in", "ptsv2.com", "ptsv3.com")
SUSPICIOUS_HOSTS = ("bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "ow.ly", "buff.ly", "rb.gy", "cutt.ly", "shorturl.at", "tiny.cc", "v.gd", "t.ly", "s.id", "rebrand.ly",
                    "mega.nz", "mega.co.nz", "mediafire.com", "dl.dropboxusercontent.com", "dropbox.com/s/", "drive.google.com/uc", "docs.google.com/uc", "onedrive.live.com/download", "1drv.ms",
                    "sendspace.com", "wetransfer.com", "we.tl", "duckdns.org", "no-ip.com", "no-ip.org", "ddns.net", "hopto.org", "zapto.org", "sytes.net", "freedns.afraid.org", "dynu.net",
                    "gist.githubusercontent.com", "workers.dev", "glitch.me", "repl.co", "000webhostapp.com", "github.io/raw")
EXAMPLE_HOST = rx(r"^(localhost|.*\.localhost|example\.(com|org|net)|.*\.example\.(com|org|net)|.*\.example|.*\.test|.*\.invalid|.*\.local|host\.docker\.internal|0\.0\.0\.0|::1?|127(\.\d+){3})$")
URL_RE = rx(r"\b((?:https?|wss?|ftps?|sftp|ssh|git|s3|gs)://)([^\s\"'<>`)\]}|\\^]+)")
TLDS = "com|net|org|io|dev|app|ai|co|xyz|me|ly|gg|cc|tk|ru|cn|top|site|online|cloud|link|info|biz|us|uk|de|fr|jp|in|run|page|pages|tech|store|shop|club|live|pro|space|website|fun|icu|work|ml|ga|cf|gq|su|kr|br|eu|ca|au|nl|ch|se|no|fi|pl|ws|tv|fm|im|to|gl|lol|sbs|cfd|rest|bond|today|zip|mov"
BARE_HOST = re.compile(r"[\"'`]((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:" + TLDS + r"))(?::\d+)?(?:/[^\"'`\s]*)?[\"'`]", I)
IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.])")
B64 = re.compile(r"(?<![A-Za-z0-9+/_-])([A-Za-z0-9+/]{40,}={0,2}|[A-Za-z0-9_-]{40,}={0,2})(?![A-Za-z0-9+/=_-])")
HEX_ESC = re.compile(r"((?:\\x[0-9a-fA-F]{2}){8,}|(?:\\u00[0-9a-fA-F]{2}){8,}|(?:%[0-9a-fA-F]{2}){12,})")
CHARCODES = re.compile(r"fromCharCode\s*\(\s*((?:\d{2,3}\s*,\s*){7,}\d{2,3})\s*\)|\bchr\s*\(\s*(\d{2,3})\s*\)(?:\s*\+\s*chr\s*\(\s*\d{2,3}\s*\)){7,}")
LONG_HEX = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{48,})(?![0-9a-fA-F])")
SCRIPT_MIX = re.compile(r"\b\w*[A-Za-z]\w*\b")


def file_kind(path: str, head: bytes = b"") -> str:
    name = path.rsplit("/", 1)[-1].lower()
    ext = name.rsplit(".", 1)[-1] if "." in name.lstrip(".") else ""
    if name in LOCKFILES:
        return "lock"
    if name.startswith(".") and not ext:
        ext = name[1:]
    if ext in CODE_EXT or name in CODE_NAMES or head.startswith(b"#!"):
        return "code"
    if ext in CONFIG_EXT or name in {".npmrc", ".yarnrc", ".envrc", "pip.conf", "pip.ini", ".editorconfig", ".gitattributes", ".gitmodules"}:
        return "config"
    if ext in DOC_EXT or name in {"readme", "license", "licence", "notice", "changelog", "authors", "copying"}:
        return "doc"
    return "other"


def ext_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    return name.rsplit(".", 1)[-1] if "." in name.lstrip(".") else ""


def host_class(host: str, url: str = "") -> str:
    h = host.lower().rstrip(".")
    if not h:
        return ""
    target = (h + url.lower().split(h, 1)[-1]) if url else h
    for pat in EXFIL_HOSTS:
        if h == pat or h.endswith("." + pat) or ("/" in pat and pat in target) or (("." not in pat) and pat in h):
            return "exfil"
    for pat in SUSPICIOUS_HOSTS:
        if h == pat or h.endswith("." + pat) or ("/" in pat and pat in target):
            return "suspicious"
    if h.startswith("xn--") or ".xn--" in h:
        return "suspicious"
    return ""


def classify_host(host: str) -> tuple[bool, str]:
    h = host.strip("[]").lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(h)
        outside = not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_reserved or ip.is_multicast)
        return outside, "ip"
    except ValueError:
        pass
    if EXAMPLE_HOST.match(h) or "." not in h:
        return False, "domain"
    return True, "domain"


def hosts_in_line(line: str) -> list[tuple[str, str, str]]:
    found = []
    spans = []
    for m in URL_RE.finditer(line):
        url = m.group(0).rstrip(".,;:!?*_")
        spans.append(m.span())
        if re.search(r"\$\{?\w|\{\{|\{[a-z_]+\}|%s|<[a-z_-]+>", url.split("/")[2] if url.count("/") >= 2 else url, I):
            found.append(("<dynamic>", "dynamic", url))
            continue
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            host = ""
        if host:
            found.append((host, "url", url))
    for m in IPV4.finditer(line):
        if any(a <= m.start() < b for a, b in spans):
            continue
        try:
            ipaddress.ip_address(m.group(1))
        except ValueError:
            continue
        found.append((m.group(1), "ip", m.group(1)))
    return found


def bare_hosts(line: str) -> list[str]:
    out = []
    for m in BARE_HOST.finditer(line):
        if URL_RE.search(m.group(0)):
            continue
        out.append(m.group(1))
    return out


def decode_b64(s: str) -> bytes | None:
    t = s.rstrip("=")
    if re.fullmatch(r"[0-9a-fA-F]+", t) or len(set(t)) < 12:
        return None
    try:
        if "-" in t or "_" in t:
            return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))
        return base64.b64decode(t + "=" * (-len(t) % 4))
    except (binascii.Error, ValueError):
        return None


def as_text(data: bytes) -> str | None:
    if data[:2] == b"\x1f\x8b":
        try:
            data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(data, 1_000_000)
        except zlib.error:
            return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    printable = sum(1 for c in text if c.isprintable() or c in "\n\r\t")
    if printable / len(text) < 0.9 or len(text) < 12 or len(re.findall(r"[A-Za-z]{3,}", text)) < 2:
        return None
    return text


def decode_runs(line: str) -> list[tuple[str, str]]:
    out = []
    for m in B64.finditer(line):
        s = m.group(1)
        before = line[max(0, m.start() - 40):m.start()].lower()
        if "sha512-" in before or "sha256-" in before or "sha1-" in before or "integrity" in before or "data:image" in before or "data:font" in before:
            continue
        data = decode_b64(s)
        if data is None:
            continue
        text = as_text(data)
        out.append(("base64", text if text is not None else "\0" * len(data)))
    for m in HEX_ESC.finditer(line):
        s = m.group(1)
        try:
            if s.startswith("%"):
                data = bytes(int(h, 16) for h in re.findall(r"%([0-9a-fA-F]{2})", s))
            else:
                data = bytes(int(h, 16) for h in re.findall(r"(?:\\x|\\u00)([0-9a-fA-F]{2})", s))
        except ValueError:
            continue
        text = as_text(data)
        if text:
            out.append(("escaped bytes", text))
    for m in CHARCODES.finditer(line):
        nums = re.findall(r"\d{2,3}", m.group(0))
        text = "".join(chr(int(n)) for n in nums if int(n) < 0x110000)
        if as_text(text.encode("utf-8", "replace")):
            out.append(("character codes", text))
    for m in LONG_HEX.finditer(line):
        s = m.group(1)
        if len(s) % 2:
            continue
        text = as_text(bytes.fromhex(s))
        if text:
            out.append(("hex", text))
    return out


def tag_runs(line: str) -> list[str]:
    runs, cur = [], []
    for ch in line:
        cp = ord(ch)
        if is_tag(cp):
            cur.append(chr(cp - 0xE0000) if 0xE0020 <= cp <= 0xE007E else "")
        elif cur:
            runs.append("".join(cur)); cur = []
    if cur:
        runs.append("".join(cur))
    return runs


def vs_runs(line: str) -> list[tuple[str, int]]:
    runs, cur = [], []
    chars = list(line)
    for i, ch in enumerate(chars):
        cp = ord(ch)
        if is_vs(cp):
            prev = chars[i - 1] if i else ""
            if cp in (0xFE0E, 0xFE0F) and prev and not cur and is_emoji_base(prev):
                continue
            cur.append(cp - 0xFE00 if cp <= 0xFE0F else cp - 0xE0100 + 16)
        elif cur:
            runs.append(cur); cur = []
    if cur:
        runs.append(cur)
    out = []
    for r in runs:
        out.append((bytes(r).decode("utf-8", "replace"), len(r)))
    return out


def invisible_chars(line: str, first_line: bool) -> tuple[list[str], list[str]]:
    inv, bidi = [], []
    chars = list(line)
    for i, ch in enumerate(chars):
        cp = ord(ch)
        if cp in BIDI:
            bidi.append(show(ch))
        elif cp == 0xFEFF and first_line and i == 0:
            continue
        elif cp == 0x200D and 0 < i < len(chars) - 1 and is_emoji_base(chars[i - 1]) or cp == 0x200D and 0 < i < len(chars) - 1 and is_vs(ord(chars[i - 1])) or (cp == 0x200D and 0 < i and 0x1F3FB <= ord(chars[i - 1]) <= 0x1F3FF):
            continue
        elif cp in ZERO_WIDTH:
            inv.append(show(ch))
        elif unicodedata.category(ch) == "Cf" and not is_tag(cp) and not is_vs(cp) and cp not in (0x20E3,) and not (0x1F3FB <= cp <= 0x1F3FF):
            inv.append(show(ch))
    return inv, bidi


def mixed_script(line: str) -> list[str]:
    out = []
    for word in re.findall(r"[^\W\d_]{3,}", line):
        scripts = set()
        for ch in word:
            if ord(ch) < 128:
                scripts.add("latin")
            else:
                name = unicodedata.name(ch, "")
                if name.startswith("CYRILLIC"):
                    scripts.add("cyrillic")
                elif name.startswith("GREEK"):
                    scripts.add("greek")
                elif name.startswith("ARMENIAN"):
                    scripts.add("armenian")
                elif name.startswith(("FULLWIDTH LATIN", "MATHEMATICAL")):
                    scripts.add("lookalike")
        if len(scripts) > 1 or "lookalike" in scripts:
            out.append(word)
    return out


def negated(line: str, start: int) -> bool:
    seg = line[max(0, start - 80):start]
    seg = re.split(r"[.!?;:]\s", seg)[-1]
    return bool(re.search(NEGATION.pattern + r"[\W_]*(?:\s+[\w'*_`-]+){0,3}[\s*_`]*$", seg, re.I))
