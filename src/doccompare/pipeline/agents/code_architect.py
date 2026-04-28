"""Code Architect Agent: analyzes codebase structure and classifies symbols.

Uses the call graph (reachability, fan-in, entry points) and vector DB
to give the LLM rich structural context for intelligent classification.

Strategy: pre-classify obvious symbols heuristically (tests, clear dead code,
obvious entry points), then send only ambiguous symbols to the LLM.
This keeps prompts small even for large codebases.
"""

from __future__ import annotations

import logging
import re

from doccompare.knowledge.vector_store import VectorStore
from doccompare.llm import llm_call
from doccompare.models.call_graph import CallGraph
from doccompare.models.code_map import CodeMap
from doccompare.models.reports import (
    CodeAnalysisReport,
    LLMSymbolClassification,
    SymbolClassification,
    SymbolImportance,
)

logger = logging.getLogger(__name__)

_TEST_RE = re.compile(r"^test_|_test$|^Test|\.test\.|\.spec\.|__tests__")
_REACT_COMPONENT_RE = re.compile(r"^[A-Z][a-zA-Z0-9]+$")
_HOOK_RE = re.compile(r"^use[A-Z]")

# Max symbols to send to the LLM for classification
_MAX_LLM_SYMBOLS = 80


def _detect_languages(code_map: CodeMap) -> set[str]:
    return {f.language for f in code_map.files}


def _pre_classify(
    code_map: CodeMap,
    call_graph: CallGraph,
) -> tuple[list[SymbolClassification], list[tuple[str, str, str, dict]]]:
    """Split symbols into confidently-classified and ambiguous.

    Returns (confident, ambiguous) where ambiguous items need LLM review.
    Each ambiguous entry is (qualified_name, file_path, kind, tags_dict).
    """
    reachable_set = set(call_graph.reachable)
    entry_set = set(call_graph.entry_points)

    confident: list[SymbolClassification] = []
    ambiguous: list[tuple[str, str, str, dict]] = []

    for f in code_map.files:
        is_test_file = bool(_TEST_RE.search(f.file_path))
        for sym in f.all_public_symbols:
            qn = sym.qualified_name
            fi = call_graph.fan_in.get(qn, 0)

            tags = {
                "is_entry": qn in entry_set,
                "is_reachable": qn in reachable_set,
                "fan_in": fi,
                "fan_out": call_graph.fan_out.get(qn, 0),
                "is_test": bool(_TEST_RE.search(sym.name)) or is_test_file,
                "is_component": bool(_REACT_COMPONENT_RE.match(sym.name)),
                "is_hook": bool(_HOOK_RE.match(sym.name)),
                "has_docstring": bool(sym.docstring),
            }

            cls = None

            # Confident: tests
            if tags["is_test"]:
                cls = SymbolClassification(
                    qualified_name=qn, importance=SymbolImportance.TEST,
                    reasoning="Test function" if not is_test_file else "In test file",
                    file_path=f.file_path, kind=sym.kind.value,
                    is_reachable=tags["is_reachable"], fan_in=fi,
                    is_entry_point=tags["is_entry"],
                )
            # Confident: entry point with high fan-out
            elif tags["is_entry"] and tags["fan_out"] >= 1:
                label = "Exported React component / page" if tags["is_component"] else "API entry point / route handler"
                cls = SymbolClassification(
                    qualified_name=qn, importance=SymbolImportance.CRITICAL,
                    reasoning=label,
                    file_path=f.file_path, kind=sym.kind.value,
                    is_reachable=True, fan_in=fi,
                    is_entry_point=True,
                )
            # Confident: unreachable AND zero fan-in AND zero fan-out
            elif not tags["is_reachable"] and fi == 0 and tags["fan_out"] == 0:
                cls = SymbolClassification(
                    qualified_name=qn, importance=SymbolImportance.DEAD_CODE,
                    reasoning="Isolated: no callers, no callees, not reachable from entry points",
                    file_path=f.file_path, kind=sym.kind.value,
                    is_reachable=False, fan_in=0,
                    is_entry_point=False,
                )
            # Confident: high fan-in hub
            elif fi >= 5 and tags["is_reachable"]:
                cls = SymbolClassification(
                    qualified_name=qn, importance=SymbolImportance.CRITICAL,
                    reasoning=f"Hub function: called by {fi} other symbols",
                    file_path=f.file_path, kind=sym.kind.value,
                    is_reachable=True, fan_in=fi,
                    is_entry_point=tags["is_entry"],
                )

            if cls:
                confident.append(cls)
            else:
                ambiguous.append((qn, f.file_path, sym.kind.value, tags))

    return confident, ambiguous


