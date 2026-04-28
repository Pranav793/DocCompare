# doccompare

Multi-agent documentation analysis and generation pipeline. Parses source code with tree-sitter ASTs, builds a call graph to understand what code is actually used, indexes everything into a local vector database for semantic search, then runs specialized LLM agents to classify symbols, map high-level features, assess documentation quality, detect dead code, and generate targeted documentation for the gaps that matter — at both the symbol level and the feature level.

## Features

- **Multi-agent pipeline** — five specialized LLM agents (Code Architect, Feature Mapper, Doc Analyst, Cross-Reference, Synthesis) orchestrated via LangGraph
- **Feature-level analysis** — automatically identifies high-level features (e.g., "Authentication", "Payment Processing") by clustering related symbols via call graph traces and directory structure, then checks if those features have documentation
- **Call graph analysis** — traces function calls across files to detect dead code, deprecated flows, and unreachable symbols
- **Interactive call graph visualization** — D3.js force-directed graph with search, zoom-to-node, filters, and clickable details
- **Semantic search** — ChromaDB vector store indexes code and docs for intelligent matching (runs locally, no API cost)
- **Dead code detection** — symbols not reachable from any entry point are flagged as deprecated/dead
- **Smart prompt sizing** — pre-classifies obvious symbols heuristically, only sends ambiguous cases to the LLM (keeps prompts under ~4k tokens even for 500+ symbol codebases)
- **Multi-language** — Python, JavaScript, TypeScript, TSX, Go, Rust, Java via tree-sitter
- **Frontend-aware** — understands React components, JSX usage, custom hooks, Next.js pages, Express routes
- **Auto-discovery** — point it at a repo and it finds source code + docs automatically
- **Config file** — `doccompare.yaml` stores all settings (paths, model, output format)
- **Rich output** — colored terminal tables, markdown files, and self-contained HTML reports
- **Cached indexing** — ChromaDB index persists in `.doccompare/chroma/` for fast re-runs

## Quick Start

```bash
# Install globally with pipx (recommended — keeps it isolated)
pipx install .

# Or install with pip
pip install .

# Set your API key (only needed for LLM features)
export OPENAI_API_KEY=sk-proj-...

# Go to any repo and run the full pipeline
cd /path/to/your/repo
doccompare run

# Or run without LLM (heuristic-only analysis — still builds call graph + vector index)
doccompare run --no-llm

# Visualize the call graph interactively
doccompare graph
```

### Optional: config file

```bash
# Create a doccompare.yaml with auto-discovered paths
doccompare init .

# Edit the config, then run
doccompare run
```

## Commands

### `doccompare run`

The main command. Runs the full multi-agent pipeline: parse → call graph → vector index → agent analysis → doc generation.

```
doccompare run [REPO]
  --output, -o PATH         Output directory (default: doccompare_output)
  --no-llm                  Skip all LLM calls, heuristic-only analysis
  --api-key TEXT            LLM API key (overrides env)
  --model, -m TEXT          LLM model (overrides config)
  --config, -c TEXT         Path to doccompare.yaml
  --rebuild-index           Force re-index into ChromaDB (ignores cache)
  --skip-dead-code          Don't flag unreachable symbols as dead code
  --doc-repo TEXT           GitHub URL for a remote documentation repo
  --doc-repo-branch TEXT    Branch to use for the remote doc repo
  --verbose, -v             Debug logging
```

**What it does:**

1. **Parse** — tree-sitter ASTs for code, chunkana for docs
2. **Call graph** — traces calls across files, detects entry points, computes reachability
3. **Vector index** — indexes all symbols and doc sections into ChromaDB
4. **Code Architect agent** — pre-classifies obvious cases (tests, clear dead code, hub functions) heuristically, sends only ambiguous symbols to the LLM for intelligent classification
5. **Feature Mapper agent** — clusters related symbols into high-level features using call graph traces, directory grouping, and naming patterns, then checks if existing documentation covers each feature
6. **Doc Analyst agent** — assesses each doc section: good / thin / stale / documents_dead_code
7. **Cross-Reference agent** — maps code ↔ docs semantically, finds coverage gaps at both the symbol and feature level
8. **Synthesis agent** — generates feature-level documentation first (comprehensive guides for undocumented features), then symbol-level docs for remaining gaps
9. **Output** — terminal tables + markdown + HTML reports

### `doccompare graph`

Visualize the call graph as an interactive D3.js HTML page.

```
doccompare graph [REPO]
  --output, -o PATH         Output HTML file
  --config, -c TEXT         Path to doccompare.yaml
  --verbose, -v
```

**Viewing the graph:**

The generated HTML file loads D3.js from a CDN, so it needs to be served over HTTP rather than opened directly as a `file://` URL. The easiest way:

```bash
cd doccompare_output && python -m http.server 8010
# Then open http://localhost:8010/call_graph.html in your browser
```

**Graph features:**

