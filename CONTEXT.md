# doccompare — Full Project Context

This document is a comprehensive technical context file for the `doccompare` project. It is designed to be fed to an LLM to provide full understanding of the codebase, architecture, decisions, and current state.

## What This Project Is

`doccompare` is a CLI tool that analyzes a codebase and its existing documentation, identifies gaps (undocumented features, undocumented symbols, stale docs, docs covering dead code), and generates targeted documentation to fill those gaps. It uses a multi-agent LLM pipeline orchestrated by LangGraph, backed by a local ChromaDB vector database and tree-sitter AST parsing.

The tool works on multi-language codebases (Python, JavaScript, TypeScript, TSX, Go, Rust, Java) and is frontend-aware (React components, JSX, custom hooks, Next.js pages, Express routes).

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Language | Python 3.11+ |
| CLI | Typer + Rich |
| Code parsing | tree-sitter (AST), loppers (code skeletons) |
| Doc parsing | chunkana (structure-aware Markdown chunking), regex fallback |
| Call graph | Custom tree-sitter AST walker + BFS reachability |
| Vector DB | ChromaDB (local, persistent, all-MiniLM-L6-v2 embeddings) |
| LLM | litellm (multi-provider) + instructor (structured Pydantic output) |
| Pipeline orchestration | LangGraph (StateGraph) |
| Data models | Pydantic v2 |
| Config | pydantic-settings + PyYAML + python-dotenv |
| Git | GitPython |
| Output | Rich terminal, Markdown files, self-contained HTML reports, D3.js graph viz |
| Package management | setuptools (pyproject.toml) |

## File Structure

```
src/doccompare/
├── cli.py                          # Typer CLI entry point (run, graph, analyze, drift, generate, init, clean)
├── config.py                       # ProjectConfig + load_config() from doccompare.yaml / env / defaults
├── discovery.py                    # Auto-discovers source_paths and doc_paths in a repo
├── repo_fetcher.py                 # Clone/update remote doc repos (GitHub URLs → .doccompare/repos/)
├── llm.py                          # llm_call() wrapper around litellm+instructor with retries/timeouts
│
├── models/
│   ├── code_map.py                 # CodeMap, CodeFile, CodeSymbol (parsed code representation)
│   ├── doc_map.py                  # DocMap, DocFile, DocSection (parsed docs representation)
│   ├── call_graph.py               # CallGraph, CallEdge (edges, entry_points, reachable, unreachable, fan_in, fan_out)
│   ├── analysis.py                 # GapReport, DriftReport, GenerationResult (legacy analyze/drift/generate models)
│   └── reports.py                  # All multi-agent pipeline models:
│                                   #   SymbolClassification, CodeAnalysisReport (Code Architect output)
│                                   #   DocSectionAssessment, DocAnalysisReport (Doc Analyst output)
│                                   #   CoverageMapping, DeprecationNotice, CrossRefReport (Cross-Ref output)
│                                   #   Feature, FeatureMapReport (Feature Mapper output)
│                                   #   GeneratedSection, FinalReport (Synthesis output)
│                                   #   LLMSymbolClassification, LLMDocAssessment, LLMCrossRef,
│                                   #   LLMFeatureMap, LLMGeneratedDocs (instructor schemas for LLM calls)
│
├── parsers/
│   ├── code_parser.py              # tree-sitter AST parsing → CodeMap (multi-language, JS imports, arrow fns)
│   ├── doc_parser.py               # chunkana/regex Markdown parsing → DocMap
│   └── git_differ.py               # GitPython diff between two refs
│
├── analyzers/
│   ├── call_graph.py               # build_call_graph(): AST call extraction, import resolution, entry point
│   │                               #   detection, BFS reachability. Multi-language (Python, JS/TS, Go, Java).
│   │                               #   Handles JSX component usage as calls. Filters builtins per language.
│   ├── gap_analyzer.py             # Legacy gap analysis (used by `analyze` command)
│   ├── codebase_graph.py           # Legacy codebase graph (used by `analyze` command)
│   ├── doc_generator.py            # Legacy doc generator (used by `generate` command)
│   └── drift_detector.py           # Drift detection (used by `drift` command)
│
├── knowledge/
│   └── vector_store.py             # VectorStore: ChromaDB wrapper with index_code(), index_docs(),
│                                   #   find_related_code(), find_related_docs(), find_docs_for_symbol()
│                                   #   Uses file_path:qualified_name:start_line for unique code IDs
│                                   #   Uses file_path:header_path:start_line:idx for unique doc IDs
│
├── pipeline/
│   ├── graph.py                    # LangGraph StateGraph: PipelineState, node functions, routing, build_pipeline()
│   │                               #   Flow: parse_and_index → code_architect → feature_mapper → doc_analyst
│   │                               #         → cross_reference → synthesize → END
│   │                               #   Alt:  parse_and_index → skip_llm → END (when --no-llm)
│   └── agents/
│       ├── code_architect.py       # Two-pass symbol classification:
│       │                           #   1. _pre_classify(): heuristically classify obvious cases (tests, entry
│       │                           #      points with fan-out, isolated dead code, high fan-in hubs)
│       │                           #   2. Send only ambiguous symbols to LLM (capped at 80)
│       │                           #   Fallback: _heuristic_fallback() if LLM fails
│       ├── feature_mapper.py       # Feature identification via three strategies:
│       │                           #   1. Entry point tracing (BFS from each entry point → workflow cluster)
│       │                           #   2. Directory clustering (symbols in same dir subtree)
│       │                           #   3. Naming pattern recognition (auth, cart, checkout, etc.)
│       │                           #   Overlapping clusters merged. LLM names/describes features + checks docs.
│       │                           #   Fallback: heuristic_feature_map()
│       ├── doc_analyst.py          # Assesses doc quality per section (good/thin/stale/documents_dead_code)
│       │                           #   Capped at 50 sections, 200-char content previews
│       ├── cross_ref.py            # Maps code↔docs semantically, finds symbol AND feature gaps
│       │                           #   Includes undocumented features as critical-priority gaps
│       │                           #   Capped at 30 critical + 20 important symbols
│       └── synthesizer.py          # Two-phase doc generation:
│                                   #   Phase 1: Feature-level docs (up to 10 undocumented features)
│                                   #   Phase 2: Symbol-level docs (grouped by file path, up to max_doc_symbols)
│
└── output/
    ├── terminal.py                 # Rich terminal output: print_final_report() with feature table,
    │                               #   deprecation notices, feature docs, symbol docs
    ├── report.py                   # Markdown renderer: render_final_report() with feature map table,
    │                               #   undocumented feature details, separated feature/symbol sections
    ├── html_report.py              # HTML renderer: render_final_report_html() with summary cards,
    │                               #   feature map table, undocumented feature details, styled sections
    ├── graph_viz.py                # Interactive D3.js call graph visualization:
    │                               #   - Nodes: 8-30px radius, color by group, sqrt fan-in scaling
    │                               #   - Search: live dropdown, auto-zoom to matches, keyboard nav
    │                               #   - Hover: dim non-connected, highlight edges
    │                               #   - Click: detail panel with clickable callers/callees
    │                               #   - Filters: toggle groups, show/hide labels
    │                               #   - D3 CDN with fallback + error message
    └── writer.py                   # File writer utilities
```

