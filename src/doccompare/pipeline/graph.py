"""LangGraph pipeline: orchestrates multi-agent analysis.

Nodes:
  parse_and_index -> code_architect -> [feature_mapper, doc_analyst] -> cross_reference -> synthesize

The feature_mapper and doc_analyst can run sequentially (feature_mapper depends
on code_architect output; doc_analyst only needs call_graph + doc_map).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from doccompare.models.call_graph import CallGraph
from doccompare.models.code_map import CodeMap
from doccompare.models.doc_map import DocMap
from doccompare.models.reports import (
    CodeAnalysisReport,
    CrossRefReport,
    DocAnalysisReport,
    FeatureMapReport,
    FinalReport,
)

logger = logging.getLogger(__name__)


class PipelineState(TypedDict, total=False):
    """Shared state flowing through the LangGraph pipeline."""

    code_map: CodeMap
    doc_map: DocMap
    call_graph: CallGraph
    vector_store_path: str
    use_llm: bool
    max_doc_symbols: int

    code_analysis: CodeAnalysisReport | None
    doc_analysis: DocAnalysisReport | None
    feature_map: FeatureMapReport | None
    cross_ref: CrossRefReport | None
    final_report: FinalReport | None


# ---------------------------------------------------------------------------
# Node implementations
# ---------------------------------------------------------------------------

def parse_and_index_node(state: PipelineState) -> dict[str, Any]:
    """Build call graph and index everything into ChromaDB."""
    from rich.console import Console
    c = Console(stderr=True)

    code_map = state["code_map"]
    doc_map = state["doc_map"]
    vs_path = state.get("vector_store_path", "")

    c.print("  [dim]Building call graph...[/dim]")
    from doccompare.analyzers.call_graph import build_call_graph
    call_graph = build_call_graph(code_map)
    c.print(
        f"  Call graph: {len(call_graph.edges)} edges, "
        f"{len(call_graph.entry_points)} entry points, "
        f"{len(call_graph.unreachable)} unreachable"
    )

    c.print("  [dim]Indexing into vector store...[/dim]")
    from doccompare.knowledge.vector_store import VectorStore
    vs = VectorStore(persist_path=vs_path if vs_path else None)
    code_count = vs.index_code(code_map, call_graph)
    doc_count = vs.index_docs(doc_map)
    c.print(f"  Indexed {code_count} code symbols + {doc_count} doc sections")

    return {"call_graph": call_graph}


def code_architect_node(state: PipelineState) -> dict[str, Any]:
    """Run the Code Architect agent."""
    from rich.console import Console
    c = Console(stderr=True)
    c.print("\n  [bold cyan]Agent: Code Architect[/bold cyan]")

    from doccompare.knowledge.vector_store import VectorStore
    from doccompare.pipeline.agents.code_architect import run_code_architect

    vs_path = state.get("vector_store_path", "")
    vs = VectorStore(persist_path=vs_path if vs_path else None)

    result = asyncio.run(run_code_architect(
        state["code_map"],
        state["call_graph"],
        vs,
    ))

    c.print(f"  Classified {len(result.classifications)} symbols")
    return {"code_analysis": result}


def feature_mapper_node(state: PipelineState) -> dict[str, Any]:
    """Run the Feature Mapper agent."""
    from rich.console import Console
    c = Console(stderr=True)
    c.print("\n  [bold cyan]Agent: Feature Mapper[/bold cyan]")

    from doccompare.knowledge.vector_store import VectorStore
    from doccompare.pipeline.agents.feature_mapper import run_feature_mapper

    vs_path = state.get("vector_store_path", "")
    vs = VectorStore(persist_path=vs_path if vs_path else None)

    result = asyncio.run(run_feature_mapper(
        state["code_map"],
        state["code_analysis"],
        state["doc_map"],
        state["call_graph"],
        vs,
    ))

    c.print(
        f"  Identified {len(result.features)} features, "
        f"{len(result.undocumented_features)} undocumented"
    )
    return {"feature_map": result}


def doc_analyst_node(state: PipelineState) -> dict[str, Any]:
    """Run the Doc Analyst agent."""
    from rich.console import Console
    c = Console(stderr=True)
    c.print("\n  [bold cyan]Agent: Doc Analyst[/bold cyan]")

    from doccompare.knowledge.vector_store import VectorStore
    from doccompare.pipeline.agents.doc_analyst import run_doc_analyst

    vs_path = state.get("vector_store_path", "")
    vs = VectorStore(persist_path=vs_path if vs_path else None)

    result = asyncio.run(run_doc_analyst(
        state["doc_map"],
        state["call_graph"],
        vs,
    ))

    c.print(
        f"  Assessed {result.total_sections} sections: "
        f"{result.good_count} good, {result.thin_count} thin, {result.stale_count} stale"
    )
    return {"doc_analysis": result}


def cross_reference_node(state: PipelineState) -> dict[str, Any]:
    """Run the Cross-Reference agent."""
    from rich.console import Console
    c = Console(stderr=True)
    c.print("\n  [bold cyan]Agent: Cross-Reference[/bold cyan]")

    from doccompare.knowledge.vector_store import VectorStore
    from doccompare.pipeline.agents.cross_ref import run_cross_reference

    vs_path = state.get("vector_store_path", "")
    vs = VectorStore(persist_path=vs_path if vs_path else None)

    result = asyncio.run(run_cross_reference(
        state["code_analysis"],
        state["doc_analysis"],
        vs,
        feature_map=state.get("feature_map"),
    ))

    c.print(
        f"  {len(result.priority_gaps)} gaps found, "
        f"{len(result.deprecation_notices)} deprecation notices"
    )
    return {"cross_ref": result}


def synthesize_node(state: PipelineState) -> dict[str, Any]:
    """Run the Synthesis agent."""
    from rich.console import Console
    c = Console(stderr=True)
    c.print("\n  [bold cyan]Agent: Synthesis[/bold cyan]")

    from doccompare.knowledge.vector_store import VectorStore
    from doccompare.pipeline.agents.synthesizer import run_synthesizer

    vs_path = state.get("vector_store_path", "")
    vs = VectorStore(persist_path=vs_path if vs_path else None)

    max_doc = state.get("max_doc_symbols", 40)
    result = asyncio.run(run_synthesizer(
        state["cross_ref"],
        state["code_map"],
        vs,
        max_to_document=max_doc,
        feature_map=state.get("feature_map"),
    ))

    c.print(f"  Generated {result.sections_generated} sections")
    return {"final_report": result}


def skip_llm_node(state: PipelineState) -> dict[str, Any]:
    """When LLM is disabled, produce heuristic-only reports."""
    from rich.console import Console
    c = Console(stderr=True)
    c.print("  [dim]LLM disabled — running heuristic-only analysis[/dim]")

    from doccompare.knowledge.vector_store import VectorStore
    from doccompare.pipeline.agents.code_architect import _pre_classify, _heuristic_fallback
    from doccompare.pipeline.agents.doc_analyst import _heuristic_assessment
    from doccompare.pipeline.agents.cross_ref import _heuristic_cross_ref
    from doccompare.pipeline.agents.feature_mapper import (
        _cluster_features, heuristic_feature_map,
    )

    vs_path = state.get("vector_store_path", "")
    vs = VectorStore(persist_path=vs_path if vs_path else None)

    # Code architect — heuristic
    confident, ambiguous = _pre_classify(state["code_map"], state["call_graph"])
    code_report = _heuristic_fallback(confident, ambiguous, state["call_graph"])

    # Doc analyst — heuristic
    doc_report = _heuristic_assessment(state["doc_map"], state["call_graph"])

    # Feature mapper — heuristic
    candidates = _cluster_features(state["code_map"], code_report, state["call_graph"])
    doc_matches: dict[str, list[dict]] = {}
    for cand in candidates[:25]:
        query = f"{cand['name']} {' '.join(cand['entry_points'][:3])}"
        results = vs.find_related_docs(query, n_results=3)
        doc_matches[cand["name"]] = [r for r in results if r.get("distance", 1.0) < 0.65]
    feature_report = heuristic_feature_map(candidates, doc_matches)

    # Cross-reference — heuristic
    important = [
        cls for cls in code_report.classifications
        if cls.importance.value in ("critical", "important")
    ]
    vector_matches: dict[str, list[dict]] = {}
    for cls in important:
        matches = vs.find_docs_for_symbol(cls.qualified_name, n_results=3)
        if matches and matches[0].get("distance", 1.0) < 0.7:
            vector_matches[cls.qualified_name] = matches
        else:
            vector_matches[cls.qualified_name] = []

    cross_ref = _heuristic_cross_ref(code_report, doc_report, vector_matches)

    return {
        "code_analysis": code_report,
        "doc_analysis": doc_report,
        "feature_map": feature_report,
        "cross_ref": cross_ref,
        "final_report": FinalReport(
            architecture_overview="Heuristic analysis (LLM disabled)",
            features=feature_report.features,
            generated_sections=[],
            deprecation_notices=cross_ref.deprecation_notices,
            coverage_summary=cross_ref.coverage_summary,
            total_symbols_analyzed=len(cross_ref.coverage_map),
            features_found=len(feature_report.features),
            undocumented_features=len(feature_report.undocumented_features),
            summary="Heuristic-only analysis complete. Enable LLM for documentation generation.",
        ),
    }


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

def _should_use_llm(state: PipelineState) -> str:
    if state.get("use_llm", True):
        return "agents"
    return "skip_llm"


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------

def build_pipeline() -> StateGraph:
    """Build and compile the LangGraph pipeline."""
    graph = StateGraph(PipelineState)

    graph.add_node("parse_and_index", parse_and_index_node)
    graph.add_node("code_architect", code_architect_node)
    graph.add_node("feature_mapper", feature_mapper_node)
    graph.add_node("doc_analyst", doc_analyst_node)
    graph.add_node("cross_reference", cross_reference_node)
    graph.add_node("synthesize", synthesize_node)
    graph.add_node("skip_llm", skip_llm_node)

    graph.set_entry_point("parse_and_index")

    graph.add_conditional_edges(
        "parse_and_index",
        _should_use_llm,
        {"agents": "code_architect", "skip_llm": "skip_llm"},
    )

    graph.add_edge("code_architect", "feature_mapper")
    graph.add_edge("feature_mapper", "doc_analyst")
    graph.add_edge("doc_analyst", "cross_reference")
    graph.add_edge("cross_reference", "synthesize")
    graph.add_edge("synthesize", END)
    graph.add_edge("skip_llm", END)

    return graph


def run_pipeline(
    code_map: CodeMap,
    doc_map: DocMap,
    use_llm: bool = True,
    max_doc_symbols: int = 40,
    vector_store_path: str = "",
) -> FinalReport:
    """Run the complete multi-agent pipeline and return the FinalReport."""
    graph = build_pipeline()
    app = graph.compile()

    initial_state: PipelineState = {
        "code_map": code_map,
        "doc_map": doc_map,
        "use_llm": use_llm,
        "max_doc_symbols": max_doc_symbols,
        "vector_store_path": vector_store_path,
        "code_analysis": None,
        "doc_analysis": None,
        "feature_map": None,
        "cross_ref": None,
        "final_report": None,
    }

    result = app.invoke(initial_state)
    return result["final_report"]
