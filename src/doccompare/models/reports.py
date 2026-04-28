"""Report models for the multi-agent pipeline.

Each agent produces a typed report. The synthesis agent consumes all reports
and produces the FinalReport.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Shared enums
# ---------------------------------------------------------------------------

class SymbolImportance(str, Enum):
    CRITICAL = "critical"
    IMPORTANT = "important"
    UTILITY = "utility"
    DEPRECATED = "deprecated"
    DEAD_CODE = "dead_code"
    TEST = "test"


class DocQuality(str, Enum):
    GOOD = "good"
    THIN = "thin"
    STALE = "stale"
    MISSING = "missing"
    DOCUMENTS_DEAD_CODE = "documents_dead_code"


# ---------------------------------------------------------------------------
# Code Architect Agent output
# ---------------------------------------------------------------------------

class SymbolClassification(BaseModel):
    """LLM-produced classification for a single code symbol."""

    qualified_name: str
    importance: SymbolImportance
    reasoning: str = Field(description="Why this classification was chosen")
    file_path: str = ""
    kind: str = ""
    is_reachable: bool = True
    fan_in: int = 0
    is_entry_point: bool = False


class CodeAnalysisReport(BaseModel):
    """Output of the Code Architect agent."""

    classifications: list[SymbolClassification] = Field(default_factory=list)
    architecture_summary: str = Field(
        default="",
        description="High-level description of the codebase architecture",
    )
    entry_points_summary: str = ""
    dead_code_summary: str = ""
    total_symbols: int = 0
    reachable_count: int = 0
    unreachable_count: int = 0


# ---------------------------------------------------------------------------
# Doc Analyst Agent output
# ---------------------------------------------------------------------------

class DocSectionAssessment(BaseModel):
    """LLM-produced quality assessment for a single documentation section."""

    file_path: str
    header_path: str = Field(description="Header path joined with ' > '")
    quality: DocQuality
    reasoning: str = ""
    referenced_symbols: list[str] = Field(default_factory=list)
    covers_deprecated: bool = False


class DocAnalysisReport(BaseModel):
    """Output of the Doc Analyst agent."""

    assessments: list[DocSectionAssessment] = Field(default_factory=list)
    quality_summary: str = ""
    total_sections: int = 0
    good_count: int = 0
    thin_count: int = 0
    stale_count: int = 0
    missing_count: int = 0


# ---------------------------------------------------------------------------
# Cross-Reference Agent output
# ---------------------------------------------------------------------------

class CoverageMapping(BaseModel):
    """Maps a code symbol to its documentation coverage."""

    qualified_name: str
    importance: SymbolImportance = SymbolImportance.UTILITY
    has_documentation: bool = False
    matching_doc_sections: list[str] = Field(default_factory=list)
    gap_description: str = ""


class DeprecationNotice(BaseModel):
    """A piece of documentation that covers deprecated/dead code."""

    doc_section: str = Field(description="Header path of the doc section")
    doc_file: str = ""
    related_symbols: list[str] = Field(default_factory=list)
    suggestion: str = ""


class CrossRefReport(BaseModel):
    """Output of the Cross-Reference agent."""

    coverage_map: list[CoverageMapping] = Field(default_factory=list)
    deprecation_notices: list[DeprecationNotice] = Field(default_factory=list)
    priority_gaps: list[CoverageMapping] = Field(
        default_factory=list,
        description="Top gaps sorted by importance (critical first)",
    )
    coverage_summary: str = ""


# ---------------------------------------------------------------------------
# Feature Mapper Agent output
# ---------------------------------------------------------------------------

class Feature(BaseModel):
    """A high-level feature identified in the codebase."""

    name: str = Field(description="Human-readable feature name, e.g. 'User Authentication'")
    description: str = Field(default="", description="What this feature does from a user/developer perspective")
    key_symbols: list[str] = Field(default_factory=list, description="Core symbols that implement this feature")
    files: list[str] = Field(default_factory=list, description="Files involved in this feature")
    entry_points: list[str] = Field(default_factory=list, description="Entry points into this feature")
    has_documentation: bool = Field(default=False, description="Whether existing docs cover this feature")
    doc_sections: list[str] = Field(default_factory=list, description="Doc sections that cover this feature")
    doc_gap: str = Field(default="", description="What is missing from the docs for this feature")


class FeatureMapReport(BaseModel):
    """Output of the Feature Mapper agent."""

    features: list[Feature] = Field(default_factory=list)
    undocumented_features: list[Feature] = Field(default_factory=list)
    feature_summary: str = ""


# ---------------------------------------------------------------------------
# Synthesis Agent / Final output
# ---------------------------------------------------------------------------

class GeneratedSection(BaseModel):
    """A single generated documentation section."""

    title: str
    content: str = Field(description="Markdown documentation content")
    target_symbols: list[str] = Field(default_factory=list)
    rationale: str = ""
    is_feature_doc: bool = Field(default=False, description="True if this is feature-level documentation")


class FinalReport(BaseModel):
    """Complete output of the multi-agent pipeline."""

    architecture_overview: str = ""
    features: list[Feature] = Field(default_factory=list)
    generated_sections: list[GeneratedSection] = Field(default_factory=list)
    deprecation_notices: list[DeprecationNotice] = Field(default_factory=list)
    coverage_summary: str = ""
    dead_code_summary: str = ""
    total_symbols_analyzed: int = 0
    symbols_documented: int = 0
    sections_generated: int = 0
    features_found: int = 0
    undocumented_features: int = 0
    summary: str = ""


# ---------------------------------------------------------------------------
# LLM structured output schemas (used by instructor in agents)
# ---------------------------------------------------------------------------

class LLMSymbolClassification(BaseModel):
    """Schema for LLM to classify a batch of symbols."""

    classifications: list[SymbolClassification] = Field(default_factory=list)
    architecture_summary: str = Field(
        default="",
        description="High-level summary of the codebase architecture and patterns observed",
    )


class LLMDocAssessment(BaseModel):
    """Schema for LLM to assess documentation quality."""

    assessments: list[DocSectionAssessment] = Field(default_factory=list)
    quality_summary: str = Field(
        default="",
        description="Overall assessment of documentation quality",
    )


class LLMCrossRef(BaseModel):
    """Schema for LLM to produce coverage mapping."""

    coverage_map: list[CoverageMapping] = Field(default_factory=list)
    deprecation_notices: list[DeprecationNotice] = Field(default_factory=list)
    coverage_summary: str = ""


class LLMFeatureMap(BaseModel):
    """Schema for LLM to identify and describe high-level features."""

    features: list[Feature] = Field(default_factory=list)
    feature_summary: str = Field(
        default="",
        description="Overall summary of the features and themes in this codebase",
    )


class LLMGeneratedDocs(BaseModel):
    """Schema for LLM to generate documentation."""

    sections: list[GeneratedSection] = Field(default_factory=list)
    overview: str = Field(default="", description="Architecture overview paragraph")
