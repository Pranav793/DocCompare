"""CLI entry point using Typer.

Loads settings from doccompare.yaml (if present), then applies CLI overrides.
"""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.logging import RichHandler

app = typer.Typer(
    name="doccompare",
    help="LLM-powered documentation gap analysis and generation pipeline.",
    no_args_is_help=True,
)
console = Console()


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(message)s",
        handlers=[RichHandler(rich_tracebacks=True, show_path=False)],
        force=True,
    )


def _load_project_config(
    config: str | None,
    api_key: str | None = None,
    model: str | None = None,
) -> "ProjectConfig":  # noqa: F821
    import os
    from doccompare.config import load_config, set_config

    if api_key:
        os.environ["OPENAI_API_KEY"] = api_key

    cfg = load_config(config)
    if model:
        cfg.llm.model = model
    set_config(cfg)
    return cfg


def _resolve_doc_repo(cfg: "ProjectConfig") -> list[Path]:  # noqa: F821
    """If a remote doc repo is configured, clone/update it and return the local path."""
    from doccompare.repo_fetcher import fetch_doc_repo, is_git_url

    url = cfg.doc_repo.url
    if not url:
        return []
    if not is_git_url(url):
        console.print(f"  [yellow]Warning: doc_repo URL doesn't look like a GitHub URL: {url}[/yellow]")
        return []

    repo_root = Path(cfg.config_dir) / cfg.repo
    cache_root = repo_root / ".doccompare" / "repos"

    with console.status(f"[bold]Fetching doc repo: {url}[/bold]"):
        local_path = fetch_doc_repo(url, branch=cfg.doc_repo.branch, cache_root=cache_root)

    console.print(f"  [dim]Doc repo:[/dim] {url}")
    if cfg.doc_repo.branch:
        console.print(f"  [dim]Branch:[/dim]   {cfg.doc_repo.branch}")
    console.print(f"  [dim]Cached:[/dim]   {local_path}")
    return [local_path]


def _resolve_paths(
    cfg: "ProjectConfig",  # noqa: F821
    code_path: Path | None,
    docs_path: Path | None,
) -> tuple[list[Path], list[Path]]:
    """Resolve source and doc paths from CLI args, config, or auto-discovery."""
    from doccompare.discovery import discover_repo

    config_dir = Path(cfg.config_dir)

    # Source paths
    if code_path is not None:
        source_paths = [code_path.resolve()]
    elif cfg.source_paths:
        source_paths = [(config_dir / p).resolve() for p in cfg.source_paths]
    else:
        result = discover_repo(config_dir / cfg.repo)
        source_paths = result["source_paths"]

    # Doc paths
    if docs_path is not None:
        doc_paths = [docs_path.resolve()]
    elif cfg.doc_paths:
        doc_paths = [(config_dir / p).resolve() for p in cfg.doc_paths]
    else:
        result = discover_repo(config_dir / cfg.repo)
        doc_paths = result["doc_paths"]

    # Append remote doc repo if configured
    remote_docs = _resolve_doc_repo(cfg)
    if remote_docs:
        doc_paths.extend(remote_docs)

    return source_paths, doc_paths


def _parse_all_sources(source_paths: list[Path]) -> "CodeMap":  # noqa: F821
    from doccompare.parsers.code_parser import parse_directory
    from doccompare.models.code_map import CodeMap

    all_files = []
    root = str(source_paths[0]) if source_paths else "."
    for sp in source_paths:
        cm = parse_directory(sp)
        all_files.extend(cm.files)
    return CodeMap(root_path=root, files=all_files)


def _parse_all_docs(doc_paths: list[Path]) -> "DocMap":  # noqa: F821
    from doccompare.parsers.doc_parser import parse_doc_directory, parse_doc_file
    from doccompare.models.doc_map import DocMap

    all_files = []
    root = str(doc_paths[0]) if doc_paths else "."
    for dp in doc_paths:
        dp = dp.resolve()
        if dp.is_file():
            df = parse_doc_file(dp)
            df.file_path = dp.name
            for s in df.sections:
                s.file_path = dp.name
            all_files.append(df)
        elif dp.is_dir():
            dm = parse_doc_directory(dp)
            all_files.extend(dm.files)
    return DocMap(root_path=root, files=all_files)


