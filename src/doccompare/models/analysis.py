from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Gap analysis models
# ---------------------------------------------------------------------------

class CoverageStatus(str, Enum):
    DOCUMENTED = "documented"
    UNDOCUMENTED = "undocumented"
    PARTIALLY_DOCUMENTED = "partially_documented"


class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class SymbolGap(BaseModel):
    """Gap analysis result for a single code symbol."""

    symbol_name: str
    qualified_name: str
    kind: str
    coverage: CoverageStatus
    severity: Severity = Severity.MEDIUM
    summary: str = Field(description="Short explanation of why this is a gap")
    matching_doc_sections: list[str] = Field(
        default_factory=list,
        description="Header paths of doc sections that reference this symbol",
    )
    suggestions: list[str] = Field(
        default_factory=list,
        description="Concrete suggestions for improving documentation",
    )


class GapReport(BaseModel):
    """Full gap analysis between code and documentation."""

    total_public_symbols: int = 0
    documented_count: int = 0
    undocumented_count: int = 0
    partially_documented_count: int = 0
    coverage_percentage: float = 0.0
    gaps: list[SymbolGap] = Field(default_factory=list)
    summary: str = ""


# ---------------------------------------------------------------------------
# Drift / staleness models
# ---------------------------------------------------------------------------

class ChangeKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    MODIFIED = "modified"
    RENAMED = "renamed"


class SymbolChange(BaseModel):
    """A single symbol-level change between two code versions."""

    symbol_name: str
    qualified_name: str
    change_kind: ChangeKind
    old_signature: str | None = None
    new_signature: str | None = None
    file_path: str = ""
    summary: str = ""


class ChangeSet(BaseModel):
    """All symbol-level changes between two code versions."""

    old_ref: str = Field(description="Branch/commit/tag for the old version")
    new_ref: str = Field(description="Branch/commit/tag for the new version")
    changed_files: list[str] = Field(default_factory=list)
    symbol_changes: list[SymbolChange] = Field(default_factory=list)


class DriftItem(BaseModel):
    """A single piece of documentation that may be stale."""

    doc_file: str
    header_path: list[str] = Field(default_factory=list)
    related_symbol_change: SymbolChange | None = None
    severity: Severity = Severity.MEDIUM
    reason: str = ""
    suggestion: str = ""


class DriftReport(BaseModel):
    """Report of documentation that has drifted from the code."""

    total_changes: int = 0
    stale_sections: int = 0
    drift_items: list[DriftItem] = Field(default_factory=list)
    summary: str = ""


# ---------------------------------------------------------------------------
# Documentation generation models
# ---------------------------------------------------------------------------

class GeneratedDoc(BaseModel):
    """A single piece of generated / improved documentation."""

    target_symbol: str = ""
    section_title: str = ""
    content: str = Field(description="The generated markdown documentation")
    rationale: str = Field(
        default="", description="Why this documentation was generated or improved"
    )


class GenerationResult(BaseModel):
    """Collection of generated documentation pieces."""

    generated_docs: list[GeneratedDoc] = Field(default_factory=list)
    summary: str = ""


# ---------------------------------------------------------------------------
# LLM structured output schemas (used by instructor)
# ---------------------------------------------------------------------------

class LLMGapItem(BaseModel):
    """Schema the LLM fills in for each symbol during gap analysis."""

    symbol_name: str = Field(description="Name of the code symbol")
    qualified_name: str = Field(description="Fully qualified name")
    coverage: CoverageStatus = Field(
        description="Whether the symbol is documented, undocumented, or partially documented"
    )
    severity: Severity = Field(description="How important is this gap")
    explanation: str = Field(
        description="Why this symbol's documentation is missing or insufficient"
    )
    suggestions: list[str] = Field(
        default_factory=list,
        description="Specific suggestions for documentation improvements",
    )


class LLMGapAnalysis(BaseModel):
    """Top-level schema returned by the LLM for gap analysis."""

    items: list[LLMGapItem] = Field(default_factory=list)
    overall_summary: str = Field(
        description="High-level summary of documentation coverage and quality"
    )


class LLMDocSection(BaseModel):
    """Schema the LLM fills in when generating documentation."""

    section_title: str = Field(description="Suggested heading for this doc section")
    content: str = Field(description="The markdown documentation content")
    rationale: str = Field(description="Why this section was created or improved")
