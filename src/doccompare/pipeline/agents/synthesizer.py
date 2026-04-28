"""Synthesis Agent: generates documentation for prioritized gaps.

Consumes the CrossRefReport, queries vector DB for rich context per symbol,
and generates documentation in topic groups. Also produces feature-level
documentation for undocumented features, and deprecation notices.
"""

from __future__ import annotations

import logging

from doccompare.knowledge.vector_store import VectorStore
from doccompare.llm import llm_call
from doccompare.models.code_map import CodeMap
from doccompare.models.reports import (
    CrossRefReport,
    DeprecationNotice,
    Feature,
    FeatureMapReport,
    FinalReport,
    GeneratedSection,
    LLMGeneratedDocs,
    SymbolImportance,
)

logger = logging.getLogger(__name__)


def _build_feature_prompt(
    feature: Feature,
    code_contexts: dict[str, str],
    existing_docs: list[dict],
) -> str:
    lines: list[str] = []
    lines.append("You are a technical documentation writer.")
    lines.append(f"Write a comprehensive **feature guide** for: **{feature.name}**\n")
    lines.append("This should be high-level, user-oriented documentation that explains:")
    lines.append("- What this feature does and why it exists")
    lines.append("- How the different parts work together")
    lines.append("- How a developer would use or interact with this feature")
    lines.append("- Key entry points and important components")
    lines.append("- Any configuration, setup, or prerequisites")
    lines.append("- Common patterns and best practices\n")

    if feature.description:
        lines.append(f"**Feature description**: {feature.description}\n")

    lines.append(f"**Files involved**: {', '.join(feature.files[:8])}")
    if feature.entry_points:
        lines.append(f"**Entry points**: {', '.join(feature.entry_points[:5])}")
    lines.append(f"**Key symbols**: {', '.join(feature.key_symbols[:10])}\n")

    # Code context for key symbols
    shown = 0
    for sym in feature.key_symbols[:5]:
        ctx = code_contexts.get(sym, "")
        if ctx and shown < 3:
            lines.append(f"### `{sym}` (code):\n```\n{ctx[:800]}\n```\n")
            shown += 1

    if existing_docs:
        lines.append("### Existing related documentation:\n")
        for doc in existing_docs[:2]:
            lines.append(f"> {doc.get('document', '')[:200]}\n")

    lines.append("Write the documentation as a single cohesive markdown section.")
    lines.append("Also write an 'overview' paragraph summarizing the feature.")
    return "\n".join(lines)


def _build_generation_prompt(
    group_title: str,
    symbols: list[dict],
    code_contexts: dict[str, str],
    doc_contexts: dict[str, list[dict]],
) -> str:
    lines: list[str] = []
    lines.append("You are a technical documentation writer.")
    lines.append(f"Generate documentation for the '{group_title}' group of symbols.")
    lines.append("Write clear, useful markdown documentation. For each symbol include:")
    lines.append("- A description of what it does and why it exists")
    lines.append("- Parameter descriptions (if applicable)")
    lines.append("- Return value (if applicable)")
    lines.append("- A short usage example when helpful")
    lines.append("- Any important caveats or edge cases\n")
    lines.append("Also write an 'overview' paragraph introducing this group.\n")

    lines.append("## Symbols to Document\n")
    for sym_info in symbols:
        qn = sym_info["qualified_name"]
        lines.append(f"### `{qn}`\n")
        lines.append(f"Importance: {sym_info.get('importance', 'unknown')}")
        lines.append(f"Gap: {sym_info.get('gap_description', 'undocumented')}\n")

        context = code_contexts.get(qn, "")
        if context:
            lines.append(f"Code context:\n```\n{context[:1500]}\n```\n")

        existing_docs = doc_contexts.get(qn, [])
        if existing_docs:
            lines.append("Existing related documentation:")
            for doc in existing_docs[:2]:
                lines.append(f"> {doc.get('document', '')[:300]}\n")
    return "\n".join(lines)


def _group_gaps(gaps: list[dict], max_per_group: int = 8) -> list[tuple[str, list[dict]]]:
    """Group gaps by file path prefix for coherent doc generation."""
    by_file: dict[str, list[dict]] = {}
    for gap in gaps:
        fp = gap.get("file_path", "misc")
        parts = fp.split("/")
        group_key = "/".join(parts[:2]) if len(parts) > 1 else parts[0]
        by_file.setdefault(group_key, []).append(gap)

    groups: list[tuple[str, list[dict]]] = []
    for key, syms in sorted(by_file.items()):
        for i in range(0, len(syms), max_per_group):
            chunk = syms[i:i + max_per_group]
            title = key.replace("/", " — ").replace(".py", "").replace("_", " ").title()
            if len(syms) > max_per_group:
                title += f" (Part {i // max_per_group + 1})"
            groups.append((title, chunk))
    return groups


