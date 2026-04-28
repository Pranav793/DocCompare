from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, Field


class SymbolKind(str, Enum):
    FUNCTION = "function"
    METHOD = "method"
    CLASS = "class"
    MODULE = "module"


class Parameter(BaseModel):
    name: str
    type_annotation: str | None = None
    default: str | None = None


class Symbol(BaseModel):
    """A single code symbol extracted from source."""

    kind: SymbolKind
    name: str
    qualified_name: str = Field(
        description="Dot-separated path, e.g. 'MyClass.method_one'"
    )
    signature: str = Field(description="Full declaration line(s)")
    parameters: list[Parameter] = Field(default_factory=list)
    return_type: str | None = None
    docstring: str | None = None
    decorators: list[str] = Field(default_factory=list)
    start_line: int = 0
    end_line: int = 0
    children: list[Symbol] = Field(
        default_factory=list,
        description="Nested symbols, e.g. methods inside a class",
    )
    is_public: bool = True


class Import(BaseModel):
    module: str
    names: list[str] = Field(default_factory=list)
    is_from_import: bool = False


class CodeFileMap(BaseModel):
    """Structured representation of a single source file."""

    file_path: str
    language: str
    module_docstring: str | None = None
    imports: list[Import] = Field(default_factory=list)
    symbols: list[Symbol] = Field(default_factory=list)
    skeleton: str = Field(
        default="",
        description="Loppers-extracted skeleton (signatures + docstrings only)",
    )
    raw_source: str = Field(default="", exclude=True)

    @property
    def all_public_symbols(self) -> list[Symbol]:
        """Flatten nested symbols into a single list of public symbols."""
        result: list[Symbol] = []
        for sym in self.symbols:
            if sym.is_public:
                result.append(sym)
            for child in sym.children:
                if child.is_public:
                    result.append(child)
        return result


class CodeMap(BaseModel):
    """Aggregated code representation across all parsed files."""

    root_path: str
    files: list[CodeFileMap] = Field(default_factory=list)

    @property
    def all_public_symbols(self) -> list[Symbol]:
        result: list[Symbol] = []
        for f in self.files:
            result.extend(f.all_public_symbols)
        return result
