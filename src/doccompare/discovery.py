"""Auto-discovery: given a repo path, find source code and documentation automatically."""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_CODE_EXTENSIONS = {".py", ".js", ".ts", ".tsx", ".go", ".rs", ".java"}

_DOC_EXTENSIONS = {".md", ".markdown", ".rst", ".txt"}

_SKIP_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    ".tox", ".mypy_cache", ".pytest_cache", "dist", "build",
    ".eggs", "egg-info", ".ruff_cache", "doccompare_output",
}

_KNOWN_DOC_DIRS = {"docs", "doc", "documentation", "wiki", "guide", "guides"}

_KNOWN_SRC_DIRS = {"src", "lib", "app", "pkg", "internal", "cmd", "source"}


def _should_skip(path: Path) -> bool:
    return bool(_SKIP_DIRS & set(path.parts))


def find_doc_paths(repo_root: Path) -> list[Path]:
    """Discover documentation files and directories in a repo.

    Recursively walks the entire repo tree and collects every documentation
    file (.md, .markdown, .rst, .txt) it finds, skipping common non-doc
    directories like .git, node_modules, __pycache__, etc.

    Returns individual file paths so nothing is missed.
    """
    repo_root = repo_root.resolve()
    found: list[Path] = []

    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in _DOC_EXTENSIONS:
            continue
        if _should_skip(path):
            continue
        found.append(path)

    return found


def find_source_paths(repo_root: Path) -> list[Path]:
    """Discover source code directories in a repo.

    Returns a list of directories containing source code.
    Priority: explicit src/lib dirs, then root if it has code files.
    """
    repo_root = repo_root.resolve()
    found: list[Path] = []

    for child in sorted(repo_root.iterdir()):
        if child.is_dir() and child.name.lower() in _KNOWN_SRC_DIRS and not _should_skip(child):
            code_files = [
                f for f in child.rglob("*")
                if f.is_file()
                and f.suffix.lower() in _CODE_EXTENSIONS
                and not _should_skip(f)
            ]
            if code_files:
                found.append(child)

    if not found:
        for child in sorted(repo_root.iterdir()):
            if (
                child.is_dir()
                and not child.name.startswith(".")
                and child.name.lower() not in _KNOWN_DOC_DIRS
                and not _should_skip(child)
            ):
                code_files = [
                    f for f in child.rglob("*")
                    if f.is_file()
                    and f.suffix.lower() in _CODE_EXTENSIONS
                    and not _should_skip(f)
                ]
                if code_files:
                    found.append(child)

    if not found:
        root_code = [
            f for f in repo_root.iterdir()
            if f.is_file() and f.suffix.lower() in _CODE_EXTENSIONS
        ]
        if root_code:
            found.append(repo_root)

    return found


def discover_repo(repo_root: str | Path) -> dict[str, list[Path]]:
    """Auto-discover source code and documentation in a repository.

    Returns dict with 'source_paths' and 'doc_paths' keys.
    """
    repo_root = Path(repo_root).resolve()
    if not repo_root.is_dir():
        raise FileNotFoundError(f"Not a directory: {repo_root}")

    source_paths = find_source_paths(repo_root)
    doc_paths = find_doc_paths(repo_root)

    logger.info(
        "Discovered %d source dir(s) and %d doc path(s) in %s",
        len(source_paths), len(doc_paths), repo_root,
    )
    return {
        "source_paths": source_paths,
        "doc_paths": doc_paths,
    }
