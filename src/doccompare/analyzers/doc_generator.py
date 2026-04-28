"""Documentation generator: uses LLM to triage, prioritize, and write docs for gaps.

Pipeline:
  1. Build a structural digest (dependency graph, fan-in, entry points) from CodeMap.
  2. Triage (1 LLM call) — send the digest + gap list so the LLM understands codebase
     architecture and can pick the most important symbols to document.
  3. Focused generation (few LLM calls) — generate docs only for prioritized groups.
"""

from __future__ import annotations

import asyncio
import logging

from pydantic import BaseModel, Field

from doccompare.analyzers.codebase_graph import CodebaseDigest, build_digest, render_digest_for_prompt
from doccompare.llm import llm_call
from doccompare.models.analysis import (
    CoverageStatus,
    GapReport,
    GeneratedDoc,
    GenerationResult,
    LLMDocSection,
    SymbolGap,
)
from doccompare.models.code_map import CodeMap, Symbol

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pydantic schemas for LLM structured output
# ---------------------------------------------------------------------------

class TriagedSymbol(BaseModel):
    qualified_name: str = Field(description="The qualified name of the symbol")
    reason: str = Field(description="Why this symbol is important to document")


class SymbolGroup(BaseModel):
    group_title: str = Field(description="Topic or module name for this group, e.g. 'Authentication API'")
    symbols: list[TriagedSymbol] = Field(description="Symbols in this group")


class LLMTriageResult(BaseModel):
    """LLM picks the most important undocumented symbols and groups them."""
    groups: list[SymbolGroup] = Field(default_factory=list)
    skipped_summary: str = Field(
        default="",
        description="Brief note about what was deprioritized and why",
    )


class LLMGroupDocs(BaseModel):
    """LLM generates docs for one group of related symbols."""
    overview: str = Field(description="1-2 paragraph overview of this group of functionality")
    sections: list[LLMDocSection] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_symbol(code_map: CodeMap, qualified_name: str) -> Symbol | None:
    for f in code_map.files:
        for sym in f.symbols:
            if sym.qualified_name == qualified_name:
                return sym
            for child in sym.children:
                if child.qualified_name == qualified_name:
                    return child
    return None


def _console():
    from rich.console import Console
    return Console(stderr=True)


# ---------------------------------------------------------------------------
# Step 1: Triage — ask LLM to prioritize and group the gaps
# ---------------------------------------------------------------------------

def _build_triage_prompt(
    actionable: list[SymbolGap],
    code_map: CodeMap,
    max_to_select: int,
    digest_text: str,
    digest: CodebaseDigest,
) -> str:
    lines: list[str] = []
    lines.append("You are a documentation strategist for a software project.")
    lines.append("You have been given the structural architecture of the codebase below,")
    lines.append("including its dependency graph, API entry points, and most-imported symbols.")
    lines.append("Use this to make intelligent decisions about WHAT to document.\n")

    lines.append(f"There are {len(actionable)} undocumented or partially-documented symbols.")
    lines.append(f"Select the TOP {max_to_select} most important ones and group them by topic.\n")

    lines.append("### Prioritization Rules (use the structural context to decide)\n")
    lines.append("**MUST document** (highest priority):")
    lines.append("- API entry points (routes, commands) — these are user-facing")
    lines.append("- Hub symbols with high fan-in — many modules depend on them")
    lines.append("- Classes in key modules (services, routers) and their public methods")
    lines.append("- Functions in highly-depended-on files\n")
    lines.append("**SHOULD document** (medium priority):")
    lines.append("- Data models/schemas (Pydantic models, dataclasses)")
    lines.append("- Configuration-related symbols")
    lines.append("- Functions with complex signatures (many params, generics)\n")
    lines.append("**SKIP** (low priority):")
    lines.append("- Test functions and fixtures")
    lines.append("- Internal helpers in utility files (low fan-in)")
    lines.append("- Symbols that already have a docstring explaining them")
    lines.append("- Trivial wrappers, getters/setters, `__init__` with no logic\n")

    lines.append(digest_text)

    lines.append("## Undocumented Symbols\n")
    for gap in actionable:
        sym = _find_symbol(code_map, gap.qualified_name)
        sd = digest.symbols.get(gap.qualified_name)

        entry = f"- `{gap.qualified_name}` ({gap.kind}"
        if sd and sd.file_path:
            entry += f", in {sd.file_path}"
        entry += ")"

        tags: list[str] = []
        if sd:
            if sd.is_entry_point:
                tags.append("ENTRY POINT")
            if sd.fan_in > 0:
                tags.append(f"fan-in:{sd.fan_in}")
            if sd.is_test:
                tags.append("test")
            if sd.has_docstring:
                tags.append("has docstring")
            if sd.child_count > 0:
                tags.append(f"{sd.child_count} methods")
            if sd.base_classes:
                tags.append(f"extends {sd.base_classes}")
            if sd.decorator_hints:
                tags.append(sd.decorator_hints[0])

        if tags:
            entry += f" [{', '.join(tags)}]"

        if sym and sym.signature and not (sd and sd.has_docstring):
            entry += f" — `{sym.signature[:100]}`"

        lines.append(entry)

    lines.append(f"\nGroup the top {max_to_select} into logical topics (e.g. 'Authentication API', 'Data Layer', etc.).")
    lines.append("Each group should have 3-8 related symbols. Use the file roles and dependency info to form coherent groups.")
    return "\n".join(lines)