## Pipeline Flow (the `run` command)

```
1. CLI parses args, loads config (doccompare.yaml / env / defaults)
2. Auto-discover or resolve source_paths and doc_paths
3. Parse code → CodeMap (tree-sitter ASTs)
4. Parse docs → DocMap (chunkana Markdown chunking)
5. LangGraph pipeline starts:
   a. parse_and_index: build CallGraph + index into ChromaDB
   b. code_architect: classify symbols (heuristic pre-pass + LLM for ambiguous)
   c. feature_mapper: cluster symbols into features, check doc coverage
   d. doc_analyst: assess doc quality per section
   e. cross_reference: find symbol + feature gaps, deprecation notices
   f. synthesize: generate feature docs (phase 1) + symbol docs (phase 2)
6. Output FinalReport to terminal + markdown + HTML
```

## Key Design Decisions

### Smart Prompt Sizing (Code Architect)
The original approach sent all 524 symbols to the LLM in one prompt (~25k tokens), causing timeouts. The current two-pass approach:
1. Pre-classifies obvious cases heuristically: tests (regex), entry points with fan-out, isolated dead code (unreachable + zero fan-in + zero fan-out), high fan-in hubs (>=5)
2. Sends only ambiguous symbols to the LLM (capped at 80, prioritized by entry points → fan-in → reachability)
3. Same capping applied to Doc Analyst (50 sections) and Cross-Reference (30 critical + 20 important)

This reduced prompts from ~25k to ~2-4k tokens.

### Feature-Level Analysis
Symbol-level analysis alone misses high-level concepts. The Feature Mapper identifies features by:
- **Entry point tracing**: BFS from each entry point through call edges → workflow cluster. Overlapping traces (>50% overlap) are merged.
- **Directory clustering**: Symbols in the same directory subtree get grouped. Only used for symbols not already in a call graph trace.
- **Naming patterns**: Common terms (auth, payment, cart, admin, etc.) are mapped to human-readable feature names.

Features are checked against existing docs via vector similarity (threshold 0.65). Undocumented features become critical-priority gaps in the Cross-Reference report and get comprehensive guide-style documentation from the Synthesizer.

### Call Graph Edge Filtering
D3.js `forceLink` silently produces NaN coordinates when a link references a node ID that doesn't exist. Call edges can reference external imports/builtins not in the public symbol set. Fix: filter edges to only include pairs where both caller and callee are in the node set.

### ChromaDB ID Uniqueness
Early versions had `DuplicateIDError` because qualified names alone aren't unique across files. Fixed by using `md5(file_path:qualified_name:start_line)` for code and `md5(file_path:header_path:start_line:idx)` for docs, plus a `seen_ids` safety set.