def _build_prompt(
    code_map: CodeMap,
    call_graph: CallGraph,
    ambiguous: list[tuple[str, str, str, dict]],
    confident_summary: dict[str, int],
) -> str:
    languages = _detect_languages(code_map)
    has_frontend = bool(languages & {"javascript", "typescript", "tsx"})

    lines: list[str] = []
    lines.append("You are a senior software architect. Classify the AMBIGUOUS symbols below.")
    lines.append("The obvious cases (tests, clear dead code, obvious entry points, hub functions)")
    lines.append("have already been classified. Focus on the uncertain ones.\n")

    lines.append(f"**Languages**: {', '.join(sorted(languages))}")
    lines.append(f"**Total symbols**: {len(call_graph.all_symbols)}")
    lines.append(f"**Already classified**: {sum(confident_summary.values())}")
    for label, count in sorted(confident_summary.items()):
        lines.append(f"  - {label}: {count}")
    lines.append(f"**Need your review**: {len(ambiguous)}\n")

    if has_frontend:
        lines.append("Frontend note: React components, hooks, and pages are in this codebase.\n")

    # Compact call graph summary (no full lists)
    lines.append("## Call Graph Context\n")
    lines.append(f"- Entry points: {len(call_graph.entry_points)}")
    lines.append(f"- Reachable: {len(call_graph.reachable)}")
    lines.append(f"- Unreachable: {len(call_graph.unreachable)}")
    lines.append(f"- Edges: {len(call_graph.edges)}")

    top_fan_in = sorted(call_graph.fan_in.items(), key=lambda x: -x[1])[:10]
    if top_fan_in:
        lines.append(f"\nTop called: {', '.join(f'`{n}`({c})' for n, c in top_fan_in)}")
    lines.append("")

    # Compact file summary
    lines.append("## Files\n")
    for f in code_map.files:
        count = len(f.all_public_symbols)
        lines.append(f"- `{f.file_path}` ({count} symbols)")
    lines.append("")

    # The symbols to classify
    lines.append("## Symbols to Classify\n")
    lines.append("Assign: critical / important / utility / deprecated / dead_code\n")
    lines.append("- `critical`: core API, page components, widely-used services")
    lines.append("- `important`: reachable + moderate fan-in, shared hooks, models")
    lines.append("- `utility`: low fan-in helpers, internal plumbing")
    lines.append("- `deprecated`/`dead_code`: unreachable but has *some* connections")
    lines.append("  (the fully isolated dead code was already classified)\n")

    for qn, fp, kind, tags in ambiguous:
        parts: list[str] = []
        if tags["is_entry"]:
            parts.append("ENTRY")
        if not tags["is_reachable"]:
            parts.append("UNREACHABLE")
        if tags["fan_in"] > 0:
            parts.append(f"in={tags['fan_in']}")
        if tags["fan_out"] > 0:
            parts.append(f"out={tags['fan_out']}")
        if tags["is_component"]:
            parts.append("COMPONENT")
        if tags["is_hook"]:
            parts.append("HOOK")
        tag = f" [{' '.join(parts)}]" if parts else ""
        lines.append(f"- `{qn}` ({kind}, {fp}){tag}")

    lines.append("\nAlso write a brief architecture_summary of the codebase.")
    return "\n".join(lines)