async def _triage_gaps(
    actionable: list[SymbolGap],
    code_map: CodeMap,
    max_to_select: int,
    digest_text: str,
    digest: CodebaseDigest,
) -> LLMTriageResult:
    prompt = _build_triage_prompt(actionable, code_map, max_to_select, digest_text, digest)
    return await llm_call(
        response_model=LLMTriageResult,
        messages=[{"role": "user", "content": prompt}],
    )


# ---------------------------------------------------------------------------
# Step 2: Focused generation — generate docs per group
# ---------------------------------------------------------------------------

def _build_group_prompt(
    group: SymbolGroup,
    code_map: CodeMap,
    all_gaps: dict[str, SymbolGap],
) -> str:
    lines: list[str] = []
    lines.append("You are a technical documentation writer.")
    lines.append(f"Write documentation for the '{group.group_title}' group of symbols.")
    lines.append("For each symbol, write:\n")
    lines.append("- A clear description of what it does")
    lines.append("- Parameter descriptions (if applicable)")
    lines.append("- Return value description (if applicable)")
    lines.append("- A short usage example (if helpful)\n")
    lines.append("Also write a brief 'overview' paragraph that introduces this group as a whole.\n")

    lines.append("## Symbols\n")
    for ts in group.symbols:
        sym = _find_symbol(code_map, ts.qualified_name)
        if not sym:
            continue
        lines.append(f"### `{ts.qualified_name}` ({sym.kind.value})")
        lines.append(f"Signature: `{sym.signature}`")
        if sym.docstring:
            lines.append(f"Existing docstring: {sym.docstring}")
        if sym.parameters:
            param_strs = []
            for p in sym.parameters:
                s = p.name
                if p.type_annotation:
                    s += f": {p.type_annotation}"
                if p.default:
                    s += f" = {p.default}"
                param_strs.append(s)
            lines.append(f"Parameters: {', '.join(param_strs)}")
        if sym.return_type:
            lines.append(f"Returns: {sym.return_type}")
        gap = all_gaps.get(ts.qualified_name)
        if gap and gap.suggestions:
            lines.append(f"Suggestions: {'; '.join(gap.suggestions)}")
        lines.append(f"Priority reason: {ts.reason}\n")

    # Relevant file skeletons only (not the whole codebase)
    relevant_files = set()
    for ts in group.symbols:
        sym = _find_symbol(code_map, ts.qualified_name)
        if sym:
            for f in code_map.files:
                if any(s.qualified_name == ts.qualified_name for s in f.all_public_symbols):
                    relevant_files.add(f.file_path)

    if relevant_files:
        lines.append("\n## Relevant Code Context\n")
        for f in code_map.files:
            if f.file_path in relevant_files and f.skeleton:
                lines.append(f"### {f.file_path}\n```\n{f.skeleton}\n```\n")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def generate_docs(
    gap_report: GapReport,
    code_map: CodeMap,
    max_to_document: int = 40,
) -> GenerationResult:
    """Generate documentation using a triage-first approach.

    1. Send the full gap list to the LLM for prioritization (1 call).
    2. Generate docs only for the prioritized groups (few calls).
    """
    c = _console()

    actionable = [
        g for g in gap_report.gaps
        if g.coverage in (CoverageStatus.UNDOCUMENTED, CoverageStatus.PARTIALLY_DOCUMENTED)
    ]

    if not actionable:
        return GenerationResult(
            generated_docs=[],
            summary="No documentation gaps to address.",
        )

    c.print(f"  {len(actionable)} symbols need documentation")

    # --- Build structural digest (pure computation, no LLM) ---
    c.print("  [dim]Building codebase dependency graph...[/dim]")
    digest = build_digest(code_map)
    digest_text = render_digest_for_prompt(digest)
    c.print(
        f"  Structural analysis: {digest.total_files} files, "
        f"{len(digest.entry_points)} entry points, "
        f"{len(digest.hub_symbols)} hub symbols"
    )

    # --- Step 1: Triage ---
    if len(actionable) > max_to_document:
        c.print(f"  [bold]Triaging:[/bold] asking LLM to pick top {max_to_document} from {len(actionable)}...")
        try:
            triage = await _triage_gaps(actionable, code_map, max_to_document, digest_text, digest)
            selected_count = sum(len(g.symbols) for g in triage.groups)
            c.print(f"  LLM selected {selected_count} symbols in {len(triage.groups)} groups")
            if triage.skipped_summary:
                c.print(f"  [dim]Skipped: {triage.skipped_summary}[/dim]")
        except Exception as e:
            c.print(f"  [bold red]Triage failed:[/bold red] {e}")
            c.print(f"  [dim]Falling back to first {max_to_document} symbols[/dim]")
            subset = actionable[:max_to_document]
            triage = LLMTriageResult(
                groups=[SymbolGroup(
                    group_title="Undocumented Symbols",
                    symbols=[TriagedSymbol(qualified_name=g.qualified_name, reason="undocumented") for g in subset],
                )],
            )
    else:
        c.print(f"  [bold]Triaging:[/bold] asking LLM to group {len(actionable)} symbols...")
        try:
            triage = await _triage_gaps(actionable, code_map, len(actionable), digest_text, digest)
        except Exception as e:
            c.print(f"  [bold red]Triage failed:[/bold red] {e}")
            triage = LLMTriageResult(
                groups=[SymbolGroup(
                    group_title="Undocumented Symbols",
                    symbols=[TriagedSymbol(qualified_name=g.qualified_name, reason="undocumented") for g in actionable],
                )],
            )

    # --- Step 2: Generate docs per group ---
    gap_lookup = {g.qualified_name: g for g in actionable}
    all_docs: list[GeneratedDoc] = []
    total_groups = len(triage.groups)

    for idx, group in enumerate(triage.groups, 1):
        c.print(
            f"  [bold]Group {idx}/{total_groups}:[/bold] {group.group_title} "
            f"({len(group.symbols)} symbols)"
        )

        prompt = _build_group_prompt(group, code_map, gap_lookup)

        try:
            result = await llm_call(
                response_model=LLMGroupDocs,
                messages=[{"role": "user", "content": prompt}],
            )

            # Add group overview as a doc section
            if result.overview:
                all_docs.append(GeneratedDoc(
                    target_symbol="",
                    section_title=group.group_title,
                    content=result.overview,
                    rationale=f"Overview for {len(group.symbols)} related symbols",
                ))

            for section in result.sections:
                all_docs.append(GeneratedDoc(
                    target_symbol=section.section_title,
                    section_title=section.section_title,
                    content=section.content,
                    rationale=section.rationale,
                ))
        except Exception as e:
            c.print(f"  [bold red]Generation failed for '{group.group_title}':[/bold red] {e}")
            all_docs.append(GeneratedDoc(
                target_symbol="",
                section_title=group.group_title,
                content="*Documentation generation failed for this group.*",
                rationale=str(e),
            ))

    documented_count = sum(1 for d in all_docs if d.content and not d.content.startswith("*"))
    return GenerationResult(
        generated_docs=all_docs,
        summary=(
            f"Generated documentation for {documented_count} items "
            f"across {total_groups} topic groups "
            f"(from {len(actionable)} total gaps)."
        ),
    )


def generate_docs_sync(
    gap_report: GapReport,
    code_map: CodeMap,
    max_to_document: int = 40,
) -> GenerationResult:
    """Synchronous wrapper."""
    return asyncio.run(generate_docs(gap_report, code_map, max_to_document=max_to_document))
