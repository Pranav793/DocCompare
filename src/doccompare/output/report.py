"""Markdown report renderer for gap analysis, drift, and multi-agent reports."""

from __future__ import annotations

from doccompare.models.analysis import (
    CoverageStatus,
    DriftReport,
    GapReport,
    GenerationResult,
    Severity,
)
from doccompare.models.reports import FinalReport, SymbolImportance


def _severity_icon(severity: Severity) -> str:
    return {"high": "[HIGH]", "medium": "[MED]", "low": "[LOW]"}[severity.value]


def _coverage_label(status: CoverageStatus) -> str:
    return {
        "documented": "Documented",
        "undocumented": "UNDOCUMENTED",
        "partially_documented": "Partial",
    }[status.value]


def render_gap_report(report: GapReport) -> str:
    """Render a GapReport as markdown."""
    lines: list[str] = []
    lines.append("# Documentation Gap Analysis Report\n")

    lines.append("## Summary\n")
    lines.append(f"- **Total public symbols**: {report.total_public_symbols}")
    lines.append(f"- **Documented**: {report.documented_count}")
    lines.append(f"- **Undocumented**: {report.undocumented_count}")
    lines.append(f"- **Partially documented**: {report.partially_documented_count}")
    lines.append(f"- **Coverage**: {report.coverage_percentage}%\n")

    if report.summary:
        lines.append(f"> {report.summary}\n")

    # High-severity gaps first
    high = [g for g in report.gaps if g.severity == Severity.HIGH]
    medium = [g for g in report.gaps if g.severity == Severity.MEDIUM]
    low = [g for g in report.gaps if g.severity == Severity.LOW]

    if high:
        lines.append("## High Priority Gaps\n")
        lines.append("| Symbol | Kind | Status | Issue |")
        lines.append("|--------|------|--------|-------|")
        for g in high:
            lines.append(
                f"| `{g.qualified_name}` | {g.kind} | {_coverage_label(g.coverage)} "
                f"| {g.summary} |"
            )
        lines.append("")

    if medium:
        lines.append("## Medium Priority Gaps\n")
        lines.append("| Symbol | Kind | Status | Issue |")
        lines.append("|--------|------|--------|-------|")
        for g in medium:
            lines.append(
                f"| `{g.qualified_name}` | {g.kind} | {_coverage_label(g.coverage)} "
                f"| {g.summary} |"
            )
        lines.append("")

    if low:
        lines.append("## Low Priority Gaps\n")
        lines.append("| Symbol | Kind | Status | Issue |")
        lines.append("|--------|------|--------|-------|")
        for g in low:
            lines.append(
                f"| `{g.qualified_name}` | {g.kind} | {_coverage_label(g.coverage)} "
                f"| {g.summary} |"
            )
        lines.append("")

    # Detailed suggestions
    with_suggestions = [g for g in report.gaps if g.suggestions]
    if with_suggestions:
        lines.append("## Improvement Suggestions\n")
        for g in with_suggestions:
            lines.append(f"### `{g.qualified_name}`\n")
            for s in g.suggestions:
                lines.append(f"- {s}")
            if g.matching_doc_sections:
                lines.append(f"\nReferenced in: {', '.join(g.matching_doc_sections)}")
            lines.append("")

    return "\n".join(lines)


def render_drift_report(report: DriftReport) -> str:
    """Render a DriftReport as markdown."""
    lines: list[str] = []
    lines.append("# Documentation Drift Report\n")

    lines.append("## Summary\n")
    lines.append(f"- **Code changes analyzed**: {report.total_changes}")
    lines.append(f"- **Stale doc sections**: {report.stale_sections}")
    lines.append(f"- **Total drift items**: {len(report.drift_items)}\n")

    if report.summary:
        lines.append(f"> {report.summary}\n")

    high = [d for d in report.drift_items if d.severity == Severity.HIGH]
    medium = [d for d in report.drift_items if d.severity == Severity.MEDIUM]
    low = [d for d in report.drift_items if d.severity == Severity.LOW]

    for label, items in [("High", high), ("Medium", medium), ("Low", low)]:
        if not items:
            continue
        lines.append(f"## {label} Priority\n")
        for item in items:
            header = " > ".join(item.header_path) if item.header_path else "(no section)"
            lines.append(f"### {item.doc_file} — {header}\n")
            lines.append(f"**Reason**: {item.reason}\n")
            lines.append(f"**Suggestion**: {item.suggestion}\n")
            if item.related_symbol_change:
                sc = item.related_symbol_change
                lines.append(
                    f"*Change*: `{sc.qualified_name}` — {sc.change_kind.value}"
                )
                if sc.old_signature and sc.new_signature:
                    lines.append(f"  - Old: `{sc.old_signature}`")
                    lines.append(f"  - New: `{sc.new_signature}`")
            lines.append("")

    return "\n".join(lines)