### D3.js Graph Visualization
Must be served over HTTP (not `file://`) because it loads D3.js from a CDN. Includes a fallback CDN (jsdelivr) and an error message if neither loads. All JavaScript is in a single `<script>` block to avoid cross-block function reference issues.

## Data Models (key ones)

### CodeMap / CodeSymbol
```
CodeMap.files: list[CodeFile]
CodeFile.file_path, .language, .all_public_symbols: list[CodeSymbol]
CodeSymbol.name, .qualified_name, .kind (function/class/method), .signature, .docstring, .start_line
```

### CallGraph
```
CallGraph.edges: list[CallEdge(caller, callee, file_path, line)]
CallGraph.entry_points: list[str]     # detected entry points
CallGraph.reachable: list[str]        # reachable from entry points via BFS
CallGraph.unreachable: list[str]      # public symbols not reachable
CallGraph.fan_in: dict[str, int]      # callee → number of unique callers
CallGraph.fan_out: dict[str, int]     # caller → number of unique callees
CallGraph.all_symbols: list[str]      # every public symbol
```

### Feature
```
Feature.name: str                      # "User Authentication"
Feature.description: str               # what this feature does
Feature.key_symbols: list[str]         # core symbols implementing it
Feature.files: list[str]               # files involved
Feature.entry_points: list[str]        # entry points into this feature
Feature.has_documentation: bool        # whether existing docs cover it
Feature.doc_sections: list[str]        # matching doc sections
Feature.doc_gap: str                   # what's missing
```

### FinalReport
```
FinalReport.architecture_overview: str
FinalReport.features: list[Feature]
FinalReport.generated_sections: list[GeneratedSection]  # .is_feature_doc distinguishes feature vs symbol docs
FinalReport.deprecation_notices: list[DeprecationNotice]
FinalReport.coverage_summary: str
FinalReport.total_symbols_analyzed, .features_found, .undocumented_features, .sections_generated: int
```

## CLI Commands

| Command | Purpose |
|---------|---------|
| `doccompare run [REPO]` | Full multi-agent pipeline (main command) |
| `doccompare graph [REPO]` | Interactive call graph visualization |
| `doccompare analyze [CODE] [DOCS]` | Gap analysis only (legacy) |
| `doccompare drift [DOCS]` | Git diff-based drift detection (legacy) |
| `doccompare generate [CODE] [DOCS]` | Generate docs for gaps (legacy) |
| `doccompare init [PATH]` | Create doccompare.yaml |
| `doccompare clean [PATH]` | Remove generated files + ChromaDB cache |

Key flags for `run`: `--no-llm`, `--api-key`, `--model`, `--rebuild-index`, `--skip-dead-code`, `--doc-repo`, `--doc-repo-branch`, `--verbose`

## Dependencies

Core: `tree-sitter` (+ language grammars), `loppers`, `chunkana`, `gitpython`, `litellm`, `instructor`, `pydantic>=2.0`, `pydantic-settings`, `typer[all]`, `rich`, `python-dotenv`, `pyyaml`, `langgraph`, `langchain-core`, `chromadb`

Dev: `pytest`, `pytest-asyncio`, `ruff`

## Known Issues / Edge Cases

- **LLM timeouts**: If prompts still exceed model limits on very large codebases, the agent falls back to heuristic classification automatically. Each agent has a heuristic fallback.
- **D3 graph requires HTTP server**: Opening the call graph HTML as `file://` may fail to load D3.js. Use `cd doccompare_output && python -m http.server 8010`.
- **ChromaDB first-run**: Initial indexing takes 10-30s. Subsequent runs use the cached `.doccompare/chroma/` directory.
- **tree-sitter language detection**: Based on file extension. `.tsx` files use the TypeScript TSX grammar.
- **Entry point detection**: Uses heuristic patterns (decorators, naming conventions, export analysis). May miss custom frameworks.
- **Call graph completeness**: Static analysis cannot resolve dynamic dispatch, `eval()`, or runtime-computed function names. The graph represents a best-effort static approximation.

## Remote Documentation Repo

If documentation lives in a separate GitHub repository, doccompare can fetch it automatically:
- Set `doc_repo.url` in `doccompare.yaml` or pass `--doc-repo <url>` on the CLI
- Optionally set `doc_repo.branch` or `--doc-repo-branch` (defaults to the repo's default branch)
- The repo is shallow-cloned (depth=1) into `.doccompare/repos/<owner>-<repo>/`
- On subsequent runs, the cached clone is updated with `git pull`
- Remote docs are merged with any local `doc_paths`

## Configuration Priority

CLI flags > environment variables (`OPENAI_API_KEY`, `DOCCOMPARE_MODEL`, etc.) > `doccompare.yaml` > built-in defaults

## How to Run

```bash
pip install .
export OPENAI_API_KEY=sk-proj-...
cd /path/to/any/repo
doccompare run                    # full pipeline
doccompare run --no-llm           # heuristic only (no API key needed)
doccompare graph                  # call graph visualization
```
