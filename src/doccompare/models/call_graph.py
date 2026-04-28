"""Call graph data model: edges, reachability, fan-in/fan-out."""

from __future__ import annotations

from pydantic import BaseModel, Field


class CallEdge(BaseModel):
    """A directed edge in the call graph: caller invokes callee."""

    caller: str = Field(description="Qualified name of the calling symbol")
    callee: str = Field(description="Qualified name (or best-guess) of the called symbol")
    file_path: str = ""
    line: int = 0


class CallGraph(BaseModel):
    """Full call graph for a codebase, with computed reachability."""

    edges: list[CallEdge] = Field(default_factory=list)
    entry_points: list[str] = Field(
        default_factory=list,
        description="Symbols detected as entry points (routes, CLI commands, main, etc.)",
    )
    reachable: list[str] = Field(
        default_factory=list,
        description="Symbols reachable from entry points via call edges",
    )
    unreachable: list[str] = Field(
        default_factory=list,
        description="Public symbols that exist but are not reachable from any entry point",
    )
    fan_in: dict[str, int] = Field(
        default_factory=dict,
        description="callee -> number of unique callers",
    )
    fan_out: dict[str, int] = Field(
        default_factory=dict,
        description="caller -> number of unique callees",
    )
    all_symbols: list[str] = Field(
        default_factory=list,
        description="Every public symbol in the codebase",
    )
