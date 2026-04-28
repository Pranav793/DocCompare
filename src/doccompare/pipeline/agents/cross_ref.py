"""Cross-Reference Agent: maps code to docs semantically and finds gaps.

Consumes the Code Architect and Doc Analyst reports, uses vector DB
for semantic matching, and produces a prioritized list of gaps.
Now also incorporates feature-level gaps from the Feature Mapper.
"""

from __future__ import annotations

import logging

from doccompare.knowledge.vector_store import VectorStore
from doccompare.llm import llm_call
from doccompare.models.reports import (
    CodeAnalysisReport,
    CoverageMapping,
    CrossRefReport,
    DeprecationNotice,
    DocAnalysisReport,
    DocQuality,
    FeatureMapReport,
    LLMCrossRef,
    SymbolImportance,
)

logger = logging.getLogger(__name__)


def _build_prompt(
    code_report: CodeAnalysisReport,
    doc_report: DocAnalysisReport,
    vector_matches: dict[str, list[dict]],
    feature_map: FeatureMapReport | None = None,
) -> str:
    lines: list[str] = []
    lines.append("You are a cross-reference analyst mapping code symbols to documentation.")
    lines.append("You have code analysis, doc quality reports, and feature-level analysis.")
    lines.append("Find documentation gaps at both the symbol level AND feature level.\n")

    # Code summary
    critical = [c for c in code_report.classifications if c.importance == SymbolImportance.CRITICAL]
    important = [c for c in code_report.classifications if c.importance == SymbolImportance.IMPORTANT]
    dead = [c for c in code_report.classifications if c.importance in (SymbolImportance.DEAD_CODE, SymbolImportance.DEPRECATED)]

    lines.append("## Code Analysis Summary\n")
    lines.append(f"- Critical symbols: {len(critical)}")
    lines.append(f"- Important symbols: {len(important)}")
    lines.append(f"- Dead/deprecated symbols: {len(dead)}")
    lines.append(f"- Architecture: {code_report.architecture_summary[:300]}\n")

    # Feature-level gaps (high-level, most impactful)
    if feature_map and feature_map.features:
        undoc = feature_map.undocumented_features
        lines.append(f"## Features ({len(feature_map.features)} total, {len(undoc)} undocumented)\n")
        for f in feature_map.features[:20]:
            status = "UNDOCUMENTED" if not f.has_documentation else "documented"
            lines.append(f"- **{f.name}** [{status}] — {len(f.key_symbols)} symbols, {len(f.files)} files")
            if f.doc_gap:
                lines.append(f"  Gap: {f.doc_gap[:100]}")
        lines.append("")

    # Critical: show all but cap at 30
    lines.append("## Critical Symbols (MUST document)\n")
    for cls in critical[:30]:
        matches = vector_matches.get(cls.qualified_name, [])
        has = "covered" if matches else "**UNDOCUMENTED**"
        lines.append(f"- `{cls.qualified_name}` — {has}")
    if len(critical) > 30:
        lines.append(f"- ... and {len(critical) - 30} more critical symbols")
    lines.append("")

    # Important: compact, cap at 20
    undoc_important = [c for c in important if not vector_matches.get(c.qualified_name)]
    doc_important = [c for c in important if vector_matches.get(c.qualified_name)]
    lines.append(f"## Important Symbols ({len(doc_important)} documented, {len(undoc_important)} undocumented)\n")
    for cls in undoc_important[:20]:
        lines.append(f"- `{cls.qualified_name}` ({cls.kind}) — **UNDOCUMENTED**")
    if len(undoc_important) > 20:
        lines.append(f"- ... and {len(undoc_important) - 20} more undocumented")
    lines.append("")

    # Dead code: compact
    dead_doc_sections = [
        a for a in doc_report.assessments
        if a.quality == DocQuality.DOCUMENTS_DEAD_CODE
    ]
    if dead_doc_sections or dead:
        lines.append(f"## Dead Code ({len(dead)} symbols)\n")
        for cls in dead[:10]:
            lines.append(f"- `{cls.qualified_name}`")
        if len(dead) > 10:
            lines.append(f"- ... and {len(dead) - 10} more")
        if dead_doc_sections:
            lines.append("\n**Docs covering dead code:**")
            for a in dead_doc_sections[:10]:
                lines.append(f"- {a.file_path}: {a.header_path}")
        lines.append("")

    # Stale docs: compact
    stale_docs = [a for a in doc_report.assessments if a.quality in (DocQuality.STALE, DocQuality.THIN)]
    if stale_docs:
        lines.append(f"## Stale/Thin Docs ({len(stale_docs)} sections)\n")
        for a in stale_docs[:10]:
            lines.append(f"- {a.file_path}: {a.header_path} [{a.quality.value}]")
        if len(stale_docs) > 10:
            lines.append(f"- ... and {len(stale_docs) - 10} more")
        lines.append("")

    lines.append("## Task\n")
    lines.append("1. For critical + undocumented important symbols, produce a coverage_map")
    lines.append("2. For docs covering dead code, produce deprecation_notices")
    lines.append("3. IMPORTANT: also include undocumented FEATURES as high-priority gaps")
    lines.append("   (use the feature name as qualified_name with importance=critical)")
    lines.append("4. Write a coverage_summary mentioning both symbol and feature coverage")
    return "\n".join(lines)