- **Bigger, color-coded nodes** — orange for entry points, green for reachable, red for unreachable; size scales with fan-in
- **Live search with dropdown** — type to search, see a dropdown of matches with colored dots; arrow keys + Enter to navigate
- **Auto-zoom** — searching auto-zooms to fit all matching nodes; clicking a result flies to that node
- **Hover to explore** — hover any node to see its connections; non-connected nodes dim out
- **Click for details** — click a node to see callers, callees, file, kind, fan-in/fan-out; callers and callees are clickable links
- **Sidebar** — unreachable symbols listed by file; click any to zoom directly to it
- **Filters** — toggle entry points, reachable, unreachable; show/hide all labels

### `doccompare analyze`

Gap analysis only — compares code against docs to find undocumented symbols.

```
doccompare analyze [CODE_PATH] [DOCS_PATH]
  --output, -o PATH         Output directory
  --no-llm                  Heuristic-only (no API key needed)
  --api-key TEXT            LLM API key
  --model, -m TEXT          LLM model
  --config, -c TEXT         Config file path
  --verbose, -v
```

### `doccompare drift`

Drift detection — compares two git refs to find documentation that's gone stale.

```
doccompare drift [DOCS_PATH]
  --repo, -r PATH           Git repo path
  --old TEXT                Old branch/commit/tag (default: main)
  --new TEXT                New branch/commit/tag (default: HEAD)
  --output, -o PATH         Output directory
  --config, -c TEXT         Config file path
  --verbose, -v
```

### `doccompare generate`

Generate improved documentation for identified gaps.

```
doccompare generate [CODE_PATH] [DOCS_PATH]
  --output, -o PATH         Output directory
  --api-key TEXT            LLM API key
  --model, -m TEXT          LLM model
  --config, -c TEXT         Config file path
  --verbose, -v
```

### `doccompare init`

Create a `doccompare.yaml` config file with auto-discovered paths.

```
doccompare init [PATH]
```

### `doccompare clean`

Remove generated config, output directory, and ChromaDB cache.

```
doccompare clean [PATH]
  --yes, -y                 Skip confirmation prompt
```

## Configuration

### Config file (`doccompare.yaml`)

Run `doccompare init .` to generate one, or create it manually:

```yaml
repo: .
source_paths:
  - src/
  - frontend/
doc_paths:
  - docs/
  - README.md
doc_repo:
  url: https://github.com/yourorg/your-docs-repo   # remote documentation repo
  branch: main                                       # branch to use (default: repo default)
git:
  old_ref: main
  new_ref: HEAD
llm:
  model: gpt-4o-mini        # any litellm-supported model
  temperature: 0.2
  max_concurrency: 5
  timeout: 180               # seconds per LLM call
  max_doc_symbols: 40        # max symbols to generate docs for
  enabled: true              # false for heuristic-only
output:
  directory: doccompare_output
  formats:
    - markdown
    - html
    - terminal
```

### Remote documentation repo

If your documentation lives in a separate GitHub repository, you can point doccompare at it directly — no manual cloning required.

**Via CLI flags:**

```bash
doccompare run --doc-repo https://github.com/AnyLog-co/documentation
doccompare run --doc-repo https://github.com/AnyLog-co/documentation --doc-repo-branch main
```

**Via config file:**

```yaml
doc_repo:
  url: https://github.com/AnyLog-co/documentation
  branch: main
```

The remote repo is shallow-cloned into `.doccompare/repos/` on first run and updated with `git pull` on subsequent runs. This works alongside local `doc_paths` — documentation from both sources is merged together.

Run `doccompare clean` to remove the cached clone.

### Environment variables

```bash
OPENAI_API_KEY=sk-proj-...       # or ANTHROPIC_API_KEY, GEMINI_API_KEY
DOCCOMPARE_MODEL=gpt-4o-mini    # overrides config file
DOCCOMPARE_MAX_CONCURRENCY=5
DOCCOMPARE_TEMPERATURE=0.2
```

### Priority order

CLI flags > environment variables > `doccompare.yaml` > defaults

### API key setup

