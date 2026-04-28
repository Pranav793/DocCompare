"""Rich terminal output — colored tables and summaries printed to the console."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from doccompare.models.analysis import (
    CoverageStatus,
    DriftReport,
    GapReport,
    GenerationResult,
    Severity,
)
from doccompare.models.reports import FinalReport, SymbolImportance

_SEV_STYLE = {"high": "bold red", "medium": "bold yellow", "low": "bold blue"}
_COV_STYLE = {
    "documented": "bold green",
    "undocumented": "bold red",
    "partially_documented": "bold yellow",
}
_COV_LABEL = {
    "documented": "Documented",
    "undocumented": "UNDOCUMENTED",
    "partially_documented": "Partial",
}


def print_gap_report(report: GapReport, console: Console | None = None) -> None:
    """Print a gap report as rich terminal output."""
    c = console or Console()

    pct = report.coverage_percentage
    if pct >= 80:
        pct_style = "bold green"
    elif pct >= 50:
        pct_style = "bold yellow"
    else:
        pct_style = "bold red"

    bar_width = 40
    filled = int(bar_width * pct / 100)
    bar = f"[{pct_style}]{'█' * filled}[/{pct_style}]{'░' * (bar_width - filled)}"

    summary_text = (
        f"[bold]Coverage:[/bold] [{pct_style}]{pct}%[/{pct_style}]  "
        f"{bar}\n\n"
        f"  [green]{report.documented_count}[/green] documented  "
        f"[red]{report.undocumented_count}[/red] undocumented  "
        f"[yellow]{report.partially_documented_count}[/yellow] partial  "
        f"[dim]({report.total_public_symbols} total)[/dim]"
    )
    c.print(Panel(summary_text, title="Documentation Gap Analysis", border_style="blue"))

    if report.summary:
        c.print(f"\n  [dim italic]{report.summary}[/dim italic]\n")

    for label, severity, style in [
        ("High Priority Gaps", Severity.HIGH, "red"),
        ("Medium Priority Gaps", Severity.MEDIUM, "yellow"),
        ("Low Priority Gaps", Severity.LOW, "blue"),
    ]:
        items = [g for g in report.gaps if g.severity == severity]
        if not items:
            continue

        table = Table(title=label, border_style=style, show_lines=False, pad_edge=True)
        table.add_column("Symbol", style="cyan", no_wrap=True)
        table.add_column("Kind", style="dim")
        table.add_column("Status")
        table.add_column("Issue", max_width=50)

        for g in items:
            status_text = Text(_COV_LABEL[g.coverage.value])
            status_text.stylize(_COV_STYLE[g.coverage.value])
            table.add_row(g.qualified_name, g.kind, status_text, g.summary)

        c.print(table)
        c.print()

    with_suggestions = [g for g in report.gaps if g.suggestions]
    if with_suggestions:
        c.print("[bold]Improvement Suggestions[/bold]\n")
        for g in with_suggestions:
            c.print(f"  [cyan]{g.qualified_name}[/cyan]")
            for s in g.suggestions:
                c.print(f"    - {s}")
            c.print()


def print_drift_report(report: DriftReport, console: Console | None = None) -> None:
    """Print a drift report as rich terminal output."""
    c = console or Console()

    summary_text = (
        f"  [bold]{report.total_changes}[/bold] code changes  "
        f"[red]{report.stale_sections}[/red] stale sections  "
        f"[bold]{len(report.drift_items)}[/bold] drift items"
    )
    c.print(Panel(summary_text, title="Documentation Drift", border_style="yellow"))

    if report.summary:
        c.print(f"\n  [dim italic]{report.summary}[/dim italic]\n")

    for label, severity, style in [
        ("High Priority", Severity.HIGH, "red"),
        ("Medium Priority", Severity.MEDIUM, "yellow"),
        ("Low Priority", Severity.LOW, "blue"),
    ]:
        items = [d for d in report.drift_items if d.severity == severity]
        if not items:
            continue

        table = Table(title=label, border_style=style, show_lines=True)
        table.add_column("Doc File", style="cyan")
        table.add_column("Section")
        table.add_column("Reason", max_width=50)
        table.add_column("Suggestion", max_width=40)

        for d in items:
            header = " > ".join(d.header_path) if d.header_path else "-"
            table.add_row(d.doc_file, header, d.reason, d.suggestion)

        c.print(table)
        c.print()


def print_generation_result(result: GenerationResult, console: Console | None = None) -> None:
    """Print a summary of generated documentation."""
    c = console or Console()

    c.print(Panel(
        f"  Generated [bold green]{len(result.generated_docs)}[/bold green] documentation sections",
        title="Documentation Generation",
        border_style="green",
    ))

    if result.summary:
        c.print(f"\n  [dim italic]{result.summary}[/dim italic]\n")

    for doc in result.generated_docs:
        c.print(f"  [bold cyan]{doc.section_title}[/bold cyan]")
        preview = doc.content[:200].replace("\n", " ")
        if len(doc.content) > 200:
            preview += "..."
        c.print(f"    [dim]{preview}[/dim]")
        c.print()


_IMPORTANCE_STYLE = {
    "critical": "bold red",
    "important": "bold yellow",
    "utility": "dim",
    "deprecated": "bold magenta",
    "dead_code": "bold magenta",
    "test": "dim",
}


def print_final_report(report: FinalReport, console: Console | None = None) -> None:
    """Print a FinalReport (multi-agent pipeline output) as rich terminal output."""
    c = console or Console()

    summary_text = (
        f"  [bold]{report.total_symbols_analyzed}[/bold] symbols analyzed  "
        f"[green]{report.sections_generated}[/green] sections generated  "
        f"[yellow]{len(report.deprecation_notices)}[/yellow] deprecation notices"
    )
    if report.features_found:
        summary_text += (
            f"\n  [bold]{report.features_found}[/bold] features identified  "
            f"[red]{report.undocumented_features}[/red] undocumented"
        )
    c.print(Panel(summary_text, title="Multi-Agent Analysis", border_style="blue"))

    if report.summary:
        c.print(f"\n  [dim italic]{report.summary}[/dim italic]\n")

    if report.architecture_overview:
        c.print("[bold]Architecture Overview[/bold]\n")
        c.print(f"  {report.architecture_overview[:500]}\n")

    if report.features:
        table = Table(
            title="Features",
            border_style="cyan",
            show_lines=False,
            pad_edge=True,
        )
        table.add_column("Feature", style="bold")
        table.add_column("Symbols", justify="right")
        table.add_column("Files", justify="right")
        table.add_column("Status")
        table.add_column("Gap", max_width=40)

        for feature in report.features:
            if feature.has_documentation:
                status = Text("Documented", style="bold green")
            else:
                status = Text("UNDOCUMENTED", style="bold red")
            gap = feature.doc_gap[:40] if feature.doc_gap else ""
            table.add_row(
                feature.name,
                str(len(feature.key_symbols)),
                str(len(feature.files)),
                status,
                gap,
            )
        c.print(table)
        c.print()

    if report.deprecation_notices:
        table = Table(
            title="Deprecation Notices",
            border_style="magenta",
            show_lines=True,
        )
        table.add_column("Doc File", style="cyan")
        table.add_column("Section")
        table.add_column("Related Symbols", max_width=40)
        table.add_column("Suggestion", max_width=40)

        for notice in report.deprecation_notices:
            syms = ", ".join(notice.related_symbols[:3])
            if len(notice.related_symbols) > 3:
                syms += f" (+{len(notice.related_symbols) - 3})"
            table.add_row(
                notice.doc_file,
                notice.doc_section,
                syms,
                notice.suggestion,
            )
        c.print(table)
        c.print()

    if report.generated_sections:
        feature_sections = [s for s in report.generated_sections if s.is_feature_doc]
        symbol_sections = [s for s in report.generated_sections if not s.is_feature_doc]

        if feature_sections:
            c.print(f"[bold]Feature Documentation ({len(feature_sections)} sections)[/bold]\n")
            for section in feature_sections:
                c.print(f"  [bold cyan]{section.title}[/bold cyan]")
                preview = section.content[:200].replace("\n", " ")
                if len(section.content) > 200:
                    preview += "..."
                c.print(f"    [dim]{preview}[/dim]")
                c.print()

        if symbol_sections:
            c.print(f"[bold]Symbol Documentation ({len(symbol_sections)} sections)[/bold]\n")
            for section in symbol_sections:
                c.print(f"  [bold cyan]{section.title}[/bold cyan]")
                preview = section.content[:200].replace("\n", " ")
                if len(section.content) > 200:
                    preview += "..."
                c.print(f"    [dim]{preview}[/dim]")
                c.print()
