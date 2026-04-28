"""Drift detector: find documentation that has gone stale relative to code changes."""

from __future__ import annotations

import asyncio
import logging

import instructor
from litellm import acompletion

from doccompare.config import settings
from doccompare.models.analysis import (
    ChangeKind,
    ChangeSet,
    DriftItem,
    DriftReport,
    Severity,
    SymbolChange,
)
from doccompare.models.doc_map import DocMap, DocSection

logger = logging.getLogger(__name__)

client = instructor.from_litellm(acompletion, mode=instructor.Mode.JSON)


def _find_referencing_sections(
    symbol_name: str,
    qualified_name: str,
    doc_map: DocMap,
) -> list[DocSection]:
    """Find doc sections that mention a given symbol."""
    result: list[DocSection] = []
    needles = {symbol_name, symbol_name.lower(), qualified_name, qualified_name.lower()}
    for section in doc_map.all_sections:
        ref_lower = {r.lower() for r in section.referenced_symbols}
        if needles & ref_lower:
            result.append(section)
            continue
        content_lower = section.content.lower()
        if any(n.lower() in content_lower for n in needles if len(n) > 2):
            result.append(section)
    return result


def _severity_for_change(change: SymbolChange) -> Severity:
    if change.change_kind == ChangeKind.REMOVED:
        return Severity.HIGH
    if change.change_kind == ChangeKind.MODIFIED:
        return Severity.MEDIUM
    if change.change_kind == ChangeKind.RENAMED:
        return Severity.HIGH
    return Severity.LOW


def detect_drift_heuristic(change_set: ChangeSet, doc_map: DocMap) -> DriftReport:
    """Heuristic drift detection: cross-reference code changes against doc sections."""
    drift_items: list[DriftItem] = []

    for change in change_set.symbol_changes:
        affected_sections = _find_referencing_sections(
            change.symbol_name, change.qualified_name, doc_map
        )

        if change.change_kind == ChangeKind.ADDED:
            drift_items.append(DriftItem(
                doc_file="(none)",
                header_path=[],
                related_symbol_change=change,
                severity=Severity.MEDIUM,
                reason=f"New symbol `{change.qualified_name}` has no documentation yet",
                suggestion=f"Add documentation for `{change.qualified_name}`",
            ))
        elif change.change_kind == ChangeKind.REMOVED:
            for section in affected_sections:
                drift_items.append(DriftItem(
                    doc_file=section.file_path,
                    header_path=section.header_path,
                    related_symbol_change=change,
                    severity=Severity.HIGH,
                    reason=(
                        f"Symbol `{change.qualified_name}` was removed but is still "
                        f"referenced in docs"
                    ),
                    suggestion=(
                        f"Remove or update references to `{change.qualified_name}` "
                        f"in section '{' > '.join(section.header_path)}'"
                    ),
                ))
        elif change.change_kind == ChangeKind.MODIFIED:
            for section in affected_sections:
                drift_items.append(DriftItem(
                    doc_file=section.file_path,
                    header_path=section.header_path,
                    related_symbol_change=change,
                    severity=Severity.MEDIUM,
                    reason=(
                        f"Symbol `{change.qualified_name}` signature changed: "
                        f"`{change.old_signature}` -> `{change.new_signature}`"
                    ),
                    suggestion=(
                        f"Update documentation in '{' > '.join(section.header_path)}' "
                        f"to reflect the new signature"
                    ),
                ))
            if not affected_sections:
                drift_items.append(DriftItem(
                    doc_file="(none)",
                    header_path=[],
                    related_symbol_change=change,
                    severity=Severity.LOW,
                    reason=(
                        f"Symbol `{change.qualified_name}` changed but was not "
                        f"found in any docs (may already be undocumented)"
                    ),
                    suggestion="Consider documenting this symbol",
                ))
        elif change.change_kind == ChangeKind.RENAMED:
            for section in affected_sections:
                drift_items.append(DriftItem(
                    doc_file=section.file_path,
                    header_path=section.header_path,
                    related_symbol_change=change,
                    severity=Severity.HIGH,
                    reason=(
                        f"Symbol was renamed: `{change.old_signature}` -> "
                        f"`{change.new_signature}`"
                    ),
                    suggestion="Update all references to use the new name",
                ))

    return DriftReport(
        total_changes=len(change_set.symbol_changes),
        stale_sections=len({
            (d.doc_file, tuple(d.header_path))
            for d in drift_items
            if d.doc_file != "(none)"
        }),
        drift_items=drift_items,
        summary=(
            f"{len(drift_items)} documentation drift items found across "
            f"{len(change_set.symbol_changes)} code changes"
        ),
    )


async def detect_drift(
    change_set: ChangeSet,
    doc_map: DocMap,
    use_llm: bool = False,
) -> DriftReport:
    """Detect documentation drift. Uses heuristics; LLM refinement is optional."""
    report = detect_drift_heuristic(change_set, doc_map)

    if use_llm and report.drift_items:
        logger.info("LLM drift refinement not yet implemented; using heuristic results")

    return report


def detect_drift_sync(
    change_set: ChangeSet,
    doc_map: DocMap,
    use_llm: bool = False,
) -> DriftReport:
    """Synchronous wrapper."""
    return asyncio.run(detect_drift(change_set, doc_map, use_llm=use_llm))