def render_generated_docs(result: GenerationResult) -> str:
    """Render generated documentation as a single markdown file."""
    lines: list[str] = []
    lines.append("# Generated Documentation\n")

    if result.summary:
        lines.append(f"> {result.summary}\n")

    for doc in result.generated_docs:
        lines.append(f"## {doc.section_title}\n")
        lines.append(doc.content)
        if doc.rationale:
            lines.append(f"\n*Rationale: {doc.rationale}*\n")
        lines.append("---\n")

    return "\n".join(lines)


def render_final_report(report: FinalReport) -> str:
    """Render a FinalReport (multi-agent pipeline output) as markdown."""
    lines: list[str] = []
    lines.append("# Documentation Analysis Report\n")

    if report.summary:
        lines.append(f"> {report.summary}\n")

    lines.append("## Overview\n")
    lines.append(f"- **Symbols analyzed**: {report.total_symbols_analyzed}")
    lines.append(f"- **Documentation sections generated**: {report.sections_generated}")
    lines.append(f"- **Deprecation notices**: {len(report.deprecation_notices)}")
    if report.features_found:
        lines.append(f"- **Features identified**: {report.features_found}")
        lines.append(f"- **Undocumented features**: {report.undocumented_features}")
    lines.append("")

    if report.architecture_overview:
        lines.append("## Architecture Overview\n")
        lines.append(report.architecture_overview)
        lines.append("")

    if report.features:
        lines.append("## Feature Map\n")
        lines.append("| Feature | Symbols | Files | Status | Gap |")
        lines.append("|---------|---------|-------|--------|-----|")
        for f in report.features:
            status = "Documented" if f.has_documentation else "**UNDOCUMENTED**"
            gap = f.doc_gap[:60] if f.doc_gap else ""
            lines.append(
                f"| {f.name} | {len(f.key_symbols)} | {len(f.files)} | {status} | {gap} |"
            )
        lines.append("")

        undoc = [f for f in report.features if not f.has_documentation]
        if undoc:
            lines.append("### Undocumented Features\n")
            for f in undoc:
                lines.append(f"#### {f.name}\n")
                if f.description:
                    lines.append(f"{f.description}\n")
                lines.append(f"- **Key symbols**: {', '.join(f'`{s}`' for s in f.key_symbols[:8])}")
                lines.append(f"- **Files**: {', '.join(f.files[:5])}")
                if f.entry_points:
                    lines.append(f"- **Entry points**: {', '.join(f'`{s}`' for s in f.entry_points[:5])}")
                lines.append("")

    if report.coverage_summary:
        lines.append("## Coverage Summary\n")
        lines.append(report.coverage_summary)
        lines.append("")

    if report.deprecation_notices:
        lines.append("## Deprecation Notices\n")
        lines.append("The following documentation covers deprecated or dead code:\n")
        for notice in report.deprecation_notices:
            lines.append(f"### {notice.doc_file} — {notice.doc_section}\n")
            if notice.related_symbols:
                lines.append(
                    f"Related symbols: {', '.join(f'`{s}`' for s in notice.related_symbols)}"
                )
            lines.append(f"\n**Suggestion**: {notice.suggestion}\n")

    if report.dead_code_summary:
        lines.append("## Dead Code Summary\n")
        lines.append(report.dead_code_summary)
        lines.append("")

    feature_sections = [s for s in report.generated_sections if s.is_feature_doc]
    symbol_sections = [s for s in report.generated_sections if not s.is_feature_doc]

    if feature_sections:
        lines.append("## Generated Feature Documentation\n")
        for section in feature_sections:
            lines.append(f"### {section.title}\n")
            lines.append(section.content)
            if section.rationale:
                lines.append(f"\n*Rationale: {section.rationale}*\n")
            lines.append("---\n")

    if symbol_sections:
        lines.append("## Generated Symbol Documentation\n")
        for section in symbol_sections:
            lines.append(f"### {section.title}\n")
            lines.append(section.content)
            if section.rationale:
                lines.append(f"\n*Rationale: {section.rationale}*\n")
            lines.append("---\n")

    return "\n".join(lines)
