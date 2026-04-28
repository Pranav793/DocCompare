from __future__ import annotations

from pydantic import BaseModel, Field


class DocSection(BaseModel):
    """A single semantic chunk from a documentation file."""

    file_path: str
    header_path: list[str] = Field(
        default_factory=list,
        description="Hierarchy of headings, e.g. ['Getting Started', 'Installation']",
    )
    header_level: int = 0
    content: str = ""
    start_line: int = 0
    end_line: int = 0
    has_code_blocks: bool = False
    referenced_symbols: list[str] = Field(
        default_factory=list,
        description="Code symbol names mentioned in this section",
    )


class DocFileMap(BaseModel):
    """Parsed representation of a single documentation file."""

    file_path: str
    sections: list[DocSection] = Field(default_factory=list)
    raw_content: str = Field(default="", exclude=True)


class DocMap(BaseModel):
    """Aggregated documentation across all parsed doc files."""

    root_path: str
    files: list[DocFileMap] = Field(default_factory=list)

    @property
    def all_sections(self) -> list[DocSection]:
        result: list[DocSection] = []
        for f in self.files:
            result.extend(f.sections)
        return result

    @property
    def all_referenced_symbols(self) -> set[str]:
        symbols: set[str] = set()
        for section in self.all_sections:
            symbols.update(section.referenced_symbols)
        return symbols
