"""Documentation parser using chunkana for structure-aware markdown chunking."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from chunkana import chunk_markdown, ChunkConfig

from doccompare.models.doc_map import DocFileMap, DocMap, DocSection

logger = logging.getLogger(__name__)

_CODE_SYMBOL_RE = re.compile(
    r"`([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)"  # backtick-quoted identifiers (may have trailing parens/etc.)
    r"(?:\([^)]*\))?`"
    r"|"
    r"(?<!\w)([A-Z][a-z]+(?:[A-Z][a-z]+)+)(?!\w)"  # CamelCase names
)

_DOC_EXTENSIONS = {".md", ".markdown", ".rst", ".txt"}


def _extract_symbol_references(text: str) -> list[str]:
    """Pull code symbol names out of documentation text.

    Looks for backtick-quoted identifiers (e.g. `MyClass.method`) and
    CamelCase words that likely refer to code symbols.
    """
    found: list[str] = []
    for m in _CODE_SYMBOL_RE.finditer(text):
        name = m.group(1) or m.group(2)
        if name and name not in found:
            found.append(name)
    return found


def _parse_header_path(raw: str) -> list[str]:
    """Convert a chunkana header_path string like '/Foo/Bar' into ['Foo', 'Bar']."""
    if not raw:
        return []
    parts = [p for p in raw.strip("/").split("/") if p]
    return parts


def parse_doc_file(
    path: str | Path,
    content: str | None = None,
    max_chunk_size: int = 8192,
) -> DocFileMap:
    """Parse a single documentation file into structured sections."""
    path = Path(path)
    if content is None:
        content = path.read_text(errors="replace")

    try:
        chunkana_logger = logging.getLogger("chunkana")
        prev_level = chunkana_logger.level
        chunkana_logger.setLevel(logging.ERROR)
        try:
            config = ChunkConfig(max_chunk_size=max_chunk_size)
            chunks = chunk_markdown(content, config)
        finally:
            chunkana_logger.setLevel(prev_level)
    except Exception:
        logger.warning("chunkana failed for %s, falling back to heading split", path, exc_info=True)
        chunks = []

    sections: list[DocSection] = []

    if chunks:
        for chunk in chunks:
            meta = chunk.metadata or {}
            header_path_raw = meta.get("header_path", "")
            header_path = _parse_header_path(header_path_raw)
            header_level = meta.get("header_level", 0)
            has_code = meta.get("has_code", False) or ("```" in chunk.content)
            refs = _extract_symbol_references(chunk.content)

            sections.append(DocSection(
                file_path=str(path),
                header_path=header_path,
                header_level=header_level,
                content=chunk.content,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                has_code_blocks=has_code,
                referenced_symbols=refs,
            ))
    else:
        # Fallback: split on markdown headings
        sections = _fallback_heading_split(str(path), content)

    return DocFileMap(
        file_path=str(path),
        sections=sections,
        raw_content=content,
    )


def _fallback_heading_split(file_path: str, content: str) -> list[DocSection]:
    """Simple heading-based split when chunkana is unavailable."""
    heading_re = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
    sections: list[DocSection] = []
    lines = content.split("\n")

    boundaries: list[tuple[int, int, str]] = []
    for m in heading_re.finditer(content):
        level = len(m.group(1))
        title = m.group(2).strip()
        line_no = content[:m.start()].count("\n") + 1
        boundaries.append((line_no, level, title))

    if not boundaries:
        refs = _extract_symbol_references(content)
        return [DocSection(
            file_path=file_path,
            content=content,
            start_line=1,
            end_line=len(lines),
            referenced_symbols=refs,
        )]

    header_stack: list[str] = []
    for i, (line_no, level, title) in enumerate(boundaries):
        end_line = boundaries[i + 1][0] - 1 if i + 1 < len(boundaries) else len(lines)
        section_content = "\n".join(lines[line_no - 1 : end_line])

        header_stack = header_stack[: level - 1]
        header_stack.append(title)

        refs = _extract_symbol_references(section_content)
        sections.append(DocSection(
            file_path=file_path,
            header_path=list(header_stack),
            header_level=level,
            content=section_content,
            start_line=line_no,
            end_line=end_line,
            has_code_blocks="```" in section_content,
            referenced_symbols=refs,
        ))

    return sections


def parse_doc_directory(
    root: str | Path,
    extensions: set[str] | None = None,
    max_chunk_size: int = 2048,
) -> DocMap:
    """Recursively parse all documentation files under *root*."""
    root = Path(root)
    if extensions is None:
        extensions = _DOC_EXTENSIONS

    files: list[DocFileMap] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in extensions:
            continue
        skip_parts = {".git", "node_modules", ".venv", "venv"}
        if skip_parts & set(path.parts):
            continue
        try:
            doc_file = parse_doc_file(path, max_chunk_size=max_chunk_size)
            doc_file.file_path = str(path.relative_to(root))
            for section in doc_file.sections:
                section.file_path = doc_file.file_path
            files.append(doc_file)
        except Exception:
            logger.warning("Failed to parse %s", path, exc_info=True)

    return DocMap(root_path=str(root), files=files)
