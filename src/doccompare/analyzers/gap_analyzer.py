"""Gap analyzer: finds undocumented or under-documented code symbols."""

from __future__ import annotations

import asyncio
import logging

from doccompare.config import settings
from doccompare.llm import llm_call, print_llm_config
from doccompare.models.analysis import (
    CoverageStatus,
    GapReport,
    LLMGapAnalysis,
    Severity,
    SymbolGap,
)
from doccompare.models.code_map import CodeMap, Symbol
from doccompare.models.doc_map import DocMap

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Heuristic (pre-LLM) pass
# ---------------------------------------------------------------------------

def _heuristic_coverage(
    symbols: list[Symbol],
    documented_names: set[str],
) -> dict[str, CoverageStatus]:
    """Quick string-matching pass to bucket symbols as documented/undocumented."""
    result: dict[str, CoverageStatus] = {}
    for sym in symbols:
        name_variants = {
            sym.name,
            sym.name.lower(),
            sym.qualified_name,
            sym.qualified_name.lower(),
        }
        if name_variants & {n.lower() for n in documented_names}:
            result[sym.qualified_name] = CoverageStatus.DOCUMENTED
        else:
            result[sym.qualified_name] = CoverageStatus.UNDOCUMENTED
    return result


# ---------------------------------------------------------------------------
# LLM semantic pass
# ---------------------------------------------------------------------------

def _build_prompt(code_map: CodeMap, doc_map: DocMap) -> str:
    """Build the gap-analysis prompt from parsed code and doc structures."""
    lines: list[str] = []
    lines.append("You are a documentation quality analyst.")
    lines.append("Below is the public API surface of a codebase, followed by the existing documentation.")
    lines.append("Analyze each public symbol and determine its documentation coverage.\n")

    lines.append("## Source Code Symbols\n")
    for f in code_map.files:
        lines.append(f"### File: {f.file_path}\n")
        if f.skeleton:
            lines.append("```")
            lines.append(f.skeleton)
            lines.append("```\n")

    lines.append("## Existing Documentation\n")
    for f in doc_map.files:
        lines.append(f"### Doc file: {f.file_path}\n")
        for section in f.sections:
            header = " > ".join(section.header_path) if section.header_path else "(root)"
            lines.append(f"**{header}**")
            lines.append(section.content[:1500])
            lines.append("")

    lines.append(
        "\n## Task\n"
        "For every public symbol in the source code, assess:\n"
        "1. Is it documented, undocumented, or partially documented?\n"
        "2. How severe is the gap (high/medium/low)?\n"
        "   - high = public-facing function/class with zero documentation\n"
        "   - medium = documented but missing parameters, return values, or edge cases\n"
        "   - low = internal helper or trivial symbol\n"
        "3. Provide specific suggestions for improvement.\n"
        "4. Write an overall_summary of documentation quality.\n"
    )
    return "\n".join(lines)


async def _llm_gap_analysis(
    code_map: CodeMap,
    doc_map: DocMap,
) -> LLMGapAnalysis:
    """Call the LLM for semantic gap analysis."""
    prompt = _build_prompt(code_map, doc_map)
    token_estimate = len(prompt) // 4
    logger.debug("Gap analysis prompt: ~%d tokens", token_estimate)
    return await llm_call(
        response_model=LLMGapAnalysis,
        messages=[{"role": "user", "content": prompt}],
    )


def _merge_results(
    symbols: list[Symbol],
    heuristic: dict[str, CoverageStatus],
    llm_result: LLMGapAnalysis | None,
    doc_map: DocMap,
) -> GapReport:
    """Merge heuristic and LLM results into a single GapReport."""
    llm_lookup: dict[str, tuple[CoverageStatus, Severity, str, list[str]]] = {}
    if llm_result:
        for item in llm_result.items:
            llm_lookup[item.qualified_name] = (
                item.coverage,
                item.severity,
                item.explanation,
                item.suggestions,
            )

    all_doc_symbols = doc_map.all_referenced_symbols
    gaps: list[SymbolGap] = []

    for sym in symbols:
        qn = sym.qualified_name
        if qn in llm_lookup:
            coverage, severity, explanation, suggestions = llm_lookup[qn]
        else:
            coverage = heuristic.get(qn, CoverageStatus.UNDOCUMENTED)
            severity = (
                Severity.LOW if not sym.is_public
                else Severity.HIGH if coverage == CoverageStatus.UNDOCUMENTED
                else Severity.MEDIUM
            )
            explanation = (
                "No documentation found for this symbol"
                if coverage == CoverageStatus.UNDOCUMENTED
                else "Symbol appears in docs"
            )
            suggestions = []

        matching_sections = [
            " > ".join(s.header_path)
            for s in doc_map.all_sections
            if sym.name in s.referenced_symbols or qn in s.referenced_symbols
        ]

        gaps.append(SymbolGap(
            symbol_name=sym.name,
            qualified_name=qn,
            kind=sym.kind.value,
            coverage=coverage,
            severity=severity,
            summary=explanation,
            matching_doc_sections=matching_sections,
            suggestions=suggestions,
        ))

    documented = sum(1 for g in gaps if g.coverage == CoverageStatus.DOCUMENTED)
    undocumented = sum(1 for g in gaps if g.coverage == CoverageStatus.UNDOCUMENTED)
    partial = sum(1 for g in gaps if g.coverage == CoverageStatus.PARTIALLY_DOCUMENTED)
    total = len(gaps)
    pct = (documented / total * 100) if total else 0.0

    return GapReport(
        total_public_symbols=total,
        documented_count=documented,
        undocumented_count=undocumented,
        partially_documented_count=partial,
        coverage_percentage=round(pct, 1),
        gaps=gaps,
        summary=llm_result.overall_summary if llm_result else (
            f"{documented}/{total} symbols documented ({pct:.0f}% coverage)"
        ),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def analyze_gaps(
    code_map: CodeMap,
    doc_map: DocMap,
    use_llm: bool = True,
) -> GapReport:
    """Run gap analysis comparing code against documentation.

    1. Heuristic pass: string-match symbol names against doc references.
    2. LLM pass (optional): semantic analysis of coverage quality.
    """
    public_symbols = code_map.all_public_symbols
    doc_symbol_names = doc_map.all_referenced_symbols

    heuristic = _heuristic_coverage(public_symbols, doc_symbol_names)

    llm_result: LLMGapAnalysis | None = None
    if use_llm:
        from rich.console import Console
        c = Console(stderr=True)
        print_llm_config()
        try:
            llm_result = await _llm_gap_analysis(code_map, doc_map)
        except Exception as e:
            c.print(f"\n  [bold red]LLM error:[/bold red] {e}")
            c.print("  [dim]Falling back to heuristic-only analysis[/dim]\n")

    return _merge_results(public_symbols, heuristic, llm_result, doc_map)


def analyze_gaps_sync(
    code_map: CodeMap,
    doc_map: DocMap,
    use_llm: bool = True,
) -> GapReport:
    """Synchronous wrapper around analyze_gaps."""
    return asyncio.run(analyze_gaps(code_map, doc_map, use_llm=use_llm))
