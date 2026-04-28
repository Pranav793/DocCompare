"""Build a call graph from parsed CodeMap using tree-sitter AST walking.

Strategy:
  1. Try pycg-rs CLI (fast, Rust-based) via subprocess -- Python only.
  2. Fall back to multi-language tree-sitter AST walking for call extraction.
  3. Resolve cross-file references using Import data from CodeFileMap.
  4. Detect entry points per language (decorators, routes, exports, pages).
  5. Compute reachability from entry points via BFS.

Supported languages:
  - Python: function calls, decorator-based entry points
  - JS/TS/TSX: call_expression, JSX component usage, Express/Next.js patterns
  - Go, Rust, Java: call_expression-based extraction
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from collections import defaultdict, deque
from pathlib import Path

from doccompare.models.call_graph import CallEdge, CallGraph
from doccompare.models.code_map import CodeMap, CodeFileMap, Symbol, SymbolKind

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Language-specific builtins to ignore
# ---------------------------------------------------------------------------

_PYTHON_BUILTINS = frozenset({
    "print", "len", "str", "int", "float", "bool", "list", "dict", "set",
    "tuple", "type", "isinstance", "hasattr", "getattr", "setattr", "super",
    "range", "enumerate", "zip", "map", "filter", "sorted", "reversed",
    "any", "all", "min", "max", "sum", "abs", "round", "open", "repr",
    "id", "hash", "callable", "dir", "vars", "next", "iter", "input",
    "format", "chr", "ord", "hex", "oct", "bin", "pow", "divmod",
    "issubclass", "property", "staticmethod", "classmethod",
})

_JS_BUILTINS = frozenset({
    "console", "JSON", "Math", "Date", "Array", "Object", "String",
    "Number", "Boolean", "RegExp", "Error", "Map", "Set", "WeakMap",
    "WeakSet", "Promise", "Symbol", "Proxy", "Reflect", "parseInt",
    "parseFloat", "isNaN", "isFinite", "encodeURIComponent",
    "decodeURIComponent", "encodeURI", "decodeURI", "setTimeout",
    "setInterval", "clearTimeout", "clearInterval", "fetch",
    "require", "alert", "confirm", "prompt",
})

_GO_BUILTINS = frozenset({
    "fmt", "log", "make", "append", "len", "cap", "new", "panic",
    "recover", "close", "delete", "copy", "print", "println",
})

_JAVA_BUILTINS = frozenset({
    "System", "String", "Integer", "Long", "Double", "Float",
    "Boolean", "Arrays", "Collections", "Math", "Objects",
})

_BUILTINS_BY_LANG: dict[str, frozenset[str]] = {
    "python": _PYTHON_BUILTINS,
    "javascript": _JS_BUILTINS,
    "typescript": _JS_BUILTINS,
    "tsx": _JS_BUILTINS,
    "go": _GO_BUILTINS,
    "rust": frozenset(),
    "java": _JAVA_BUILTINS,
}


# ---------------------------------------------------------------------------
# Call expression AST node types per language
# ---------------------------------------------------------------------------

_CALL_NODE_TYPES: dict[str, set[str]] = {
    "python": {"call"},
    "javascript": {"call_expression"},
    "typescript": {"call_expression"},
    "tsx": {"call_expression"},
    "go": {"call_expression"},
    "rust": {"call_expression"},
    "java": {"method_invocation"},
}

# JSX opening elements are effectively "calls" to components
_JSX_OPEN_TYPES = {"jsx_opening_element", "jsx_self_closing_element"}


# ---------------------------------------------------------------------------
# Entry point detection — multi-language
# ---------------------------------------------------------------------------

_PY_ENTRY_DECORATORS = [
    re.compile(r"@(app|router|api|bp|blueprint)\.(get|post|put|patch|delete|route|api_route|websocket)", re.I),
    re.compile(r"@(click\.command|typer\.command|app\.command)"),
    re.compile(r"@(celery_app|shared_task|task)\.(task)?"),
]

_JS_ROUTE_PATTERNS = [
    re.compile(r"\.(get|post|put|patch|delete|use|all|route)\s*\(", re.I),
]

_NEXTJS_PAGE_RE = re.compile(
    r"(^pages/|^app/|/pages/|/app/).*(page|layout|route|loading|error)\.(tsx?|jsx?|js)$",
    re.I,
)

_REACT_COMPONENT_RE = re.compile(r"^[A-Z][a-zA-Z0-9]*$")

_TEST_NAME_RE = re.compile(r"^test_|_test$|\.test\.|\.spec\.|__tests__")


def _detect_entry_points(code_map: CodeMap) -> list[str]:
    """Find symbols that are entry points across all supported languages."""
    entry_points: list[str] = []
    seen: set[str] = set()

    for f in code_map.files:
        lang = f.language

        if lang == "python":
            for sym in f.all_public_symbols:
                if sym.qualified_name in seen:
                    continue
                for dec in sym.decorators:
                    if any(p.search(dec) for p in _PY_ENTRY_DECORATORS):
                        entry_points.append(sym.qualified_name)
                        seen.add(sym.qualified_name)
                        break
                if sym.name == "main" and sym.kind == SymbolKind.FUNCTION:
                    if sym.qualified_name not in seen:
                        entry_points.append(sym.qualified_name)
                        seen.add(sym.qualified_name)

        elif lang in ("javascript", "typescript", "tsx"):
            is_page = bool(_NEXTJS_PAGE_RE.search(f.file_path))

            for sym in f.all_public_symbols:
                if sym.qualified_name in seen:
                    continue

                # Next.js pages / API routes: any default export in a page file
                if is_page and sym.is_public:
                    entry_points.append(sym.qualified_name)
                    seen.add(sym.qualified_name)
                    continue

                # Express-style route handlers (detected from signature patterns)
                if sym.signature and any(p.search(sym.signature) for p in _JS_ROUTE_PATTERNS):
                    entry_points.append(sym.qualified_name)
                    seen.add(sym.qualified_name)
                    continue

                # Exported React components (PascalCase exported functions)
                if (sym.is_public
                        and sym.kind == SymbolKind.FUNCTION
                        and _REACT_COMPONENT_RE.match(sym.name)):
                    entry_points.append(sym.qualified_name)
                    seen.add(sym.qualified_name)
                    continue

                # Exported functions named handler/middleware/main
                if sym.is_public and sym.name in ("handler", "middleware", "main", "default"):
                    entry_points.append(sym.qualified_name)
                    seen.add(sym.qualified_name)

        elif lang == "go":
            for sym in f.all_public_symbols:
                if sym.qualified_name in seen:
                    continue
                if sym.name == "main" or sym.name.startswith("Handle") or sym.name.startswith("Serve"):
                    entry_points.append(sym.qualified_name)
                    seen.add(sym.qualified_name)

        elif lang == "java":
            for sym in f.all_public_symbols:
                if sym.qualified_name in seen:
                    continue
                if sym.name == "main":
                    entry_points.append(sym.qualified_name)
                    seen.add(sym.qualified_name)
                for dec in sym.decorators:
                    if any(x in dec for x in ("@GetMapping", "@PostMapping", "@RequestMapping",
                                               "@PutMapping", "@DeleteMapping", "@RestController")):
                        entry_points.append(sym.qualified_name)
                        seen.add(sym.qualified_name)
                        break

    return entry_points


# ---------------------------------------------------------------------------
# Tree-sitter call extraction — multi-language
# ---------------------------------------------------------------------------

def _extract_calls_from_source(file_map: CodeFileMap) -> list[tuple[str, str, int]]:
    """Extract (caller_qname, callee_name, line) tuples from a parsed file.

    Handles Python calls, JS/TS call_expressions, JSX component usage,
    Go/Rust call_expressions, and Java method invocations.
    """
    if not file_map.raw_source:
        return []

    try:
        from doccompare.parsers.code_parser import _get_parser, _node_text
    except ImportError:
        return []

    ext_map = {
        "python": ".py", "javascript": ".js", "typescript": ".ts",
        "tsx": ".tsx", "go": ".go", "rust": ".rs", "java": ".java",
    }
    ext = ext_map.get(file_map.language)
    if not ext:
        return []

    result = _get_parser(ext)
    if result is None:
        return []
    parser, _ = result

    lang = file_map.language
    call_types = _CALL_NODE_TYPES.get(lang, {"call_expression"})
    track_jsx = lang in ("javascript", "typescript", "tsx")
    builtins = _BUILTINS_BY_LANG.get(lang, frozenset())

    source_bytes = file_map.raw_source.encode("utf-8")
    tree = parser.parse(source_bytes)

    # Build line -> owning symbol lookup
    sym_ranges: list[tuple[str, int, int]] = []
    for sym in file_map.symbols:
        sym_ranges.append((sym.qualified_name, sym.start_line, sym.end_line))
        for child in sym.children:
            sym_ranges.append((child.qualified_name, child.start_line, child.end_line))
    sym_ranges.sort(key=lambda x: (x[1], -x[2]))

    def _owning_symbol(line: int) -> str | None:
        for qn, start, end in sym_ranges:
            if start <= line <= end:
                return qn
        return None

    def _callee_name(node) -> str:
        """Extract the callee name from a call expression node."""
        text = _node_text(node, source_bytes)
        return text.split("(")[0].strip()

    calls: list[tuple[str, str, int]] = []

    def _walk_calls(node) -> None:
        if node.type in call_types:
            func_node = node.children[0] if node.children else None
            if func_node:
                callee = _callee_name(func_node)
                line = node.start_point[0] + 1
                caller = _owning_symbol(line)
                if caller and callee:
                    base = callee.split(".")[0]
                    if base not in builtins:
                        calls.append((caller, callee, line))

        elif track_jsx and node.type in _JSX_OPEN_TYPES:
            # <MyComponent /> is a "call" to MyComponent
            name_node = node.children[0] if node.children else None
            if name_node:
                tag = _node_text(name_node, source_bytes)
                # Only track PascalCase tags (user components, not <div>, <span>)
                if tag and tag[0].isupper():
                    line = node.start_point[0] + 1
                    caller = _owning_symbol(line)
                    if caller:
                        calls.append((caller, tag, line))

        for child in node.children:
            _walk_calls(child)

    _walk_calls(tree.root_node)
    return calls


# ---------------------------------------------------------------------------
# Import resolution
# ---------------------------------------------------------------------------

def _build_import_map(code_map: CodeMap) -> dict[str, dict[str, str]]:
    """Build a mapping: file_path -> {imported_name: resolved_qualified_name}.

    Uses import statements + known symbols to resolve short names to qualified names.
    Works for both Python and JS/TS imports.
    """
    all_symbols: dict[str, list[str]] = defaultdict(list)
    for f in code_map.files:
        for sym in f.all_public_symbols:
            all_symbols[sym.name].append(sym.qualified_name)

    file_imports: dict[str, dict[str, str]] = {}
    for f in code_map.files:
        mapping: dict[str, str] = {}
        for imp in f.imports:
            # Normalize JS module paths to file paths for matching
            module_hint = imp.module.replace(".", "/")
            # Strip leading ./ or ../ for matching
            module_hint_clean = module_hint.lstrip("./")

            for name in imp.names:
                candidates = all_symbols.get(name, [])
                if len(candidates) == 1:
                    mapping[name] = candidates[0]
                elif candidates:
                    for c in candidates:
                        for cf in code_map.files:
                            if any(s.qualified_name == c for s in cf.all_public_symbols):
                                fp = cf.file_path
                                # Match Python-style or JS-style module paths
                                if module_hint in fp or module_hint_clean in fp:
                                    mapping[name] = c
                                    break
                        if name in mapping:
                            break
                    if name not in mapping:
                        mapping[name] = candidates[0]
        file_imports[f.file_path] = mapping
    return file_imports


def _resolve_callee(
    callee_raw: str,
    caller_file: str,
    import_map: dict[str, dict[str, str]],
    all_qnames: set[str],
) -> str | None:
    """Try to resolve a raw callee name to a qualified name."""
    if callee_raw in all_qnames:
        return callee_raw

    file_map = import_map.get(caller_file, {})
    parts = callee_raw.split(".")
    base = parts[0]
    if base in file_map:
        resolved = file_map[base]
        if len(parts) > 1:
            resolved = resolved + "." + ".".join(parts[1:])
        if resolved in all_qnames:
            return resolved
        if file_map[base] in all_qnames:
            return file_map[base]

    for qn in all_qnames:
        if qn.endswith("." + callee_raw) or qn == callee_raw:
            return qn

    return None


# ---------------------------------------------------------------------------
# pycg-rs integration (optional fast path — Python only)
# ---------------------------------------------------------------------------

def _try_pycg_rs(root_path: str) -> list[CallEdge] | None:
    """Try to use pycg-rs CLI for fast call graph extraction. Returns None if unavailable."""
    pycg = shutil.which("pycg")
    if not pycg:
        return None

    try:
        result = subprocess.run(
            [pycg, "analyze", root_path, "--format", "json"],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode != 0:
            logger.debug("pycg-rs failed: %s", result.stderr[:200])
            return None

        data = json.loads(result.stdout)
        edges: list[CallEdge] = []
        for caller, callees in data.items():
            for callee in callees:
                edges.append(CallEdge(caller=caller, callee=callee))
        return edges
    except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError):
        return None


# ---------------------------------------------------------------------------
# Reachability BFS
# ---------------------------------------------------------------------------

def _compute_reachability(
    edges: list[CallEdge],
    entry_points: list[str],
    all_symbols: set[str],
) -> tuple[set[str], set[str]]:
    """BFS from entry points through call edges. Returns (reachable, unreachable)."""
    adjacency: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        adjacency[edge.caller].add(edge.callee)

    visited: set[str] = set()
    queue: deque[str] = deque(entry_points)
    for ep in entry_points:
        visited.add(ep)

    while queue:
        current = queue.popleft()
        for neighbor in adjacency.get(current, set()):
            if neighbor not in visited and neighbor in all_symbols:
                visited.add(neighbor)
                queue.append(neighbor)

    unreachable = all_symbols - visited
    return visited, unreachable


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_call_graph(code_map: CodeMap) -> CallGraph:
    """Build a full call graph from the parsed CodeMap.

    Multi-language: works for Python, JS/TS/TSX, Go, Rust, Java.
    """
    all_qnames: set[str] = set()
    for f in code_map.files:
        for sym in f.all_public_symbols:
            all_qnames.add(sym.qualified_name)

    # Detect per-language entry points
    entry_points = _detect_entry_points(code_map)

    # For Python-only codebases, try pycg-rs fast path
    languages = {f.language for f in code_map.files}
    pycg_edges = None
    if languages == {"python"}:
        pycg_edges = _try_pycg_rs(code_map.root_path)

    if pycg_edges is not None:
        logger.info("Using pycg-rs call graph (%d edges)", len(pycg_edges))
        edges = pycg_edges
    else:
        logger.info("Building call graph from tree-sitter ASTs (%s)", ", ".join(sorted(languages)))
        import_map = _build_import_map(code_map)
        edges: list[CallEdge] = []

        for f in code_map.files:
            raw_calls = _extract_calls_from_source(f)
            for caller, callee_raw, line in raw_calls:
                resolved = _resolve_callee(callee_raw, f.file_path, import_map, all_qnames)
                if resolved and resolved != caller:
                    edges.append(CallEdge(
                        caller=caller,
                        callee=resolved,
                        file_path=f.file_path,
                        line=line,
                    ))

    fan_in: dict[str, int] = defaultdict(int)
    fan_out: dict[str, int] = defaultdict(int)
    for edge in edges:
        fan_in[edge.callee] += 1
        fan_out[edge.caller] += 1

    reachable, unreachable = _compute_reachability(edges, entry_points, all_qnames)

    return CallGraph(
        edges=edges,
        entry_points=entry_points,
        reachable=sorted(reachable),
        unreachable=sorted(unreachable),
        fan_in=dict(fan_in),
        fan_out=dict(fan_out),
        all_symbols=sorted(all_qnames),
    )