def _write_outputs(
    content_md: str,
    content_html: str,
    filename_stem: str,
    output_dir: Path,
    formats: list[str],
) -> list[Path]:
    """Write report to all requested formats. Returns list of written paths."""
    from doccompare.output.writer import write_report

    written: list[Path] = []
    output_dir.mkdir(parents=True, exist_ok=True)
    if "markdown" in formats:
        p = write_report(content_md, output_dir / f"{filename_stem}.md")
        written.append(p)
    if "html" in formats:
        p = write_report(content_html, output_dir / f"{filename_stem}.html")
        written.append(p)
    return written


# ─── Commands ───────────────────────────────────────────────────────

@app.command()
def analyze(
    code_path: Path = typer.Argument(None, help="Path to source code (auto-discovered if omitted)"),
    docs_path: Path = typer.Argument(None, help="Path to docs (auto-discovered if omitted)"),
    output: Path = typer.Option(None, "--output", "-o", help="Output directory (overrides config)"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Skip LLM, heuristic only"),
    api_key: str = typer.Option(None, "--api-key", help="LLM API key (overrides env)"),
    model: str = typer.Option(None, "--model", "-m", help="LLM model (overrides config)"),
    config: str = typer.Option(None, "--config", "-c", help="Path to doccompare.yaml"),
    doc_repo: str = typer.Option(None, "--doc-repo", help="GitHub URL for remote documentation repo"),
    doc_repo_branch: str = typer.Option(None, "--doc-repo-branch", help="Branch to use for remote doc repo"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Analyze documentation gaps: compare source code against existing docs."""
    _setup_logging(verbose)
    cfg = _load_project_config(config, api_key=api_key, model=model)
    if no_llm:
        cfg.llm.enabled = False
    if doc_repo:
        cfg.doc_repo.url = doc_repo
    if doc_repo_branch:
        cfg.doc_repo.branch = doc_repo_branch

    source_paths, doc_paths = _resolve_paths(cfg, code_path, docs_path)
    output_dir = Path(output) if output else Path(cfg.output.directory)
    formats = cfg.output.formats

    console.print(f"  [dim]Source:[/dim] {', '.join(str(p) for p in source_paths)}")
    console.print(f"  [dim]Docs:[/dim]   {', '.join(str(p) for p in doc_paths)}")

    with console.status("[bold]Parsing source code..."):
        code_map = _parse_all_sources(source_paths)
    console.print(
        f"  Parsed [bold]{len(code_map.files)}[/bold] source files, "
        f"[bold]{len(code_map.all_public_symbols)}[/bold] public symbols"
    )

    with console.status("[bold]Parsing documentation..."):
        doc_map = _parse_all_docs(doc_paths)
    console.print(
        f"  Parsed [bold]{len(doc_map.files)}[/bold] doc files, "
        f"[bold]{len(doc_map.all_sections)}[/bold] sections"
    )

    from doccompare.analyzers.gap_analyzer import analyze_gaps_sync

    with console.status("[bold]Analyzing gaps..."):
        report = analyze_gaps_sync(code_map, doc_map, use_llm=cfg.llm.enabled)

    # Terminal output
    if "terminal" in formats:
        from doccompare.output.terminal import print_gap_report
        console.print()
        print_gap_report(report, console)

    # File outputs
    from doccompare.output.report import render_gap_report
    from doccompare.output.html_report import render_gap_report_html

    written = _write_outputs(
        render_gap_report(report),
        render_gap_report_html(report),
        "gap_report",
        output_dir,
        formats,
    )
    for p in written:
        console.print(f"  Written to [cyan]{p}[/cyan]")


@app.command()
def drift(
    docs_path: Path = typer.Argument(None, help="Path to docs (auto-discovered if omitted)"),
    repo: Path = typer.Option(None, "--repo", "-r", help="Git repo path"),
    old: str = typer.Option(None, "--old", help="Old branch/commit/tag"),
    new: str = typer.Option(None, "--new", help="New branch/commit/tag"),
    output: Path = typer.Option(None, "--output", "-o", help="Output directory"),
    config: str = typer.Option(None, "--config", "-c", help="Path to doccompare.yaml"),
    doc_repo: str = typer.Option(None, "--doc-repo", help="GitHub URL for remote documentation repo"),
    doc_repo_branch: str = typer.Option(None, "--doc-repo-branch", help="Branch to use for remote doc repo"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Detect documentation drift between two git refs."""
    _setup_logging(verbose)
    cfg = _load_project_config(config)
    if doc_repo:
        cfg.doc_repo.url = doc_repo
    if doc_repo_branch:
        cfg.doc_repo.branch = doc_repo_branch

    repo_path = Path(repo) if repo else Path(cfg.config_dir) / cfg.repo
    old_ref = old or cfg.git.old_ref
    new_ref = new or cfg.git.new_ref
    output_dir = Path(output) if output else Path(cfg.output.directory)
    formats = cfg.output.formats

    _, doc_paths = _resolve_paths(cfg, None, docs_path)
    console.print(f"  [dim]Repo:[/dim]  {repo_path}")
    console.print(f"  [dim]Refs:[/dim]  {old_ref}..{new_ref}")
    console.print(f"  [dim]Docs:[/dim]  {', '.join(str(p) for p in doc_paths)}")

    from doccompare.parsers.git_differ import diff_refs

    with console.status(f"[bold]Diffing {old_ref}..{new_ref}..."):
        change_set = diff_refs(repo_path, old_ref, new_ref)
    console.print(
        f"  [bold]{len(change_set.changed_files)}[/bold] changed files, "
        f"[bold]{len(change_set.symbol_changes)}[/bold] symbol changes"
    )

    with console.status("[bold]Parsing documentation..."):
        doc_map = _parse_all_docs(doc_paths)

    from doccompare.analyzers.drift_detector import detect_drift_sync

    with console.status("[bold]Detecting drift..."):
        report = detect_drift_sync(change_set, doc_map)

    if "terminal" in formats:
        from doccompare.output.terminal import print_drift_report
        console.print()
        print_drift_report(report, console)

    from doccompare.output.report import render_drift_report
    from doccompare.output.html_report import render_drift_report_html

    written = _write_outputs(
        render_drift_report(report),
        render_drift_report_html(report),
        "drift_report",
        output_dir,
        formats,
    )
    for p in written:
        console.print(f"  Written to [cyan]{p}[/cyan]")


@app.command()
def generate(
    code_path: Path = typer.Argument(None, help="Path to source code (auto-discovered if omitted)"),
    docs_path: Path = typer.Argument(None, help="Path to docs (auto-discovered if omitted)"),
    output: Path = typer.Option(None, "--output", "-o", help="Output directory"),
    api_key: str = typer.Option(None, "--api-key", help="LLM API key (overrides env)"),
    model: str = typer.Option(None, "--model", "-m", help="LLM model (overrides config)"),
    config: str = typer.Option(None, "--config", "-c", help="Path to doccompare.yaml"),
    doc_repo: str = typer.Option(None, "--doc-repo", help="GitHub URL for remote documentation repo"),
    doc_repo_branch: str = typer.Option(None, "--doc-repo-branch", help="Branch to use for remote doc repo"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Generate improved documentation for identified gaps."""
    _setup_logging(verbose)
    cfg = _load_project_config(config, api_key=api_key, model=model)
    if doc_repo:
        cfg.doc_repo.url = doc_repo
    if doc_repo_branch:
        cfg.doc_repo.branch = doc_repo_branch

    source_paths, doc_paths = _resolve_paths(cfg, code_path, docs_path)
    output_dir = Path(output) if output else Path(cfg.output.directory)
    formats = cfg.output.formats

    with console.status("[bold]Parsing source code..."):
        code_map = _parse_all_sources(source_paths)
    console.print(f"  Parsed [bold]{len(code_map.files)}[/bold] source files")

    with console.status("[bold]Parsing documentation..."):
        doc_map = _parse_all_docs(doc_paths)
    console.print(f"  Parsed [bold]{len(doc_map.files)}[/bold] doc files")

    from doccompare.analyzers.gap_analyzer import analyze_gaps_sync

    with console.status("[bold]Analyzing gaps..."):
        gap_report = analyze_gaps_sync(code_map, doc_map, use_llm=True)
    console.print(f"  Found [bold]{gap_report.undocumented_count}[/bold] undocumented symbols")

    from doccompare.analyzers.doc_generator import generate_docs_sync

    gen_result = generate_docs_sync(gap_report, code_map, max_to_document=cfg.llm.max_doc_symbols)

    if "terminal" in formats:
        from doccompare.output.terminal import print_generation_result
        console.print()
        print_generation_result(gen_result, console)

    from doccompare.output.report import render_generated_docs
    from doccompare.output.html_report import render_generated_docs_html

    written = _write_outputs(
        render_generated_docs(gen_result),
        render_generated_docs_html(gen_result),
        "generated_docs",
        output_dir,
        formats,
    )
    for p in written:
        console.print(f"  Written to [cyan]{p}[/cyan]")


@app.command()
def run(
    repo: Path = typer.Argument(None, help="Repo root (auto-discovered if omitted)"),
    output: Path = typer.Option(None, "--output", "-o", help="Output directory"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Skip all LLM calls"),
    api_key: str = typer.Option(None, "--api-key", help="LLM API key (overrides env)"),
    model: str = typer.Option(None, "--model", "-m", help="LLM model (overrides config)"),
    config: str = typer.Option(None, "--config", "-c", help="Path to doccompare.yaml"),
    rebuild_index: bool = typer.Option(False, "--rebuild-index", help="Force rebuild ChromaDB index"),
    skip_dead_code: bool = typer.Option(False, "--skip-dead-code", help="Don't flag unreachable symbols"),
    doc_repo: str = typer.Option(None, "--doc-repo", help="GitHub URL for remote documentation repo"),
    doc_repo_branch: str = typer.Option(None, "--doc-repo-branch", help="Branch to use for remote doc repo"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run the multi-agent pipeline: parse, analyze, cross-reference, generate docs."""
    _setup_logging(verbose)
    cfg = _load_project_config(config, api_key=api_key, model=model)
    if no_llm:
        cfg.llm.enabled = False
    if doc_repo:
        cfg.doc_repo.url = doc_repo
    if doc_repo_branch:
        cfg.doc_repo.branch = doc_repo_branch

    output_dir = Path(output) if output else Path(cfg.output.directory)
    formats = cfg.output.formats

    if repo:
        from doccompare.config import set_config
        cfg.repo = str(repo)
        set_config(cfg)

    source_paths, doc_paths = _resolve_paths(cfg, None, None)

    console.rule("[bold blue]doccompare — multi-agent pipeline[/bold blue]")
    console.print(f"  [dim]Source:[/dim] {', '.join(str(p) for p in source_paths)}")
    console.print(f"  [dim]Docs:[/dim]   {', '.join(str(p) for p in doc_paths)}")
    console.print(f"  [dim]LLM:[/dim]    {'enabled (' + cfg.llm.model + ')' if cfg.llm.enabled else 'disabled'}")
    console.print(f"  [dim]Output:[/dim] {output_dir}/")
    console.print()

    if cfg.llm.enabled:
        from doccompare.llm import print_llm_config
        print_llm_config()
        console.print()

    # ── Step 1: Parse ──
    console.rule("[bold]Step 1 — Parsing[/bold]")
    with console.status("[bold]Parsing source code..."):
        code_map = _parse_all_sources(source_paths)
    console.print(
        f"  {len(code_map.files)} source files, "
        f"{len(code_map.all_public_symbols)} public symbols"
    )

    with console.status("[bold]Parsing documentation..."):
        doc_map = _parse_all_docs(doc_paths)
    console.print(
        f"  {len(doc_map.files)} doc files, "
        f"{len(doc_map.all_sections)} sections"
    )

    # ── Step 2: Multi-agent pipeline ──
    console.rule("[bold]Step 2 — Multi-Agent Analysis[/bold]")

    # Set up vector store path
    repo_root = Path(cfg.config_dir) / cfg.repo
    vs_path = repo_root / ".doccompare" / "chroma"
    if rebuild_index and vs_path.exists():
        import shutil
        shutil.rmtree(vs_path)
        console.print("  [dim]Cleared existing vector index[/dim]")

    from doccompare.pipeline.graph import run_pipeline

    final_report = run_pipeline(
        code_map=code_map,
        doc_map=doc_map,
        use_llm=cfg.llm.enabled,
        max_doc_symbols=cfg.llm.max_doc_symbols,
        vector_store_path=str(vs_path),
    )

    # ── Step 3: Output ──
    console.rule("[bold]Step 3 — Output[/bold]")

    if "terminal" in formats:
        from doccompare.output.terminal import print_final_report
        print_final_report(final_report, console)

    from doccompare.output.report import render_final_report
    from doccompare.output.html_report import render_final_report_html

    written = _write_outputs(
        render_final_report(final_report),
        render_final_report_html(final_report),
        "analysis_report",
        output_dir,
        formats,
    )
    for p in written:
        console.print(f"  Written to [cyan]{p}[/cyan]")

    console.rule("[bold green]Done[/bold green]")
    console.print(f"  All reports in [cyan]{output_dir}/[/cyan]")


@app.command()
def init(
    path: Path = typer.Argument(".", help="Directory to create config in"),
) -> None:
    """Create a doccompare.yaml config file in the current directory."""
    target = (Path(path) / "doccompare.yaml").resolve()
    if target.exists():
        console.print(f"  [yellow]Config already exists at {target}[/yellow]")
        raise typer.Exit(1)

    from doccompare.discovery import discover_repo

    try:
        result = discover_repo(path)
        source_paths = [str(p.relative_to(Path(path).resolve())) for p in result["source_paths"]]
        doc_paths = [str(p.relative_to(Path(path).resolve())) for p in result["doc_paths"]]
    except Exception:
        source_paths = []
        doc_paths = []

    import yaml

    config = {
        "repo": ".",
        "source_paths": source_paths or ["src/"],
        "doc_paths": doc_paths or ["docs/", "README.md"],
        "doc_repo": {
            "url": "",
            "branch": "",
        },
        "git": {"old_ref": "main", "new_ref": "HEAD"},
        "llm": {
            "model": "gpt-4o-mini",
            "temperature": 0.2,
            "max_concurrency": 5,
            "enabled": True,
        },
        "output": {
            "directory": "doccompare_output",
            "formats": ["markdown", "html", "terminal"],
        },
    }

    with open(target, "w") as f:
        f.write("# doccompare configuration\n")
        f.write("# See: doccompare.yaml.example for full documentation\n\n")
        yaml.dump(config, f, default_flow_style=False, sort_keys=False)

    console.print(f"  Created [cyan]{target}[/cyan]")
    if source_paths:
        console.print(f"  Auto-discovered source: {', '.join(source_paths)}")
    if doc_paths:
        console.print(f"  Auto-discovered docs:   {', '.join(doc_paths)}")
    console.print("\n  Edit the file, then run [bold]doccompare run[/bold]")


@app.command()
def graph(
    repo: Path = typer.Argument(None, help="Repo root (auto-discovered if omitted)"),
    output: Path = typer.Option(None, "--output", "-o", help="Output HTML file"),
    config: str = typer.Option(None, "--config", "-c", help="Path to doccompare.yaml"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Visualize the call graph as an interactive HTML page."""
    _setup_logging(verbose)
    cfg = _load_project_config(config)

    if repo:
        from doccompare.config import set_config
        cfg.repo = str(repo)
        set_config(cfg)

    source_paths, _ = _resolve_paths(cfg, None, None)

    console.rule("[bold blue]doccompare — call graph visualization[/bold blue]")
    console.print(f"  [dim]Source:[/dim] {', '.join(str(p) for p in source_paths)}")
    console.print()

    with console.status("[bold]Parsing source code..."):
        code_map = _parse_all_sources(source_paths)
    console.print(
        f"  Parsed [bold]{len(code_map.files)}[/bold] source files, "
        f"[bold]{len(code_map.all_public_symbols)}[/bold] public symbols"
    )

    from doccompare.analyzers.call_graph import build_call_graph

    with console.status("[bold]Building call graph..."):
        call_graph = build_call_graph(code_map)
    console.print(
        f"  Call graph: [bold]{len(call_graph.edges)}[/bold] edges, "
        f"[bold cyan]{len(call_graph.entry_points)}[/bold cyan] entry points, "
        f"[bold green]{len(call_graph.reachable)}[/bold green] reachable, "
        f"[bold red]{len(call_graph.unreachable)}[/bold red] unreachable"
    )

    # Terminal breakdown
    from rich.table import Table
    from collections import Counter

    file_unreachable: Counter = Counter()
    file_total: Counter = Counter()
    sym_file: dict[str, str] = {}
    for f in code_map.files:
        for sym in f.all_public_symbols:
            file_total[f.file_path] += 1
            sym_file[sym.qualified_name] = f.file_path
    for name in call_graph.unreachable:
        fp = sym_file.get(name, "?")
        file_unreachable[fp] += 1

    # Show files with most unreachable
    if call_graph.unreachable:
        console.print()
        table = Table(title="Files with Most Unreachable Symbols", border_style="red")
        table.add_column("File", style="cyan")
        table.add_column("Unreachable", style="red", justify="right")
        table.add_column("Total", style="dim", justify="right")
        table.add_column("% Dead", justify="right")

        for fp, count in file_unreachable.most_common(20):
            total = file_total[fp]
            pct = count / total * 100 if total else 0
            pct_style = "bold red" if pct > 75 else "yellow" if pct > 50 else "dim"
            table.add_row(fp, str(count), str(total), f"[{pct_style}]{pct:.0f}%[/{pct_style}]")

        console.print(table)

    # Show entry point summary
    if call_graph.entry_points:
        console.print()
        ep_by_file: dict[str, list[str]] = {}
        for ep in call_graph.entry_points:
            fp = sym_file.get(ep, "?")
            ep_by_file.setdefault(fp, []).append(ep)

        table = Table(title="Entry Points by File", border_style="yellow")
        table.add_column("File", style="cyan")
        table.add_column("Entry Points", style="yellow", justify="right")
        table.add_column("Names")

        for fp in sorted(ep_by_file):
            names = ep_by_file[fp]
            preview = ", ".join(names[:4])
            if len(names) > 4:
                preview += f", ... (+{len(names) - 4})"
            table.add_row(fp, str(len(names)), preview)

        console.print(table)

    # Generate HTML
    from doccompare.output.graph_viz import render_call_graph_html

    html = render_call_graph_html(code_map, call_graph)
    out_path = Path(output) if output else Path(cfg.output.directory) / "call_graph.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html)

    console.print(f"\n  Interactive graph written to [cyan]{out_path}[/cyan]")
    console.print("  Open in a browser to explore.")


@app.command()
def clean(
    path: Path = typer.Argument(".", help="Directory to clean"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Remove doccompare.yaml and the output directory."""
    import shutil

    root = Path(path).resolve()
    config_file = root / "doccompare.yaml"
    config_file_alt = root / "doccompare.yml"

    # Also read the output directory name from the config if it exists
    output_dir_name = "doccompare_output"
    if config_file.is_file():
        try:
            import yaml
            with open(config_file) as f:
                raw = yaml.safe_load(f) or {}
            output_dir_name = raw.get("output", {}).get("directory", output_dir_name)
        except Exception:
            pass

    output_dir = root / output_dir_name
    chroma_dir = root / ".doccompare"

    targets: list[tuple[Path, str]] = []
    if config_file.is_file():
        targets.append((config_file, "config"))
    if config_file_alt.is_file():
        targets.append((config_file_alt, "config"))
    if output_dir.is_dir():
        targets.append((output_dir, "directory"))
    if chroma_dir.is_dir():
        targets.append((chroma_dir, "directory"))

    if not targets:
        console.print("  [dim]Nothing to clean.[/dim]")
        return

    console.print("  Will remove:")
    for t, kind in targets:
        label = f"[cyan]{t.relative_to(root)}[/cyan]"
        if kind == "directory":
            count = sum(1 for _ in t.rglob("*") if _.is_file())
            label += f" [dim]({count} files)[/dim]"
        console.print(f"    {label}")

    if not yes:
        confirm = typer.confirm("\n  Proceed?")
        if not confirm:
            console.print("  [dim]Aborted.[/dim]")
            raise typer.Exit(0)

    for t, kind in targets:
        if kind == "directory":
            shutil.rmtree(t)
        else:
            t.unlink()
        console.print(f"  Removed [cyan]{t.relative_to(root)}[/cyan]")

    console.print("\n  [green]Clean complete.[/green]")


if __name__ == "__main__":
    app()
