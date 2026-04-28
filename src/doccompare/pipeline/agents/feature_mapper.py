"""Feature Mapper Agent: identifies high-level features from code structure.

Clusters related symbols into features using directory structure, call graph
connectivity, and naming patterns. Then uses the LLM (or heuristics) to name
features and check whether existing documentation covers them.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict

from doccompare.knowledge.vector_store import VectorStore
from doccompare.llm import llm_call
from doccompare.models.call_graph import CallGraph
from doccompare.models.code_map import CodeMap
from doccompare.models.doc_map import DocMap
from doccompare.models.reports import (
    CodeAnalysisReport,
    Feature,
    FeatureMapReport,
    LLMFeatureMap,
    SymbolImportance,
)

logger = logging.getLogger(__name__)

_MIN_FEATURE_SYMBOLS = 2
_MAX_FEATURES_FOR_LLM = 25

_STOP_DIRS = {"node_modules", "__pycache__", ".git", "vendor", "dist", "build"}
_LABEL_PATTERNS = {
    "auth": "Authentication",
    "login": "Authentication",
    "signup": "User Registration",
    "register": "User Registration",
    "user": "User Management",
    "payment": "Payment Processing",
    "billing": "Billing",
    "cart": "Shopping Cart",
    "checkout": "Checkout",
    "admin": "Admin Dashboard",
    "dashboard": "Dashboard",
    "api": "API Layer",
    "middleware": "Middleware",
    "config": "Configuration",
    "setting": "Settings",
    "notification": "Notifications",
    "email": "Email",
    "upload": "File Upload",
    "search": "Search",
    "cache": "Caching",
    "database": "Database Layer",
    "migration": "Database Migrations",
    "test": "Testing",
    "util": "Utilities",
    "helper": "Utilities",
    "route": "Routing",
    "model": "Data Models",
    "schema": "Data Schemas",
    "component": "UI Components",
    "hook": "React Hooks",
    "page": "Pages / Views",
    "layout": "Layout",
    "nav": "Navigation",
    "form": "Forms",
}


def _build_adjacency(call_graph: CallGraph) -> dict[str, set[str]]:
    """Build an undirected adjacency map from call edges."""
    adj: dict[str, set[str]] = defaultdict(set)
    for edge in call_graph.edges:
        adj[edge.caller].add(edge.callee)
        adj[edge.callee].add(edge.caller)
    return adj


def _trace_entry_point(
    entry: str, call_graph: CallGraph,
) -> set[str]:
    """BFS from an entry point through call edges to find its transitive callees."""
    fwd: dict[str, set[str]] = defaultdict(set)
    for edge in call_graph.edges:
        fwd[edge.caller].add(edge.callee)

    visited: set[str] = set()
    queue = [entry]
    while queue:
        node = queue.pop(0)
        if node in visited:
            continue
        visited.add(node)
        for callee in fwd.get(node, set()):
            if callee not in visited:
                queue.append(callee)
    return visited


def _dir_group_key(file_path: str) -> str:
    """Get a grouping key from a file path (first 2 meaningful directory parts)."""
    parts = [p for p in file_path.split("/") if p not in _STOP_DIRS]
    if len(parts) >= 3:
        return "/".join(parts[:2])
    elif len(parts) >= 2:
        return parts[0]
    return "root"


def _guess_feature_name(key: str, symbols: list[str]) -> str:
    """Try to assign a human-readable feature name from directory/symbol patterns."""
    key_lower = key.lower()
    for pattern, label in _LABEL_PATTERNS.items():
        if pattern in key_lower:
            return label

    all_names = " ".join(symbols).lower()
    for pattern, label in _LABEL_PATTERNS.items():
        if pattern in all_names:
            return label

    cleaned = key.replace("/", " ").replace("_", " ").replace("-", " ").strip()
    return cleaned.title() if cleaned else "Miscellaneous"


def _cluster_features(
    code_map: CodeMap,
    code_report: CodeAnalysisReport,
    call_graph: CallGraph,
) -> list[dict]:
    """Identify candidate features using multiple clustering strategies.

    Returns a list of dicts with keys: name, symbols, files, entry_points.
    """
    sym_to_file: dict[str, str] = {}
    for f in code_map.files:
        for sym in f.all_public_symbols:
            sym_to_file[sym.qualified_name] = f.file_path

    cls_lookup = {c.qualified_name: c for c in code_report.classifications}
    non_trivial = {
        qn for qn, c in cls_lookup.items()
        if c.importance not in (SymbolImportance.TEST, SymbolImportance.DEAD_CODE)
    }

    # Strategy 1: Group by directory
    dir_groups: dict[str, set[str]] = defaultdict(set)
    for qn, fp in sym_to_file.items():
        if qn in non_trivial:
            dir_groups[_dir_group_key(fp)].add(qn)

    # Strategy 2: Entry point traces (each entry point + its callees = workflow)
    entry_traces: list[tuple[str, set[str]]] = []
    for ep in call_graph.entry_points:
        if ep in non_trivial:
            trace = _trace_entry_point(ep, call_graph) & non_trivial
            if len(trace) >= _MIN_FEATURE_SYMBOLS:
                entry_traces.append((ep, trace))

    # Merge overlapping entry point traces
    merged_traces: list[set[str]] = []
    for _, trace in sorted(entry_traces, key=lambda x: -len(x[1])):
        merged = False
        for existing in merged_traces:
            overlap = len(trace & existing) / max(len(trace), 1)
            if overlap > 0.5:
                existing |= trace
                merged = True
                break
        if not merged:
            merged_traces.append(set(trace))

    # Combine: prefer entry-point traces (they capture actual workflows),
    # fall back to directory groups for symbols not in any trace
    traced_symbols: set[str] = set()
    for trace in merged_traces:
        traced_symbols |= trace

    candidates: list[dict] = []

    for trace in merged_traces:
        if len(trace) < _MIN_FEATURE_SYMBOLS:
            continue
        files = sorted({sym_to_file[s] for s in trace if s in sym_to_file})
        eps = [s for s in trace if s in set(call_graph.entry_points)]
        dir_key = _dir_group_key(files[0]) if files else "misc"
        candidates.append({
            "name": _guess_feature_name(dir_key, list(trace)),
            "symbols": sorted(trace),
            "files": files,
            "entry_points": eps,
            "source": "call_graph",
        })

    # Add directory groups for any remaining symbols
    for dir_key, syms in dir_groups.items():
        remaining = syms - traced_symbols
        if len(remaining) < _MIN_FEATURE_SYMBOLS:
            continue
        files = sorted({sym_to_file[s] for s in remaining if s in sym_to_file})
        eps = [s for s in remaining if s in set(call_graph.entry_points)]
        candidates.append({
            "name": _guess_feature_name(dir_key, list(remaining)),
            "symbols": sorted(remaining),
            "files": files,
            "entry_points": eps,
            "source": "directory",
        })

    # Deduplicate features with the same name by merging
    by_name: dict[str, dict] = {}
    for c in candidates:
        name = c["name"]
        if name in by_name:
            existing = by_name[name]
            existing["symbols"] = sorted(set(existing["symbols"]) | set(c["symbols"]))
            existing["files"] = sorted(set(existing["files"]) | set(c["files"]))
            existing["entry_points"] = sorted(set(existing["entry_points"]) | set(c["entry_points"]))
        else:
            by_name[name] = c

    return sorted(by_name.values(), key=lambda x: -len(x["symbols"]))


def _build_prompt(
    candidates: list[dict],
    doc_matches: dict[str, list[dict]],
    architecture_summary: str,
) -> str:
    lines: list[str] = []
    lines.append("You are a software architect identifying the high-level features in a codebase.")
    lines.append("Below are candidate feature clusters derived from code structure and call graphs.")
    lines.append("Your job is to:")
    lines.append("1. Refine feature names to be clear and user-facing")
    lines.append("2. Write a concise description of what each feature does")
    lines.append("3. Determine if existing docs cover each feature adequately")
    lines.append("4. Describe what's missing from docs for undocumented features\n")

    if architecture_summary:
        lines.append(f"**Architecture context**: {architecture_summary[:300]}\n")

    lines.append(f"## Candidate Features ({len(candidates)} found)\n")

    for i, c in enumerate(candidates[:_MAX_FEATURES_FOR_LLM], 1):
        lines.append(f"### {i}. {c['name']}")
        lines.append(f"- **Symbols** ({len(c['symbols'])}): {', '.join(c['symbols'][:10])}")
        if len(c["symbols"]) > 10:
            lines.append(f"  ... and {len(c['symbols']) - 10} more")
        lines.append(f"- **Files**: {', '.join(c['files'][:5])}")
        if c["entry_points"]:
            lines.append(f"- **Entry points**: {', '.join(c['entry_points'][:5])}")

        feature_key = c["name"]
        docs = doc_matches.get(feature_key, [])
        if docs:
            doc_names = [d.get("header_path", d.get("document", "?"))[:60] for d in docs[:3]]
            lines.append(f"- **Matching docs**: {'; '.join(doc_names)}")
        else:
            lines.append("- **Matching docs**: NONE FOUND")
        lines.append("")

    lines.append("## Output\n")
    lines.append("For each feature, provide: name, description, has_documentation, doc_gap.")
    lines.append("Also write a feature_summary describing the overall feature landscape.")
    return "\n".join(lines)


async def run_feature_mapper(
    code_map: CodeMap,
    code_report: CodeAnalysisReport,
    doc_map: DocMap,
    call_graph: CallGraph,
    vector_store: VectorStore,
) -> FeatureMapReport:
    """Run the Feature Mapper agent. Returns a FeatureMapReport."""
    from rich.console import Console
    c = Console(stderr=True)

    c.print("  [dim]Clustering symbols into features...[/dim]")
    candidates = _cluster_features(code_map, code_report, call_graph)
    c.print(f"  Found {len(candidates)} candidate features")

    if not candidates:
        return FeatureMapReport(feature_summary="No features detected")

    # Check documentation coverage via vector search
    doc_matches: dict[str, list[dict]] = {}
    for cand in candidates[:_MAX_FEATURES_FOR_LLM]:
        query = f"{cand['name']} {' '.join(cand['entry_points'][:3])}"
        results = vector_store.find_related_docs(query, n_results=3)
        good = [r for r in results if r.get("distance", 1.0) < 0.65]
        doc_matches[cand["name"]] = good

    prompt = _build_prompt(candidates, doc_matches, code_report.architecture_summary)
    token_est = len(prompt) // 4
    c.print(f"  [dim]Prompt: ~{token_est} tokens[/dim]")

    try:
        result = await llm_call(
            response_model=LLMFeatureMap,
            messages=[{"role": "user", "content": prompt}],
        )

        # Enrich LLM features with symbol/file data from candidates
        cand_lookup = {cand["name"]: cand for cand in candidates}
        for feature in result.features:
            matched_cand = cand_lookup.get(feature.name)
            if not matched_cand:
                for cand in candidates:
                    if _names_overlap(feature.name, cand["name"]):
                        matched_cand = cand
                        break
            if matched_cand:
                if not feature.key_symbols:
                    feature.key_symbols = matched_cand["symbols"][:15]
                if not feature.files:
                    feature.files = matched_cand["files"]
                if not feature.entry_points:
                    feature.entry_points = matched_cand["entry_points"]
                docs = doc_matches.get(matched_cand["name"], [])
                if docs:
                    feature.doc_sections = [
                        d.get("header_path", "")[:80] for d in docs[:3]
                    ]

        undocumented = [f for f in result.features if not f.has_documentation]

        return FeatureMapReport(
            features=result.features,
            undocumented_features=undocumented,
            feature_summary=result.feature_summary,
        )
    except Exception as e:
        c.print(f"  [bold red]Feature Mapper LLM error:[/bold red] {e}")
        c.print("  [dim]Falling back to heuristic feature mapping[/dim]")
        return heuristic_feature_map(candidates, doc_matches)


def _names_overlap(a: str, b: str) -> bool:
    """Fuzzy check if two feature names refer to the same concept."""
    a_words = set(re.findall(r'\w+', a.lower()))
    b_words = set(re.findall(r'\w+', b.lower()))
    if not a_words or not b_words:
        return False
    overlap = len(a_words & b_words) / min(len(a_words), len(b_words))
    return overlap >= 0.5


def heuristic_feature_map(
    candidates: list[dict],
    doc_matches: dict[str, list[dict]],
) -> FeatureMapReport:
    """Build a feature map using clustering data only (no LLM)."""
    features: list[Feature] = []
    for cand in candidates:
        docs = doc_matches.get(cand["name"], [])
        has_docs = len(docs) > 0
        features.append(Feature(
            name=cand["name"],
            description=f"Feature spanning {len(cand['files'])} files with {len(cand['symbols'])} symbols",
            key_symbols=cand["symbols"][:15],
            files=cand["files"],
            entry_points=cand["entry_points"],
            has_documentation=has_docs,
            doc_sections=[d.get("header_path", "")[:80] for d in docs[:3]],
            doc_gap="" if has_docs else f"No documentation found for the {cand['name']} feature",
        ))

    undocumented = [f for f in features if not f.has_documentation]

    return FeatureMapReport(
        features=features,
        undocumented_features=undocumented,
        feature_summary=f"Heuristic: {len(features)} features, {len(undocumented)} undocumented",
    )