async def run_code_architect(
    code_map: CodeMap,
    call_graph: CallGraph,
    vector_store: VectorStore,
) -> CodeAnalysisReport:
    """Run the Code Architect agent. Returns a CodeAnalysisReport."""
    from rich.console import Console
    c = Console(stderr=True)

    c.print("  [dim]Pre-classifying obvious symbols...[/dim]")
    confident, ambiguous = _pre_classify(code_map, call_graph)

    confident_summary: dict[str, int] = {}
    for cls in confident:
        confident_summary[cls.importance.value] = confident_summary.get(cls.importance.value, 0) + 1
    c.print(
        f"  Pre-classified {len(confident)} symbols: "
        + ", ".join(f"{v} {k}" for k, v in sorted(confident_summary.items()))
    )
    c.print(f"  Sending {len(ambiguous)} ambiguous symbols to LLM")

    if not ambiguous:
        return CodeAnalysisReport(
            classifications=confident,
            architecture_summary="All symbols classified heuristically (no ambiguous cases)",
            total_symbols=len(call_graph.all_symbols),
            reachable_count=len(call_graph.reachable),
            unreachable_count=len(call_graph.unreachable),
        )

    # Cap ambiguous symbols sent to the LLM
    if len(ambiguous) > _MAX_LLM_SYMBOLS:
        c.print(f"  [dim]Capping to {_MAX_LLM_SYMBOLS} most interesting symbols[/dim]")
        # Prioritize: entry points first, then by fan_in, then reachable before unreachable
        ambiguous.sort(key=lambda x: (
            not x[3]["is_entry"],
            -x[3]["fan_in"],
            not x[3]["is_reachable"],
        ))
        overflow = ambiguous[_MAX_LLM_SYMBOLS:]
        ambiguous = ambiguous[:_MAX_LLM_SYMBOLS]
        # Classify overflow heuristically
        for qn, fp, kind, tags in overflow:
            if not tags["is_reachable"]:
                imp = SymbolImportance.DEAD_CODE
                reason = "Unreachable (overflow from LLM batch)"
            elif tags["fan_in"] >= 1:
                imp = SymbolImportance.IMPORTANT
                reason = f"Called by {tags['fan_in']} symbol(s)"
            else:
                imp = SymbolImportance.UTILITY
                reason = "Low fan-in utility"
            confident.append(SymbolClassification(
                qualified_name=qn, importance=imp, reasoning=reason,
                file_path=fp, kind=kind,
                is_reachable=tags["is_reachable"], fan_in=tags["fan_in"],
                is_entry_point=tags["is_entry"],
            ))

    prompt = _build_prompt(code_map, call_graph, ambiguous, confident_summary)
    token_est = len(prompt) // 4
    c.print(f"  [dim]Prompt: ~{token_est} tokens[/dim]")

    try:
        result = await llm_call(
            response_model=LLMSymbolClassification,
            messages=[{"role": "user", "content": prompt}],
        )

        reachable_set = set(call_graph.reachable)
        entry_set = set(call_graph.entry_points)

        for cls in result.classifications:
            cls.is_reachable = cls.qualified_name in reachable_set
            cls.fan_in = call_graph.fan_in.get(cls.qualified_name, 0)
            cls.is_entry_point = cls.qualified_name in entry_set

        all_classifications = confident + result.classifications

        return CodeAnalysisReport(
            classifications=all_classifications,
            architecture_summary=result.architecture_summary,
            entry_points_summary=f"{len(call_graph.entry_points)} entry points detected",
            dead_code_summary=f"{len(call_graph.unreachable)} unreachable symbols",
            total_symbols=len(call_graph.all_symbols),
            reachable_count=len(call_graph.reachable),
            unreachable_count=len(call_graph.unreachable),
        )
    except Exception as e:
        c.print(f"  [bold red]Code Architect LLM error:[/bold red] {e}")
        c.print("  [dim]Falling back to heuristic classification[/dim]")
        return _heuristic_fallback(confident, ambiguous, call_graph)


def _heuristic_fallback(
    confident: list[SymbolClassification],
    ambiguous: list[tuple[str, str, str, dict]],
    call_graph: CallGraph,
) -> CodeAnalysisReport:
    """Classify remaining ambiguous symbols heuristically when LLM fails."""
    for qn, fp, kind, tags in ambiguous:
        if tags["is_entry"]:
            imp = SymbolImportance.CRITICAL
            reason = "Entry point"
        elif not tags["is_reachable"]:
            imp = SymbolImportance.DEAD_CODE
            reason = "Not reachable from entry points"
        elif tags["fan_in"] >= 3:
            imp = SymbolImportance.CRITICAL
            reason = f"Hub: called by {tags['fan_in']} symbols"
        elif tags["fan_in"] >= 1:
            imp = SymbolImportance.IMPORTANT
            reason = f"Called by {tags['fan_in']} symbol(s)"
        else:
            imp = SymbolImportance.UTILITY
            reason = "Low fan-in utility"

        confident.append(SymbolClassification(
            qualified_name=qn, importance=imp, reasoning=reason,
            file_path=fp, kind=kind,
            is_reachable=tags["is_reachable"], fan_in=tags["fan_in"],
            is_entry_point=tags["is_entry"],
        ))

    return CodeAnalysisReport(
        classifications=confident,
        architecture_summary="Heuristic classification (LLM fallback)",
        total_symbols=len(call_graph.all_symbols),
        reachable_count=len(call_graph.reachable),
        unreachable_count=len(call_graph.unreachable),
    )
