"""Build a structural digest of the codebase from the parsed CodeMap.

Computes:
  - Module dependency graph (which files import which)
  - Fan-in score per symbol (how many other files reference it)
  - Entry point detection (decorators like @app.route, @router.get, etc.)
  - Class hierarchy info (base classes, method counts)
  - File-level role classification (router, model, util, test, etc.)

The output is a compact text summary that gives an LLM enough structural
context to make intelligent prioritization decisions.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from doccompare.models.code_map import CodeMap, CodeFileMap, Symbol, SymbolKind


# Decorators that signal a symbol is an API entry point
_ENTRY_POINT_PATTERNS = [
    re.compile(r"@(app|router|api|bp|blueprint)\.(get|post|put|patch|delete|route|api_route|websocket)", re.I),
    re.compile(r"@(fastapi|flask|express|django)\."),
    re.compile(r"@(click\.command|typer\.command|app\.command)"),
    re.compile(r"@(celery_app|shared_task|task)\.(task)?"),
    re.compile(r"@(main|cli)"),
]

_TEST_PATTERNS = [
    re.compile(r"^test_"),
    re.compile(r"_test$"),
    re.compile(r"@pytest"),
]


@dataclass
class SymbolDigest:
    """Compact structural info about a single symbol."""
    qualified_name: str
    kind: str
    file_path: str
    is_entry_point: bool = False
    is_test: bool = False
    decorator_hints: list[str] = field(default_factory=list)
    child_count: int = 0
    fan_in: int = 0
    has_docstring: bool = False
    signature_preview: str = ""
    base_classes: str = ""


@dataclass
class FileDigest:
    """Compact structural info about a single file."""
    file_path: str
    role: str  # "router", "model", "util", "test", "service", "config", "other"
    symbol_count: int = 0
    imports_from: list[str] = field(default_factory=list)
    imported_by: list[str] = field(default_factory=list)
    public_symbols: list[str] = field(default_factory=list)


@dataclass
class CodebaseDigest:
    """Full structural digest of the codebase."""
    files: list[FileDigest]
    symbols: dict[str, SymbolDigest]
    entry_points: list[str]
    hub_symbols: list[str]  # highest fan-in
    file_tree: str
    total_symbols: int
    total_files: int


def _classify_file_role(file_path: str, file_map: CodeFileMap) -> str:
    """Guess the role of a file from its path and contents."""
    name = PurePosixPath(file_path).stem.lower()
    parts = file_path.lower()

    if "test" in name or "/tests/" in parts or "/test/" in parts:
        return "test"
    if any(k in name for k in ("route", "router", "endpoint", "view", "api")):
        return "router"
    if any(k in name for k in ("model", "schema", "entity", "dto")):
        return "model"
    if any(k in name for k in ("util", "helper", "common", "misc", "tools")):
        return "util"
    if any(k in name for k in ("config", "settings", "env")):
        return "config"
    if any(k in name for k in ("service", "manager", "handler", "controller")):
        return "service"
    if any(k in name for k in ("cli", "main", "app", "__main__")):
        return "entrypoint"

    for sym in file_map.symbols:
        for dec in sym.decorators:
            if any(p.search(dec) for p in _ENTRY_POINT_PATTERNS):
                return "router"
    return "other"


def _is_entry_point(sym: Symbol) -> bool:
    for dec in sym.decorators:
        if any(p.search(dec) for p in _ENTRY_POINT_PATTERNS):
            return True
    return False


def _is_test_symbol(sym: Symbol) -> bool:
    if any(p.search(sym.name) for p in _TEST_PATTERNS):
        return True
    for dec in sym.decorators:
        if "pytest" in dec or "test" in dec.lower():
            return True
    return False


def _extract_base_classes(sym: Symbol) -> str:
    """Try to pull base classes from the signature, e.g. 'class Foo(BaseModel)'."""
    if sym.kind != SymbolKind.CLASS:
        return ""
    match = re.search(r"\(([^)]+)\)", sym.signature)
    if match:
        return match.group(1).strip()
    return ""


def _normalize_module_path(module: str, file_path: str) -> str | None:
    """Try to resolve an import module name to a file path in the project.

    This is a heuristic -- converts dot-separated module names to path-like
    strings (e.g. 'doccompare.utils' -> 'doccompare/utils').
    """
    return module.replace(".", "/")


def build_digest(code_map: CodeMap) -> CodebaseDigest:
    """Build a structural digest from the parsed CodeMap."""
    file_digests: list[FileDigest] = []
    all_symbols: dict[str, SymbolDigest] = {}
    entry_points: list[str] = []

    # Track all exported symbol names per file for fan-in computation
    file_exports: dict[str, set[str]] = {}
    # Track import edges: file_path -> list of module paths it imports from
    import_graph: dict[str, list[str]] = defaultdict(list)

    for f in code_map.files:
        role = _classify_file_role(f.file_path, f)
        pub_syms: list[str] = []

        for sym in f.all_public_symbols:
            digest = SymbolDigest(
                qualified_name=sym.qualified_name,
                kind=sym.kind.value,
                file_path=f.file_path,
                is_entry_point=_is_entry_point(sym),
                is_test=_is_test_symbol(sym),
                decorator_hints=[d for d in sym.decorators if len(d) < 80],
                child_count=len(sym.children),
                has_docstring=bool(sym.docstring),
                signature_preview=sym.signature[:120] if sym.signature else "",
                base_classes=_extract_base_classes(sym),
            )
            all_symbols[sym.qualified_name] = digest
            pub_syms.append(sym.qualified_name)
            if digest.is_entry_point:
                entry_points.append(sym.qualified_name)

        file_exports[f.file_path] = {s.name for s in f.all_public_symbols}

        import_sources: list[str] = []
        for imp in f.imports:
            normalized = _normalize_module_path(imp.module, f.file_path)
            if normalized:
                import_sources.append(imp.module)
        import_graph[f.file_path] = import_sources

        file_digests.append(FileDigest(
            file_path=f.file_path,
            role=role,
            symbol_count=len(f.all_public_symbols),
            imports_from=import_sources,
            public_symbols=pub_syms,
        ))

    # Compute fan-in: for each file, check which symbols from other files
    # are referenced via imports
    name_to_qname: dict[str, list[str]] = defaultdict(list)
    for qn, sd in all_symbols.items():
        short_name = qn.split(".")[-1]
        name_to_qname[short_name].append(qn)

    for f in code_map.files:
        for imp in f.imports:
            for imported_name in imp.names:
                for qn in name_to_qname.get(imported_name, []):
                    if qn in all_symbols and all_symbols[qn].file_path != f.file_path:
                        all_symbols[qn].fan_in += 1

    # Compute imported_by edges
    file_path_lookup: dict[str, FileDigest] = {fd.file_path: fd for fd in file_digests}
    for fd in file_digests:
        for imp_module in fd.imports_from:
            norm = imp_module.replace(".", "/")
            for other_path in file_path_lookup:
                other_stem = other_path.rsplit(".", 1)[0]
                if other_stem.endswith(norm) or norm.endswith(other_stem):
                    if other_path != fd.file_path:
                        file_path_lookup[other_path].imported_by.append(fd.file_path)

    # Find hub symbols (highest fan-in, excluding tests)
    scored = [
        (sd.fan_in, sd.qualified_name)
        for sd in all_symbols.values()
        if not sd.is_test
    ]
    scored.sort(reverse=True)
    hub_symbols = [name for score, name in scored[:20] if score > 0]

    # Build file tree string
    tree_lines = []
    for fd in sorted(file_digests, key=lambda x: x.file_path):
        indent = "  " * (fd.file_path.count("/"))
        role_tag = f" [{fd.role}]" if fd.role != "other" else ""
        dep_count = len(fd.imported_by)
        dep_tag = f" (imported by {dep_count} files)" if dep_count > 0 else ""
        tree_lines.append(f"{indent}{fd.file_path}{role_tag}{dep_tag} — {fd.symbol_count} symbols")

    return CodebaseDigest(
        files=file_digests,
        symbols=all_symbols,
        entry_points=entry_points,
        hub_symbols=hub_symbols,
        file_tree="\n".join(tree_lines),
        total_symbols=len(all_symbols),
        total_files=len(file_digests),
    )


def render_digest_for_prompt(digest: CodebaseDigest) -> str:
    """Render the digest as a compact text block suitable for an LLM prompt."""
    lines: list[str] = []

    lines.append("## Codebase Structure\n")
    lines.append(f"**{digest.total_files} files, {digest.total_symbols} public symbols**\n")
    lines.append("### File Tree\n```")
    lines.append(digest.file_tree)
    lines.append("```\n")

    if digest.entry_points:
        lines.append("### API Entry Points (decorated routes/commands)\n")
        for ep in digest.entry_points:
            sd = digest.symbols[ep]
            decs = ", ".join(sd.decorator_hints[:2])
            lines.append(f"- `{ep}` — {decs}")
        lines.append("")

    if digest.hub_symbols:
        lines.append("### Most-Imported Symbols (high fan-in = widely used)\n")
        for hs in digest.hub_symbols:
            sd = digest.symbols[hs]
            lines.append(f"- `{hs}` ({sd.kind}, fan-in: {sd.fan_in}, file: {sd.file_path})")
        lines.append("")

    # File dependency summary
    files_with_deps = [
        fd for fd in digest.files
        if fd.imported_by and fd.role != "test"
    ]
    if files_with_deps:
        files_with_deps.sort(key=lambda x: len(x.imported_by), reverse=True)
        lines.append("### Key Modules (most depended on)\n")
        for fd in files_with_deps[:10]:
            lines.append(
                f"- `{fd.file_path}` [{fd.role}] — "
                f"imported by {len(fd.imported_by)} files, "
                f"{fd.symbol_count} symbols"
            )
        lines.append("")

    # Class hierarchy hints
    classes_with_bases = [
        sd for sd in digest.symbols.values()
        if sd.kind == "class" and sd.base_classes and not sd.is_test
    ]
    if classes_with_bases:
        lines.append("### Class Hierarchy\n")
        for sd in classes_with_bases[:15]:
            children_str = f", {sd.child_count} methods" if sd.child_count else ""
            lines.append(f"- `{sd.qualified_name}` extends `{sd.base_classes}`{children_str}")
        lines.append("")

    return "\n".join(lines)