async def run_cross_reference(
    code_report: CodeAnalysisReport,
    doc_report: DocAnalysisReport,
    vector_store: VectorStore,
    feature_map: FeatureMapReport | None = None,
) -> CrossRefReport:
    """Run the Cross-Reference agent. Returns a CrossRefReport."""
    from rich.console import Console
    c = Console(stderr=True)

    c.print("  [dim]Matching code symbols to documentation via vector search...[/dim]")

    important_symbols = [
        cls for cls in code_report.classifications
        if cls.importance in (SymbolImportance.CRITICAL, SymbolImportance.IMPORTANT)
    ]

    vector_matches: dict[str, list[dict]] = {}
    for cls in important_symbols:
        matches = vector_store.find_docs_for_symbol(cls.qualified_name, n_results=3)
        if matches and matches[0].get("distance", 1.0) < 0.7:
            vector_matches[cls.qualified_name] = matches
        else:
            vector_matches[cls.qualified_name] = []

    prompt = _build_prompt(code_report, doc_report, vector_matches, feature_map)
    token_est = len(prompt) // 4
    c.print(f"  [dim]Prompt: ~{token_est} tokens[/dim]")

    try:
        result = await llm_call(
            response_model=LLMCrossRef,
            messages=[{"role": "user", "content": prompt}],
        )

        priority_gaps = sorted(
            [m for m in result.coverage_map if not m.has_documentation],
            key=lambda m: (
                0 if m.importance == SymbolImportance.CRITICAL else
                1 if m.importance == SymbolImportance.IMPORTANT else 2
            ),
        )

        return CrossRefReport(
            coverage_map=result.coverage_map,
            deprecation_notices=result.deprecation_notices,
            priority_gaps=priority_gaps,
            coverage_summary=result.coverage_summary,
        )
    except Exception as e:
        c.print(f"  [bold red]Cross-Reference LLM error:[/bold red] {e}")
        c.print("  [dim]Falling back to heuristic cross-referencing[/dim]")
        return _heuristic_cross_ref(code_report, doc_report, vector_matches, feature_map)


def _heuristic_cross_ref(
    code_report: CodeAnalysisReport,
    doc_report: DocAnalysisReport,
    vector_matches: dict[str, list[dict]],
    feature_map: FeatureMapReport | None = None,
) -> CrossRefReport:
    """Fallback: produce cross-ref using vector similarity only (no LLM)."""
    coverage: list[CoverageMapping] = []
    deprecations: list[DeprecationNotice] = []

    for cls in code_report.classifications:
        if cls.importance in (SymbolImportance.TEST, SymbolImportance.DEAD_CODE):
            continue
        has_docs = bool(vector_matches.get(cls.qualified_name))
        coverage.append(CoverageMapping(
            qualified_name=cls.qualified_name,
            importance=cls.importance,
            has_documentation=has_docs,
            gap_description="" if has_docs else f"No documentation found for {cls.qualified_name}",
        ))

    # Add undocumented features as critical gaps
    if feature_map:
        for feature in feature_map.undocumented_features:
            coverage.append(CoverageMapping(
                qualified_name=f"[Feature] {feature.name}",
                importance=SymbolImportance.CRITICAL,
                has_documentation=False,
                gap_description=feature.doc_gap or f"No documentation for the '{feature.name}' feature",
            ))

    for a in doc_report.assessments:
        if a.covers_deprecated:
            deprecations.append(DeprecationNotice(
                doc_section=a.header_path,
                doc_file=a.file_path,
                related_symbols=a.referenced_symbols,
                suggestion="Update or remove: this section documents deprecated/dead code",
            ))

    gaps = [m for m in coverage if not m.has_documentation]
    gaps.sort(key=lambda m: 0 if m.importance == SymbolImportance.CRITICAL else 1)

    feature_note = ""
    if feature_map:
        feature_note = (
            f" {len(feature_map.features)} features identified, "
            f"{len(feature_map.undocumented_features)} undocumented."
        )

    return CrossRefReport(
        coverage_map=coverage,
        deprecation_notices=deprecations,
        priority_gaps=gaps,
        coverage_summary=f"Heuristic cross-reference based on vector similarity.{feature_note}",
    )
