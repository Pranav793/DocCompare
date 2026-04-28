"""Doc Analyst Agent: assesses documentation quality and staleness.

Uses vector DB to find code symbols related to each doc section,
then asks the LLM to assess quality, accuracy, and coverage.
"""

from __future__ import annotations

import logging

from doccompare.knowledge.vector_store import VectorStore
from doccompare.llm import llm_call
from doccompare.models.call_graph import CallGraph
from doccompare.models.doc_map import DocMap
from doccompare.models.reports import (
    DocAnalysisReport,
    DocQuality,
    DocSectionAssessment,
    LLMDocAssessment,
)

logger = logging.getLogger(__name__)


def _build_prompt(
    doc_map: DocMap,
    call_graph: CallGraph,
    section_code_map: dict[str, list[dict]],
) -> str:
    unreachable_set = set(call_graph.unreachable)

    lines: list[str] = []
    lines.append("You are a documentation quality analyst.")
    lines.append("Assess each documentation section for quality, accuracy, and staleness.")
    lines.append("You have been given the code symbols each section likely covers.\n")

    lines.append("## Quality Categories\n")
    lines.append("- `good`: comprehensive, accurate, covers the code it references")
    lines.append("- `thin`: exists but too brief, missing details like params or examples")
    lines.append("- `stale`: references code that has changed or mentions outdated patterns")
    lines.append("- `missing`: section header suggests coverage but content is empty/stub")
    lines.append("- `documents_dead_code`: covers functionality that is unreachable/deprecated\n")

    lines.append(f"**Unreachable symbols** (dead code): {len(unreachable_set)} total\n")
    if unreachable_set:
        for name in sorted(unreachable_set)[:20]:
            lines.append(f"- `{name}`")
        if len(unreachable_set) > 20:
            lines.append(f"- ... and {len(unreachable_set) - 20} more")
        lines.append("")

    lines.append("## Documentation Sections to Assess\n")
    section_count = 0
    for f in doc_map.files:
        for section in f.sections:
            section_count += 1
            if section_count > 50:
                break
            header_str = " > ".join(section.header_path) if section.header_path else "(root)"
            section_key = f"{section.file_path}:{header_str}"

            lines.append(f"### {section.file_path} — {header_str}\n")

            content_preview = section.content[:200]
            lines.append(f"> {content_preview}\n")

            if section.referenced_symbols:
                dead_refs = [s for s in section.referenced_symbols if s in unreachable_set]
                lines.append(f"Refs: {', '.join(section.referenced_symbols[:5])}")
                if dead_refs:
                    lines.append(f"**Dead refs**: {', '.join(dead_refs[:5])}")

            related = section_code_map.get(section_key, [])
            if related:
                code_names = [r.get("qualified_name", "?") for r in related[:3]]
                lines.append(f"Related code: {', '.join(code_names)}")
            lines.append("")
        if section_count > 50:
            break

    total_sections = sum(len(f.sections) for f in doc_map.files)
    if total_sections > 50:
        lines.append(f"*(showing 50 of {total_sections} sections)*\n")

    lines.append("Assess each section. Also write a quality_summary for the overall documentation.")
    return "\n".join(lines)


async def run_doc_analyst(
    doc_map: DocMap,
    call_graph: CallGraph,
    vector_store: VectorStore,
) -> DocAnalysisReport:
    """Run the Doc Analyst agent. Returns a DocAnalysisReport."""
    from rich.console import Console
    c = Console(stderr=True)

    c.print("  [dim]Finding code context for each doc section...[/dim]")

    section_code_map: dict[str, list[dict]] = {}
    for f in doc_map.files:
        for section in f.sections:
            if not section.content.strip():
                continue
            header_str = " > ".join(section.header_path) if section.header_path else "(root)"
            key = f"{section.file_path}:{header_str}"
            related = vector_store.find_code_for_doc_section(section.content[:1000], n_results=5)
            section_code_map[key] = related

    prompt = _build_prompt(doc_map, call_graph, section_code_map)
    token_est = len(prompt) // 4
    c.print(f"  [dim]Prompt: ~{token_est} tokens[/dim]")

    try:
        result = await llm_call(
            response_model=LLMDocAssessment,
            messages=[{"role": "user", "content": prompt}],
        )

        good = sum(1 for a in result.assessments if a.quality == DocQuality.GOOD)
        thin = sum(1 for a in result.assessments if a.quality == DocQuality.THIN)
        stale = sum(1 for a in result.assessments if a.quality == DocQuality.STALE)
        missing = sum(1 for a in result.assessments if a.quality == DocQuality.MISSING)

        return DocAnalysisReport(
            assessments=result.assessments,
            quality_summary=result.quality_summary,
            total_sections=len(result.assessments),
            good_count=good,
            thin_count=thin,
            stale_count=stale,
            missing_count=missing,
        )
    except Exception as e:
        c.print(f"  [bold red]Doc Analyst LLM error:[/bold red] {e}")
        c.print("  [dim]Falling back to heuristic doc assessment[/dim]")
        return _heuristic_assessment(doc_map, call_graph)


def _heuristic_assessment(
    doc_map: DocMap,
    call_graph: CallGraph,
) -> DocAnalysisReport:
    """Fallback: assess docs using simple heuristics (no LLM)."""
    unreachable_set = set(call_graph.unreachable)
    assessments: list[DocSectionAssessment] = []
    good = thin = stale = 0

    for f in doc_map.files:
        for section in f.sections:
            header_str = " > ".join(section.header_path) if section.header_path else "(root)"
            content = section.content.strip()

            dead_refs = [s for s in section.referenced_symbols if s in unreachable_set]

            if dead_refs:
                quality = DocQuality.DOCUMENTS_DEAD_CODE
                reason = f"References unreachable symbols: {', '.join(dead_refs[:3])}"
                stale += 1
            elif len(content) < 50:
                quality = DocQuality.THIN
                reason = "Section content is very brief"
                thin += 1
            elif section.has_code_blocks and len(content) > 200:
                quality = DocQuality.GOOD
                reason = "Section has code examples and substantial content"
                good += 1
            elif len(content) > 100:
                quality = DocQuality.GOOD
                reason = "Section has reasonable content"
                good += 1
            else:
                quality = DocQuality.THIN
                reason = "Section could use more detail"
                thin += 1

            assessments.append(DocSectionAssessment(
                file_path=section.file_path,
                header_path=header_str,
                quality=quality,
                reasoning=reason,
                referenced_symbols=section.referenced_symbols,
                covers_deprecated=bool(dead_refs),
            ))

    return DocAnalysisReport(
        assessments=assessments,
        quality_summary="Heuristic documentation assessment",
        total_sections=len(assessments),
        good_count=good,
        thin_count=thin,
        stale_count=stale,
    )
