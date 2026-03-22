"""
beautifier.py
─────────────
Universal code beautifier — handles every language in ALLOWED_EXTENSIONS,
with a dedicated deep-clean pipeline for Lua / Roblox executor logs and a
best-effort Luraph -> readable-Lua deobfuscation stage.

Public surface (unchanged — bot.py imports these):
  run_beautify(raw, src_name)   -> (result_str, error_str | None)
  fetch_completion(raw_content) -> str
  make_output_filename(ext)     -> str
  _beautify_lua_log(raw)        -> str
  _make_discord_file(data, fn)  -> discord.File
  _fallback_embed(...)          -> discord.Embed
  _fallback_view(content)       -> discord.ui.View
  ALLOWED_EXTENSIONS, MAX_FILE_BYTES, INLINE_LIMIT
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import random
import re as _re
import string
import subprocess
import tempfile
import urllib.parse
from datetime import datetime
from pathlib import Path

import discord
import httpx

# ─── API config ───────────────────────────────────────────────────────────────
API_KEY  = os.getenv("GROK_API_KEY", "xai-jBHOq8gnifsWBT7xBuZgFnn3HrjHiynyNlCRcGpA8wpsZKM041wdmfINag7emFLASy798SPD3HLwWB3Q")
API_URL  = "https://api.x.ai/v1/chat/completions"
MODELS   = ["grok-4-fast"]

MAX_TOKENS     = 131072
MAX_FILE_BYTES = 10_000_000
INLINE_LIMIT   = 1800
CHUNK_SIZE     = 50_000
MAX_RETRIES    = 3

ALLOWED_EXTENSIONS = {
    ".c", ".cpp", ".cs", ".go", ".java", ".kt", ".rs", ".swift",
    ".js", ".jsx", ".ts", ".tsx", ".php", ".rb",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env",
    ".xml", ".html", ".htm", ".css",
    ".lua", ".luau",
    ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ".sql",
    ".txt", ".md", ".rst", ".log",
    ".py", ".pyw",
}

# ─── Language groups ──────────────────────────────────────────────────────────
_LUA_EXTS    = {".lua", ".luau", ".txt", ".log"}
_PYTHON_EXTS = {".py", ".pyw"}
_JS_EXTS     = {".js", ".jsx", ".ts", ".tsx"}
_WEB_EXTS    = {".html", ".htm", ".css"}
_JSON_EXTS   = {".json"}
_RUST_EXTS   = {".rs"}
_GO_EXTS     = {".go"}
_C_EXTS      = {".c", ".cpp", ".cs"}
_JAVA_EXTS   = {".java", ".kt", ".swift"}
_SHELL_EXTS  = {".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd"}
_SQL_EXTS    = {".sql"}
_DATA_EXTS   = {".yaml", ".yml", ".toml", ".ini", ".cfg", ".env", ".xml"}
_DOC_EXTS    = {".md", ".rst"}


def _language_of(src_name: str) -> str:
    ext = Path(src_name).suffix.lower()
    if ext in _LUA_EXTS:    return "lua"
    if ext in _PYTHON_EXTS: return "python"
    if ext in _JS_EXTS:     return "javascript"
    if ext in _WEB_EXTS:    return "web"
    if ext in _JSON_EXTS:   return "json"
    if ext in _RUST_EXTS:   return "rust"
    if ext in _GO_EXTS:     return "go"
    if ext in _C_EXTS:      return "c"
    if ext in _JAVA_EXTS:   return "java"
    if ext in _SHELL_EXTS:  return "shell"
    if ext in _SQL_EXTS:    return "sql"
    if ext in _DATA_EXTS:   return "data"
    if ext in _DOC_EXTS:    return "markdown"
    return "generic"


# ─── Random output filename ───────────────────────────────────────────────────
def make_output_filename(ext: str = ".lua") -> str:
    digits   = "".join(random.choices(string.digits, k=8))
    safe_ext = ext if ext.startswith(".") else f".{ext}"
    return f"beautified_{digits}{safe_ext}"


# ─── System prompts ───────────────────────────────────────────────────────────
_PROMPT_LUA_EXECUTOR = (
    "You are a Lua code beautifier for Roblox executor logs.\n"
    "Convert the flat logged Lua statements into clean, readable, well-structured Lua.\n\n"
    "RULES:\n"
    "1. RAW LUA OUTPUT ONLY — zero markdown, zero backticks, zero code fences.\n"
    "2. Use 4-space indentation. Normalize string quotes to single quotes.\n"
    "3. Group related statements: GetService() calls at top, each Instance.new() block together.\n"
    "4. Preserve every statement and value exactly.\n"
    "5. Output the COMPLETE reformatted file — never truncate.\n"
    "6. NO preamble, NO postamble.\n"
    "7. If approaching output limit, KEEP GOING — stopping early is a failure."
)

_PROMPT_LUA_DEOBFUSCATE = (
    "You are an expert Lua deobfuscator for Roblox (Luraph, Ironbrew, Moonsec, PSU).\n"
    "Convert the obfuscated Lua into clean, readable, idiomatic Lua 5.1/Luau.\n\n"
    "RULES:\n"
    "1. RAW LUA OUTPUT ONLY — zero markdown, zero backticks.\n"
    "2. Rename meaningless identifiers (l1_1, v1 ...) to descriptive names based on usage.\n"
    "3. Reconstruct control flow from VM dispatch tables back to if/for/while.\n"
    "4. Remove packer dead code and no-op assignments.\n"
    "5. Preserve all observable behaviour exactly.\n"
    "6. 4-space indentation. Single-quote strings.\n"
    "7. Output COMPLETE deobfuscated file. Never truncate.\n"
    "8. If a section cannot be fully deobfuscated, add -- [partially deobfuscated] comment.\n"
    "9. NO preamble, NO postamble."
)

_PROMPT_PYTHON = (
    "You are a Python code beautifier.\n"
    "Reformat the Python source into clean, idiomatic Python 3 following PEP 8.\n\n"
    "RULES:\n"
    "1. RAW PYTHON OUTPUT ONLY — no markdown, no code fences.\n"
    "2. 4-space indent, max 88 chars/line (Black style), two blank lines between top-level defs.\n"
    "3. Sort/group imports: stdlib -> third-party -> local, blank line between groups.\n"
    "4. Preserve all logic, values, and comments exactly.\n"
    "5. Output COMPLETE reformatted file. Never truncate.\n"
    "6. NO preamble, NO postamble."
)

_PROMPT_JAVASCRIPT = (
    "You are a JavaScript/TypeScript formatter.\n"
    "Reformat into clean, idiomatic modern JS/TS.\n\n"
    "RULES:\n"
    "1. RAW CODE OUTPUT ONLY — no markdown, no code fences.\n"
    "2. 2-space indent. Single quotes. Trailing commas in multi-line objects/arrays. Semicolons.\n"
    "3. Preserve all logic and values exactly.\n"
    "4. Output COMPLETE reformatted file. Never truncate.\n"
    "5. NO preamble, NO postamble."
)

_PROMPT_C = (
    "You are a C/C++/C# code formatter.\n"
    "Reformat following K&R or Allman style (auto-detect from file).\n\n"
    "RULES:\n"
    "1. RAW CODE OUTPUT ONLY — no markdown, no code fences.\n"
    "2. 4-space indent. Match existing brace style.\n"
    "3. Preserve all logic, macros, and comments exactly.\n"
    "4. Output COMPLETE reformatted file. Never truncate.\n"
    "5. NO preamble, NO postamble."
)

_PROMPT_RUST = (
    "You are a Rust code formatter (rustfmt-style).\n"
    "RULES:\n"
    "1. RAW RUST OUTPUT ONLY — no markdown, no code fences.\n"
    "2. 4-space indent. Max 100 chars/line. Trailing commas in multi-line structs/enums.\n"
    "3. Preserve all logic, lifetimes, attributes, and unsafe blocks.\n"
    "4. Output COMPLETE file. Never truncate. NO preamble, NO postamble."
)

_PROMPT_GO = (
    "You are a Go code formatter (gofmt-style).\n"
    "RULES:\n"
    "1. RAW GO OUTPUT ONLY — no markdown, no code fences.\n"
    "2. Tab indentation. goimports-style import grouping.\n"
    "3. Preserve all logic, comments, and build tags.\n"
    "4. Output COMPLETE file. Never truncate. NO preamble, NO postamble."
)

_PROMPT_JAVA = (
    "You are a Java/Kotlin/Swift formatter.\n"
    "RULES:\n"
    "1. RAW CODE OUTPUT ONLY — no markdown, no code fences.\n"
    "2. 4-space indent. Opening brace on same line. One blank line between methods.\n"
    "3. Preserve all logic and annotations.\n"
    "4. Output COMPLETE file. Never truncate. NO preamble, NO postamble."
)

_PROMPT_SQL = (
    "You are a SQL formatter.\n"
    "RULES:\n"
    "1. RAW SQL OUTPUT ONLY — no markdown, no code fences.\n"
    "2. UPPERCASE reserved words. Each major clause on its own line, 4-space indent for sub-clauses.\n"
    "3. Preserve all logic and values.\n"
    "4. Output COMPLETE SQL. Never truncate. NO preamble, NO postamble."
)

_PROMPT_SHELL = (
    "You are a shell script formatter.\n"
    "RULES:\n"
    "1. RAW SCRIPT OUTPUT ONLY — no markdown, no code fences.\n"
    "2. 2 or 4-space indent (match existing). Consistent quote style.\n"
    "3. Preserve all logic, redirects, pipes, and comments.\n"
    "4. Output COMPLETE file. Never truncate. NO preamble, NO postamble."
)

_PROMPT_WEB = (
    "You are an HTML/CSS formatter.\n"
    "RULES:\n"
    "1. RAW HTML/CSS OUTPUT ONLY — no markdown, no code fences.\n"
    "2. 2-space indent. Self-closing tags only for void elements.\n"
    "3. Preserve all attributes, selectors, and values.\n"
    "4. Output COMPLETE file. Never truncate. NO preamble, NO postamble."
)

_PROMPT_GENERIC = (
    "You are a universal code beautifier.\n"
    "RULES:\n"
    "1. RAW OUTPUT ONLY — no markdown wrappers, no code fences around the whole output.\n"
    "2. Fix indentation, normalize whitespace, group related sections logically.\n"
    "3. Preserve all content and values exactly.\n"
    "4. Output COMPLETE content. Never truncate. NO preamble, NO postamble."
)

_CHUNK_SYSTEM_TMPL = (
    "You are a {language} code beautifier.\n"
    "Reformat the raw {language} chunk into clean, readable code.\n\n"
    "ABSOLUTE RULES:\n"
    "1. OUTPUT EVERY SINGLE LINE — never skip, collapse, or replace lines with '...'.\n"
    "2. RAW CODE ONLY — zero markdown, zero backticks.\n"
    "3. NO preamble, NO postamble.\n"
    "4. PRESERVE ALL VALUES EXACTLY.\n"
    "5. Proper indentation and blank lines between logical sections ARE allowed.\n"
    "6. KEEP GOING if approaching token limit — stopping early is a failure.\n"
    "7. Continuation prompt means: output the next line immediately, no preamble."
)


def _system_prompt_for(lang: str) -> str:
    return {
        "lua":        _PROMPT_LUA_EXECUTOR,
        "python":     _PROMPT_PYTHON,
        "javascript": _PROMPT_JAVASCRIPT,
        "web":        _PROMPT_WEB,
        "json":       _PROMPT_GENERIC,
        "rust":       _PROMPT_RUST,
        "go":         _PROMPT_GO,
        "c":          _PROMPT_C,
        "java":       _PROMPT_JAVA,
        "shell":      _PROMPT_SHELL,
        "sql":        _PROMPT_SQL,
        "data":       _PROMPT_GENERIC,
        "markdown":   _PROMPT_GENERIC,
    }.get(lang, _PROMPT_GENERIC)


def _chunk_system_for(lang: str) -> str:
    names = {
        "lua": "Lua", "python": "Python", "javascript": "JavaScript/TypeScript",
        "web": "HTML/CSS", "json": "JSON", "rust": "Rust", "go": "Go",
        "c": "C/C++/C#", "java": "Java/Kotlin", "shell": "Shell",
        "sql": "SQL", "data": "config/data", "markdown": "Markdown",
    }
    return _CHUNK_SYSTEM_TMPL.format(language=names.get(lang, "code"))


# ─── Obfuscation detector ─────────────────────────────────────────────────────
_LURAPH_SIGNATURES = [b"Luraph", b"LURAPH", b"luraph", b"IronBrew", b"IRONBREW"]
_RX_OBFUSC_LONG_LINE = _re.compile(r'^[^\n]{2000,}', _re.MULTILINE)
_RX_OBFUSC_BYTECODE  = _re.compile(r'local\s+\w+\s*=\s*\{(?:\s*\d+\s*,\s*){50,}')
_RX_OBFUSC_GARBLED   = _re.compile(r'[^\x00-\x7F]{10,}')


def _looks_obfuscated(raw: str) -> bool:
    raw_bytes = raw.encode("utf-8", errors="replace")
    for sig in _LURAPH_SIGNATURES:
        if sig in raw_bytes:
            return True
    if _RX_OBFUSC_LONG_LINE.search(raw):
        return True
    if _RX_OBFUSC_BYTECODE.search(raw):
        return True
    if _RX_OBFUSC_GARBLED.search(raw):
        return True
    tokens   = _re.findall(r'\b\w+\b', raw[:5000])
    keywords = {
        "local", "function", "end", "if", "then", "else", "elseif",
        "for", "while", "do", "return", "and", "or", "not", "in",
        "repeat", "until", "break", "true", "false", "nil",
    }
    if tokens and len(tokens) > 100:
        density = sum(1 for t in tokens if t in keywords) / len(tokens)
        if density < 0.02:
            return True
    return False


# ─── Per-language CLI formatters ──────────────────────────────────────────────
_TOOL_CACHE: dict[str, bool] = {}


def _tool_available(name: str) -> bool:
    if name not in _TOOL_CACHE:
        try:
            subprocess.run([name, "--version"], capture_output=True, timeout=5)
            _TOOL_CACHE[name] = True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            _TOOL_CACHE[name] = False
            print(f"[formatter] {name!r} not found — skipping")
    return _TOOL_CACHE[name]


def _run_formatter(cmd: list[str], code: str, timeout: int = 30) -> str | None:
    try:
        proc = subprocess.run(cmd, input=code, text=True, capture_output=True, timeout=timeout)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout
        print(f"[formatter] {cmd[0]} failed (rc={proc.returncode}): {proc.stderr[:200]}")
        return None
    except subprocess.TimeoutExpired:
        print(f"[formatter] {cmd[0]} timed out")
        return None
    except Exception as exc:
        print(f"[formatter] {cmd[0]} error: {exc}")
        return None


def _run_formatter_inplace(cmd_fn, code: str, suffix: str, timeout: int = 30) -> str | None:
    path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=suffix, delete=False, encoding="utf-8") as fh:
            fh.write(code)
            path = fh.name
        proc = subprocess.run(cmd_fn(path), capture_output=True, timeout=timeout)
        if proc.returncode == 0:
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        return None
    except Exception as exc:
        print(f"[formatter] inplace error: {exc}")
        return None
    finally:
        if path:
            try:
                os.unlink(path)
            except Exception:
                pass


def _format_with_tool(code: str, lang: str) -> str | None:
    if lang == "lua":
        return _run_lua_format(code)

    if lang == "python" and _tool_available("black"):
        r = _run_formatter_inplace(lambda p: ["black", "--quiet", "--line-length=88", p], code, ".py")
        if r:
            print("[formatter] black OK")
        return r

    if lang == "javascript":
        for name in ("prettier", "npx"):
            if _tool_available(name):
                cmd = [name, "--stdin-filepath", "file.ts"] if name == "prettier" else \
                      ["npx", "prettier", "--stdin-filepath", "file.ts"]
                r = _run_formatter(cmd, code)
                if r:
                    print(f"[formatter] prettier via {name} OK")
                    return r
        return None

    if lang == "web":
        for name in ("prettier", "npx"):
            if _tool_available(name):
                cmd = [name, "--stdin-filepath", "file.html"] if name == "prettier" else \
                      ["npx", "prettier", "--stdin-filepath", "file.html"]
                r = _run_formatter(cmd, code)
                if r:
                    return r
        return None

    if lang == "json":
        import json
        try:
            return json.dumps(json.loads(code), indent=2, ensure_ascii=False) + "\n"
        except json.JSONDecodeError:
            return None

    if lang == "rust" and _tool_available("rustfmt"):
        r = _run_formatter_inplace(lambda p: ["rustfmt", "--edition=2021", p], code, ".rs")
        if r:
            print("[formatter] rustfmt OK")
        return r

    if lang == "go" and _tool_available("gofmt"):
        r = _run_formatter(["gofmt"], code)
        if r:
            print("[formatter] gofmt OK")
        return r

    if lang == "c" and _tool_available("clang-format"):
        r = _run_formatter(["clang-format", "--style=Google"], code)
        if r:
            print("[formatter] clang-format OK")
        return r

    if lang == "sql":
        try:
            import sqlparse  # type: ignore
            r = sqlparse.format(code, reindent=True, keyword_case="upper",
                                identifier_case="lower", indent_width=4)
            if r.strip():
                print("[formatter] sqlparse OK")
                return r
        except ImportError:
            pass
        return None

    return None


# ─── lua-format integration ───────────────────────────────────────────────────
_LUA_FORMAT_AVAILABLE: bool | None = None


def _lua_format_available() -> bool:
    global _LUA_FORMAT_AVAILABLE
    if _LUA_FORMAT_AVAILABLE is None:
        try:
            subprocess.run(["lua-format", "--version"], capture_output=True, timeout=5)
            _LUA_FORMAT_AVAILABLE = True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            _LUA_FORMAT_AVAILABLE = False
            print("[lua-format] binary not found — skipping")
    return _LUA_FORMAT_AVAILABLE


# Hard syntax filters — must match BEFORE lua-format is called
_RX_NUMERIC_ID        = _re.compile(r'^\d+[:.]')
_RX_INCOMPLETE_ASSIGN = _re.compile(r'^\w[\w.]*\s*=\s*$')
_RX_NUMERIC_SEGMENT   = _re.compile(r'\.\d+\w')
_RX_SPACED_IDENT      = _re.compile(r'^[A-Za-z_]\w*\s+[A-Za-z_]\w*\.')
_RX_SIGNAL_CONNECT_RAW = _re.compile(
    r'^[\w.]+(?:(?::[\w]+)*)?:(Connect|Once)\(function\([^)]*\)\s*end\)$'
)
_RX_BARE_READ = _re.compile(r'^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){1,}$')


def _is_lua_format_safe(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if _RX_NUMERIC_ID.match(s):         return False
    if _RX_INCOMPLETE_ASSIGN.match(s):  return False
    if _RX_NUMERIC_SEGMENT.search(s):   return False
    if _RX_SPACED_IDENT.match(s):       return False
    if _RX_BARE_READ.match(s) and '(' not in s and '=' not in s:
        return False
    if _RX_SIGNAL_CONNECT_RAW.match(s): return False
    return True


def _pre_sanitize_for_lua_format(code: str) -> tuple[str, dict[int, str]]:
    lines   = code.splitlines(keepends=True)
    out     = []
    removed: dict[int, str] = {}
    for i, line in enumerate(lines):
        if _is_lua_format_safe(line):
            out.append(line)
        else:
            removed[i] = line.rstrip('\n')
            out.append('\n')
    return "".join(out), removed


def _run_lua_format(code: str) -> str | None:
    if not _lua_format_available():
        return None
    sanitized, removed = _pre_sanitize_for_lua_format(code)
    if not sanitized.strip():
        return None
    try:
        proc = subprocess.run(
            ["lua-format", "--indent-width=4", "--no-keep-simple-block-one-line",
             "--no-keep-simple-control-block-one-line", "--column-limit=120",
             "--spaces-before-call=1", "--chained-method-call-colon-aligns"],
            input=sanitized, text=True, capture_output=True, timeout=30,
        )
    except subprocess.TimeoutExpired:
        print("[lua-format] timed out")
        return None
    except Exception as exc:
        print(f"[lua-format] error: {exc}")
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    if not removed:
        return proc.stdout
    fmt_lines = proc.stdout.splitlines(keepends=True)
    result: list[str] = list(fmt_lines)
    for idx in sorted(removed.keys(), reverse=True):
        result.insert(min(idx, len(result)), removed[idx] + '\n')
    return "".join(result)


# ─── Lua line normalisation ───────────────────────────────────────────────────
_RX_BRACKET_TYPE    = _re.compile(r'^([\w.]+\s*=\s*)\[(\w+)\]\s+(.+)$')
_RX_RHS_NUMBER      = _re.compile(r'^-?\d+(\.\d+)?(e[+-]?\d+)?$', _re.IGNORECASE)
_RX_RHS_BOOL_NIL    = _re.compile(r'^(true|false|nil)$')
_RX_RHS_QUOTED      = _re.compile(r"""^(['"]).*\1$""", _re.DOTALL)
_RX_RHS_CONSTRUCTOR = _re.compile(
    r'^(Color3|CFrame|Vector3|UDim2|UDim|Vector2|ColorSequence|BrickColor|'
    r'NumberRange|NumberSequence|PhysicalProperties|TweenInfo|Ray|Rect|Font|Enum)\b'
)
_RX_RHS_IDENTIFIER  = _re.compile(r'^[A-Za-z_]\w*$')
_RX_RHS_DOTTED_PATH = _re.compile(r'^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$')
_RX_UDIM2_BRACES    = _re.compile(r'UDim2\.new\(\{([^}]*)\},\s*\{([^}]*)\}\)')
_RX_COLORSEQ_BARE   = _re.compile(r'ColorSequence\.new\(([^)]+)\)')
_RX_UUID_SPACED     = _re.compile(
    r'\b([0-9a-f]{8})\s*-\s*([0-9a-f]{4})\s*-\s*([0-9a-f]{4})\s*-\s*'
    r'([0-9a-f]{4})\s*-\s*([0-9a-f]{12})\b', _re.IGNORECASE,
)


def _is_valid_lua_rhs(rhs: str) -> bool:
    r = rhs.strip()
    if not r:                          return True
    if _RX_RHS_NUMBER.match(r):        return True
    if _RX_RHS_BOOL_NIL.match(r):      return True
    if _RX_RHS_QUOTED.match(r):        return True
    if _RX_RHS_CONSTRUCTOR.match(r):   return True
    if _RX_RHS_IDENTIFIER.match(r):    return True
    if _RX_RHS_DOTTED_PATH.match(r):   return True
    if r[0] in '({[':                  return True
    return False


def _normalise_line(line: str) -> str:
    s = line.strip()
    if not s:
        return line
    s = _RX_UUID_SPACED.sub(r'\1-\2-\3-\4-\5', s)
    if 'UDim2.new(' in s:
        s = _RX_UDIM2_BRACES.sub(lambda m: f'UDim2.new({m.group(1).strip()}, {m.group(2).strip()})', s)
    if 'ColorSequence.new(' in s:
        def _fix_cs(m: _re.Match) -> str:
            raw = m.group(1).strip()
            return m.group(0) if ',' in raw else 'ColorSequence.new(' + ', '.join(raw.split()) + ')'
        s = _RX_COLORSEQ_BARE.sub(_fix_cs, s)
    bm = _RX_BRACKET_TYPE.match(s)
    if bm:
        lhs, rhs = bm.group(1), bm.group(3)
        if not _is_valid_lua_rhs(rhs):
            rhs = "'" + rhs.replace("\\", "\\\\").replace("'", "\\'") + "'"
        s = lhs + rhs
    return s


# ─── Lua spam / syntax filters ────────────────────────────────────────────────
_RX_COLOR3_SPAM = _re.compile(
    r'^(Frame|UIStroke|TextButton|TextLabel|TextBox|'
    r'ImageLabel|ImageButton|ScrollingFrame|ViewportFrame|'
    r'UICorner|UIListLayout|UIGridLayout|UIPadding|UIAspectRatioConstraint)'
    r'\.\w+\s*=\s*Color3\.new\('
)
_RX_PROP_KEY          = _re.compile(r'^(\w+\.\w+)')
_COLOR3_MAX           = 5
_BARE_READ_MAX        = 2
_RX_TEXTLABEL_POLL    = _re.compile(r"^[\w.]+\.Text\s*=\s*'(FPS:|Speed:|Ping:)")
_TEXTLABEL_SAMPLE_MAX = 5
_RX_INST_NEW          = _re.compile(r'^local\s+\w+\s*=\s*Instance\.new\(')
_RX_POLL_CALL         = _re.compile(
    r'^[A-Za-z_][\w.]*:(FindFirstChild|WaitForChild|GetService|'
    r'FindFirstChildOfClass|GetFullName|GetDescendants|GetChildren|GetPlayers)\([^)]*\)\s*$'
)

# ─── luaparser optional import ────────────────────────────────────────────────
try:
    from luaparser import ast as _lua_ast  # type: ignore
    _LUAPARSER_AVAILABLE = True
except ImportError:
    _LUAPARSER_AVAILABLE = False
    print("[beautify] luaparser not installed — raw passthrough. pip install luaparser")


def _try_lua_format_block(src: str) -> str | None:
    if not _LUAPARSER_AVAILABLE or not src.strip():
        return None
    try:
        tree = _lua_ast.parse(src.strip())
        return _lua_ast.to_lua_source(tree)
    except Exception:
        return None


def _is_bare_read_line(s: str) -> bool:
    if _RX_SIGNAL_CONNECT_RAW.match(s):
        return True
    return bool(_RX_BARE_READ.match(s) and '(' not in s and '=' not in s)


def _format_lines(lines: list[str]) -> list[str]:
    full = _try_lua_format_block("\n".join(lines))
    if full:
        return full.strip().splitlines()
    out: list[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            out.append('')
            continue
        fmt = _try_lua_format_block(s)
        if fmt is None:
            out.append(s)
        else:
            fs = fmt.strip()
            out.append(s if '\n' in fs else fs)
    return out


def _format_block(lines: list[str]) -> str:
    bare_indices: set[int] = set()
    parseable: list[str]   = []
    for i, line in enumerate(lines):
        s = line.strip()
        if s and _is_bare_read_line(s):
            bare_indices.add(i)
        else:
            parseable.append(line)
    if len(bare_indices) == len(lines):
        return "\n".join(l.strip() for l in lines)
    if not bare_indices:
        return "\n".join(_format_lines(parseable))
    formatted = _format_lines(parseable)
    out: list[str] = []
    pi = 0
    for i, line in enumerate(lines):
        if i in bare_indices:
            out.append(line.strip())
        else:
            out.append(formatted[pi] if pi < len(formatted) else line.strip())
            pi += 1
    return "\n".join(out)


def _beautify_lua_log(raw: str) -> str:
    """Four-pass Roblox executor log beautifier."""
    lines             = raw.splitlines()
    color3_counts:    dict[str, int] = {}
    bare_read_counts: dict[str, int] = {}
    textlabel_seen:   dict[str, set] = {}
    clean: list[str]  = []

    # Pass 1 — Normalise + Filter
    for raw_line in lines:
        l = _normalise_line(raw_line.rstrip())
        s = l.strip()
        if not s:
            clean.append(''); continue
        if _RX_NUMERIC_ID.match(s):        continue
        if _RX_INCOMPLETE_ASSIGN.match(s): continue
        if _RX_NUMERIC_SEGMENT.search(s):  continue
        if _RX_SPACED_IDENT.match(s):      continue
        if _RX_COLOR3_SPAM.match(s):
            km = _RX_PROP_KEY.match(s)
            if km:
                key = km.group(1)
                color3_counts[key] = color3_counts.get(key, 0) + 1
                if color3_counts[key] > _COLOR3_MAX:
                    continue
        if _is_bare_read_line(s):
            bare_read_counts[s] = bare_read_counts.get(s, 0) + 1
            if bare_read_counts[s] > _BARE_READ_MAX:
                continue
        pm = _RX_TEXTLABEL_POLL.match(s)
        if pm:
            prefix = pm.group(1)
            seen   = textlabel_seen.setdefault(prefix, set())
            if s in seen or len(seen) >= _TEXTLABEL_SAMPLE_MAX:
                continue
            seen.add(s)
        clean.append(l)

    # Pass 2 — Dedup
    deduped: list[str] = []
    for l in clean:
        if deduped and l == deduped[-1]:
            continue
        deduped.append(l)
    seen_polls: set[str] = set()
    deduped2: list[str]  = []
    for l in deduped:
        s = l.strip()
        if s and _RX_POLL_CALL.match(s):
            if l in seen_polls: continue
            seen_polls.add(l)
        deduped2.append(l)

    # Pass 3 — Group
    blocks: list[list[str]] = []
    cur: list[str]           = []
    for l in deduped2:
        if not l.strip():
            if cur: blocks.append(cur); cur = []
            continue
        if _RX_INST_NEW.match(l.strip()) and cur:
            blocks.append(cur); cur = []
        cur.append(l)
    if cur:
        blocks.append(cur)

    # Pass 4 — Format
    return "\n\n".join(_format_block(b) for b in blocks if b)


def _preprocess(raw: str) -> str:
    return _beautify_lua_log(raw)


# ─── API layer ────────────────────────────────────────────────────────────────
async def _raw_api_call(messages: list) -> tuple[str, str]:
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            resp = await client.post(
                API_URL,
                headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
                json={"model": MODELS[0], "max_tokens": MAX_TOKENS, "messages": messages},
            )
    except httpx.ConnectError as e:
        raise RuntimeError(f"Cannot connect to {API_URL}: {e}")
    except httpx.TimeoutException:
        raise RuntimeError("Request timed out after 600 s")
    except Exception as e:
        raise RuntimeError(f"HTTP error: {e}")

    print(f"[API] status={resp.status_code} len={len(resp.text)}")
    if resp.status_code != 200:
        raise RuntimeError(f"API {resp.status_code}: {resp.text[:500]}")
    try:
        body = resp.json()
    except Exception:
        raise RuntimeError(f"Non-JSON 200: {resp.text[:300]}")
    choices = body.get("choices") or []
    if not choices:
        raise RuntimeError(f"No choices: {resp.text[:500]}")
    choice = choices[0]
    finish = choice.get("finish_reason") or "unknown"
    text   = (choice.get("message") or {}).get("content") or ""
    if not text.strip():
        raise RuntimeError(f"Empty content, finish={finish}")
    return text, finish


async def _call_api_full(messages: list) -> str:
    accumulated:  list[str] = []
    current_msgs: list      = list(messages)
    for turn in range(8):
        text, finish = await _raw_api_call(current_msgs)
        if text.lstrip().startswith("```"):
            text = text.split("\n", 1)[-1]
        if text.rstrip().endswith("```"):
            text = text.rsplit("```", 1)[0]
        accumulated.append(text)
        print(f"[API] turn={turn} finish={finish!r} out={len(text)}")
        if finish != "length":
            break
        current_msgs = current_msgs + [
            {"role": "assistant", "content": text},
            {"role": "user", "content":
                "Continue from EXACTLY where you stopped. Raw text only, no preamble."},
        ]
    return "".join(accumulated)


def _split_into_chunks(content: str, chunk_size: int) -> list[str]:
    lines, chunks, current, size = content.splitlines(keepends=True), [], [], 0
    for line in lines:
        if size + len(line) > chunk_size and current:
            chunks.append("".join(current))
            current, size = [line], len(line)
        else:
            current.append(line); size += len(line)
    if current:
        chunks.append("".join(current))
    return chunks


async def _process_chunk(i: int, chunk: str, total: int, system: str) -> tuple[int, str]:
    messages  = [{"role": "system", "content": system}, {"role": "user", "content": chunk}]
    last_err  = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            print(f"[API] chunk {i}/{total} attempt {attempt} input={len(chunk)}")
            result = await _call_api_full(messages)
            if not result.strip():
                raise RuntimeError("Empty result")
            return i, result
        except Exception as exc:
            last_err = exc
            await asyncio.sleep(2 ** attempt)
    print(f"[API] chunk {i}/{total} ALL RETRIES FAILED ({last_err}) — raw fallback")
    return i, chunk


async def fetch_completion(raw_content: str, lang: str = "lua") -> str:
    """Beautify raw_content. lang selects the correct system prompts."""
    system    = _system_prompt_for(lang)
    chunk_sys = _chunk_system_for(lang)
    total     = len(raw_content)
    print(f"[API] input={total} chars model={MODELS[0]} lang={lang}")

    if total <= CHUNK_SIZE:
        _, result = await _process_chunk(0, raw_content, 1, system)
        return result.strip()

    chunks = _split_into_chunks(raw_content, CHUNK_SIZE)
    n      = len(chunks)
    print(f"[API] parallel mode — {n} chunks")
    pairs  = await asyncio.gather(
        *[_process_chunk(i, c, n, chunk_sys) for i, c in enumerate(chunks)],
        return_exceptions=True,
    )
    results = []
    for idx, pair in enumerate(pairs):
        if isinstance(pair, Exception):
            results.append((idx, chunks[idx]))
        else:
            results.append(pair)
    results.sort(key=lambda x: x[0])
    return "\n".join(p.strip() for _, p in results)


def _strip_code_fences(text: str) -> str:
    t = text.strip()
    if t.lstrip().startswith("```"):
        t = t.split("\n", 1)[-1]
    if t.rstrip().endswith("```"):
        t = t.rsplit("```", 1)[0]
    return t.strip()


# ─── Main pipeline ────────────────────────────────────────────────────────────
async def run_beautify(raw: str, src_name: str) -> tuple[str, str | None]:
    """
    Language-aware pipeline.

    Lua/.txt/.log:
      0. [optional] Luraph deobfuscation AI pass
      1. lua-format structural pass
      2. luaparser normalisation pass
      3. AI semantic polish

    All other languages:
      1. Language-specific CLI formatter (black/prettier/rustfmt/gofmt/etc.)
      2. AI polish with language-tuned prompt
    """
    lang = _language_of(src_name)
    print(f"[beautify] lang={lang!r} src={src_name!r}")

    # ── Lua path ─────────────────────────────────────────────────────────────
    if lang == "lua":
        best = raw

        # Stage 0 — deobfuscation
        if _looks_obfuscated(raw):
            print("[beautify] obfuscated Lua detected — deobfuscation pass")
            try:
                deob = await _call_api_full([
                    {"role": "system", "content": _PROMPT_LUA_DEOBFUSCATE},
                    {"role": "user",   "content": raw},
                ])
                deob = _strip_code_fences(deob)
                if len(deob.strip()) >= len(raw) * 0.30:
                    best = deob
                    print("[beautify] deobfuscation accepted")
                else:
                    print("[beautify] deobfuscation shrank too much — skipping")
            except Exception as exc:
                print(f"[beautify] deobfuscation failed ({exc})")

        # Stage 1 — lua-format
        lf = _run_lua_format(best)
        if lf and len(lf.strip()) >= len(best) * 0.40:
            print(f"[beautify] lua-format: {len(best.splitlines())} -> {len(lf.splitlines())} lines")
            best = lf
        else:
            print("[beautify] lua-format unavailable or shrank too much")

        # Stage 2 — luaparser
        py_out = _beautify_lua_log(best)
        print(f"[beautify] luaparser: {len(best.splitlines())} -> {len(py_out.splitlines())} lines")
        if len(py_out.strip()) >= len(best) * 0.40:
            best = py_out
        else:
            print("[beautify] luaparser shrank too much — keeping previous")

        # Stage 3 — AI polish
        try:
            ai = _strip_code_fences(await fetch_completion(best, lang="lua"))
            if len(ai) < len(best) * 0.40:
                print("[beautify] AI shrank too much — using pre-AI result")
                return best, None
            print(f"[beautify] AI polish: {len(best.splitlines())} -> {len(ai.splitlines())} lines")
            return ai, None
        except Exception as exc:
            print(f"[beautify] AI polish skipped ({exc})")
            return best, None

    # ── All other languages ──────────────────────────────────────────────────
    best = raw

    # Stage 1 — CLI formatter
    tool_out = _format_with_tool(raw, lang)
    if tool_out and len(tool_out.strip()) >= len(raw) * 0.40:
        print(f"[beautify] CLI formatter: {len(raw.splitlines())} -> {len(tool_out.splitlines())} lines")
        best = tool_out
    else:
        print(f"[beautify] no CLI formatter for lang={lang!r} or shrank too much")

    # Stage 2 — AI polish
    try:
        ai = _strip_code_fences(await fetch_completion(best, lang=lang))
        if len(ai) < len(best) * 0.40:
            print("[beautify] AI shrank too much — using CLI result")
            return best, None
        print(f"[beautify] AI polish: {len(best.splitlines())} -> {len(ai.splitlines())} lines")
        return ai, None
    except Exception as exc:
        print(f"[beautify] AI polish skipped ({exc})")
        return best, None


# ─── Discord helpers ──────────────────────────────────────────────────────────
_CLAUDE_PROMPT_PREFIX = (
    "Beautify and format the following code/text. "
    "Fix indentation, normalize style, and open with a SUMMARY block (3-5 bullets). "
    "Return formatted output only:\n\n"
)


def _claude_fallback_url(content: str) -> str:
    params = urllib.parse.urlencode({"model": "claude-sonnet-4-6", "q": _CLAUDE_PROMPT_PREFIX + content})
    return f"https://claude.ai/new?{params}"


def _fallback_view(content: str) -> discord.ui.View:
    view = discord.ui.View()
    view.add_item(discord.ui.Button(
        label="✨ Open in Claude",
        url=_claude_fallback_url(content),
        style=discord.ButtonStyle.link,
    ))
    return view


def _fallback_embed(error: str, author_name: str, avatar_url: str) -> discord.Embed:
    e = discord.Embed(
        title="⚠️ API Down — Open in Claude instead",
        description=(
            f"**Error:** `{error[:200]}`\n\n"
            "Click **Open in Claude** to beautify in your browser.\n"
            "Your original file is attached as backup."
        ),
        color=0xF5A623,
        timestamp=datetime.utcnow(),
    )
    e.set_footer(text=f"Requested by {author_name}", icon_url=avatar_url)
    return e


def _make_discord_file(data: str, filename: str) -> discord.File:
    buf = io.BytesIO(data.encode("utf-8"))
    buf.seek(0)
    return discord.File(fp=buf, filename=filename)


# ─── CLI ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    _log = logging.getLogger("beautifier-cli")

    async def _run(files: list[str], dry_run: bool) -> None:
        for path in files:
            if not os.path.isfile(path):
                _log.error("Not a file: %s", path); continue
            try:
                raw = open(path, encoding="utf-8").read()
            except OSError as e:
                _log.error("Cannot read %s: %s", path, e); continue
            result, err = await run_beautify(raw, path)
            if err:
                _log.warning("Error for %s: %s", path, err)
            if dry_run:
                print(f"--- {path} ---\n{result}")
            else:
                try:
                    open(path, "w", encoding="utf-8").write(result)
                    _log.info("Beautified: %s", path)
                except OSError as e:
                    _log.error("Cannot write %s: %s", path, e)

    p = argparse.ArgumentParser(description="Universal code beautifier CLI")
    p.add_argument("files", nargs="+", metavar="FILE")
    p.add_argument("--dry-run", action="store_true", help="Print result instead of writing back")
    args = p.parse_args()
    asyncio.run(_run(args.files, args.dry_run))