async def run_synthesizer(
    cross_ref: CrossRefReport,
    code_map: CodeMap,
    vector_store: VectorStore,
    max_to_document: int = 40,
    feature_map: FeatureMapReport | None = None,
) -> FinalReport:
    """Run the Synthesis agent. Returns a FinalReport."""
    from rich.console import Console
    c = Console(stderr=True)

    all_sections: list[GeneratedSection] = []
    architecture_overview = ""

    # --- Phase 1: Generate feature-level documentation ---
    undoc_features = feature_map.undocumented_features if feature_map else []
    if undoc_features:
        c.print(f"  Generating feature-level docs for {len(undoc_features)} undocumented features")
        for idx, feature in enumerate(undoc_features[:10], 1):
            c.print(f"  [bold]Feature {idx}/{min(len(undoc_features), 10)}:[/bold] {feature.name}")

            code_contexts: dict[str, str] = {}
            for sym in feature.key_symbols[:5]:
                results = vector_store.find_related_code(sym, n_results=2)
                if results:
                    code_contexts[sym] = results[0].get("document", "")

            existing_docs = vector_store.find_related_docs(feature.name, n_results=3)
            prompt = _build_feature_prompt(feature, code_contexts, existing_docs)

            try:
                result = await llm_call(
                    response_model=LLMGeneratedDocs,
                    messages=[{"role": "user", "content": prompt}],
                )

                if result.overview and not architecture_overview:
                    architecture_overview = result.overview

                for section in result.sections:
                    section.is_feature_doc = True
                    all_sections.append(section)

                if not result.sections and result.overview:
                    all_sections.append(GeneratedSection(
                        title=f"Feature: {feature.name}",
                        content=result.overview,
                        target_symbols=feature.key_symbols[:10],
                        rationale=f"Feature-level documentation for {feature.name}",
                        is_feature_doc=True,
                    ))
            except Exception as e:
                c.print(f"  [bold red]Feature doc failed for '{feature.name}':[/bold red] {e}")
                all_sections.append(GeneratedSection(
                    title=f"Feature: {feature.name}",
                    content=f"*Documentation generation failed for the {feature.name} feature.*",
                    rationale=str(e),
                    is_feature_doc=True,
                ))

    # --- Phase 2: Generate symbol-level documentation for remaining gaps ---
    symbol_gaps = [
        g for g in cross_ref.priority_gaps
        if not g.qualified_name.startswith("[Feature]")
    ]
    gaps = symbol_gaps[:max_to_document]
    c.print(f"  Generating symbol-level docs for {len(gaps)} priority gaps")

    cls_lookup = {m.qualified_name: m for m in cross_ref.coverage_map}

    gap_dicts: list[dict] = []
    for gap in gaps:
        info: dict = {
            "qualified_name": gap.qualified_name,
            "importance": gap.importance.value,
            "gap_description": gap.gap_description,
            "file_path": "",
        }
        for f in code_map.files:
            for sym in f.all_public_symbols:
                if sym.qualified_name == gap.qualified_name:
                    info["file_path"] = f.file_path
                    break
        gap_dicts.append(info)

    groups = _group_gaps(gap_dicts)
    c.print(f"  Organized into {len(groups)} topic groups")

    for idx, (group_title, group_syms) in enumerate(groups, 1):
        c.print(
            f"  [bold]Group {idx}/{len(groups)}:[/bold] {group_title} "
            f"({len(group_syms)} symbols)"
        )

        code_contexts: dict[str, str] = {}
        doc_contexts: dict[str, list[dict]] = {}
        for sym_info in group_syms:
            qn = sym_info["qualified_name"]
            code_results = vector_store.find_related_code(qn, n_results=3)
            if code_results:
                code_contexts[qn] = code_results[0].get("document", "")

            doc_results = vector_store.find_docs_for_symbol(qn, n_results=2)
            if doc_results:
                doc_contexts[qn] = doc_results

        prompt = _build_generation_prompt(group_title, group_syms, code_contexts, doc_contexts)

        try:
            result = await llm_call(
                response_model=LLMGeneratedDocs,
                messages=[{"role": "user", "content": prompt}],
            )

            if result.overview:
                if not architecture_overview:
                    architecture_overview = result.overview
                all_sections.append(GeneratedSection(
                    title=group_title,
                    content=result.overview,
                    target_symbols=[s["qualified_name"] for s in group_syms],
                    rationale=f"Overview for {len(group_syms)} symbols",
                ))

            for section in result.sections:
                all_sections.append(section)

        except Exception as e:
            c.print(f"  [bold red]Generation failed for '{group_title}':[/bold red] {e}")
            all_sections.append(GeneratedSection(
                title=group_title,
                content="*Documentation generation failed for this group.*",
                rationale=str(e),
            ))

    doc_count = sum(1 for s in all_sections if not s.content.startswith("*"))
    feature_doc_count = sum(1 for s in all_sections if s.is_feature_doc)
    all_features = feature_map.features if feature_map else []

    return FinalReport(
        architecture_overview=architecture_overview,
        features=all_features,
        generated_sections=all_sections,
        deprecation_notices=cross_ref.deprecation_notices,
        coverage_summary=cross_ref.coverage_summary,
        dead_code_summary=f"{len(cross_ref.deprecation_notices)} deprecation notices",
        total_symbols_analyzed=len(cross_ref.coverage_map),
        symbols_documented=doc_count,
        sections_generated=len(all_sections),
        features_found=len(all_features),
        undocumented_features=len(undoc_features),
        summary=(
            f"Generated {doc_count} documentation sections "
            f"({feature_doc_count} feature-level, {doc_count - feature_doc_count} symbol-level) "
            f"across {len(groups)} topic groups. "
            f"{len(all_features)} features identified, {len(undoc_features)} undocumented."
        ),
    )