doccompare uses [litellm](https://docs.litellm.ai/) under the hood, so any supported provider works. Set the appropriate key:

| Provider | Environment Variable | Model String |
|----------|---------------------|-------------|
| OpenAI | `OPENAI_API_KEY` | `gpt-4o-mini`, `gpt-4o` |
| Anthropic | `ANTHROPIC_API_KEY` | `claude-sonnet-4-20250514`, `claude-3-haiku-20240307` |
| Google | `GEMINI_API_KEY` | `gemini/gemini-pro` |

You can also pass it inline: `doccompare run --api-key sk-proj-...`

## Output

Running `doccompare run` produces:

| File | Description |
|------|-------------|
| Terminal output | Colored tables with features, symbol classifications, deprecation notices, coverage summary |
| `doccompare_output/analysis_report.md` | Full markdown report |
| `doccompare_output/analysis_report.html` | Self-contained HTML report (open in browser) |

Running `doccompare graph` produces:

| File | Description |
|------|-------------|
| `doccompare_output/call_graph.html` | Interactive D3.js call graph visualization |

The report includes:

- **Feature map** — table of identified features with documentation status and gap descriptions
- **Undocumented feature details** — key symbols, files, and entry points for each undocumented feature
- **Architecture overview** — LLM-generated summary of the codebase structure
- **Coverage summary** — which symbols and features are documented vs. not
- **Deprecation notices** — documentation that covers dead/unreachable code
- **Generated feature documentation** — comprehensive guides for undocumented features
- **Generated symbol documentation** — new docs for priority symbol-level gaps, organized by topic

## Architecture

```
Repo (auto-discovered or from config)
  │
  ├─ Code Parser (tree-sitter AST + loppers skeletons)
  │    → CodeMap: files → symbols (functions, classes, methods)
  │
  ├─ Doc Parser (chunkana markdown chunking)
  │    → DocMap: files → sections with header paths + symbol refs
  │
  ├─ Call Graph Builder (tree-sitter call extraction + BFS reachability)
  │    → CallGraph: edges, entry points, reachable/unreachable sets
  │
  └─ Vector Indexer (ChromaDB, all-MiniLM-L6-v2 embeddings)
       → code_chunks + doc_chunks collections
  │
  ▼
Multi-Agent Pipeline (LangGraph StateGraph)
  │
  ├─ Code Architect Agent
  │    Pre-classifies obvious cases heuristically (tests, clear dead code,
  │    entry points, hub functions), sends only ambiguous symbols to LLM.
  │    Classifies: critical / important / utility / deprecated / dead_code
  │
  ├─ Feature Mapper Agent
  │    Clusters symbols into features via entry-point traces, directory
  │    grouping, and naming patterns. Checks doc coverage per feature.
  │    Output: feature map with documented/undocumented status
  │
  ├─ Doc Analyst Agent
  │    Assesses doc quality: good / thin / stale / documents_dead_code
  │
  ├─ Cross-Reference Agent
  │    Semantic code↔doc mapping, finds gaps at symbol AND feature level
  │
  └─ Synthesis Agent
       Phase 1: generates feature-level docs (comprehensive guides)
       Phase 2: generates symbol-level docs for remaining gaps
  │
  ▼
Output: terminal tables + markdown + HTML reports + call graph visualization
```

### Feature Detection

The Feature Mapper uses three strategies to identify high-level features:

1. **Entry point tracing** — follows the call graph from each entry point through its transitive callees. Each trace represents an actual workflow (e.g., login route → auth middleware → token generation → user lookup = "Authentication").

2. **Directory clustering** — symbols in the same directory subtree get grouped (e.g., everything in `payments/` = "Payment Processing"). Used as a fallback for symbols not covered by call graph traces.

3. **Naming pattern recognition** — common patterns in directory and symbol names are mapped to feature labels (e.g., `auth`, `cart`, `checkout`, `notification`, `search`, etc.).

Overlapping clusters are merged, and the LLM reviews candidates to refine names, write descriptions, and determine documentation coverage.

### Entry Point Detection

The call graph understands entry points per language:

| Language | Entry Point Patterns |
|----------|---------------------|
| Python | `@app.route`, `@router.post`, `@click.command`, `main()` |
| JS/TS/React | Exported PascalCase components, Next.js pages/routes, Express `.get()/.post()` |
| Go | `main()`, `HandleXxx()`, `ServeXxx()` |
| Java | `main()`, `@GetMapping`, `@PostMapping`, `@RequestMapping` |

### JSX Component Tracking

In React/TSX codebases, `<MyComponent />` is tracked as a function call. This means:
- A component that nothing renders is flagged as dead code
- A shared component rendered by many others gets a high fan-in score
- Custom hooks (`useXxx`) used by multiple components are flagged as important

### Smart Prompt Sizing

The Code Architect agent uses a two-pass strategy to keep LLM prompts small:

1. **Pre-classify** obvious cases heuristically (no LLM): tests, entry points with fan-out, isolated dead code (zero callers + zero callees + unreachable), high fan-in hubs
2. **Send only ambiguous symbols** to the LLM (capped at 80), with compact metadata tags instead of full signatures

This reduces prompts from ~25k tokens to ~2-4k tokens even for 500+ symbol codebases. The same capping approach is applied to the Doc Analyst (50 sections max) and Cross-Reference (30 critical + 20 important symbols max) agents.

## Performance

The multi-agent approach with heuristic pre-classification is fast:

| Phase | Time | LLM Calls |
|-------|------|-----------|
| Parse + Call Graph + Index | ~10-30s (cached after first run) | 0 |
| Code Architect (pre-classify + LLM) | ~10-20s | 1 |
| Feature Mapper | ~10-15s | 1 |
| Doc Analyst | ~10-20s | 1 |
| Cross-Reference | ~10-20s | 1 |
| Synthesis (features + symbols) | ~30-60s | 2-8 |
| **Total** | **~1-2.5 minutes** | **~6-12** |

Compared to the previous approach of sending every symbol to the LLM individually (83+ calls, 20+ minutes).

## Development

```bash
pip install -e ".[dev]"
# Or with pipx (editable)
pipx install -e ".[dev]"

pytest
ruff check src/
```
