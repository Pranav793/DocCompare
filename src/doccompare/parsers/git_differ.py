"""Git diff detector: compare branches/commits and produce ChangeSets."""

from __future__ import annotations

import logging
from pathlib import Path

import git as gitpython

from doccompare.models.analysis import ChangeKind, ChangeSet, SymbolChange
from doccompare.models.code_map import Symbol
from doccompare.parsers.code_parser import parse_file

logger = logging.getLogger(__name__)

_CODE_EXTENSIONS = {".py", ".js", ".ts", ".tsx", ".go", ".rs", ".java"}


def _is_code_file(path: str) -> bool:
    return Path(path).suffix.lower() in _CODE_EXTENSIONS


def _symbol_signature_map(symbols: list[Symbol]) -> dict[str, str]:
    """Build {qualified_name: signature} for a flat list of symbols (including nested)."""
    result: dict[str, str] = {}
    for sym in symbols:
        result[sym.qualified_name] = sym.signature
        for child in sym.children:
            result[child.qualified_name] = child.signature
    return result


def _get_file_content_at_ref(repo: gitpython.Repo, ref: str, file_path: str) -> str | None:
    """Read a file's content at a specific git ref."""
    try:
        blob = repo.commit(ref).tree / file_path
        return blob.data_stream.read().decode("utf-8", errors="replace")
    except (KeyError, gitpython.exc.GitCommandError):
        return None


def diff_refs(
    repo_path: str | Path,
    old_ref: str,
    new_ref: str,
) -> ChangeSet:
    """Compare two git refs and produce a ChangeSet of symbol-level changes."""
    repo = gitpython.Repo(str(repo_path))
    old_commit = repo.commit(old_ref)
    new_commit = repo.commit(new_ref)
    diffs = old_commit.diff(new_commit)

    changed_files: list[str] = []
    symbol_changes: list[SymbolChange] = []

    for diff in diffs:
        a_path = diff.a_path or ""
        b_path = diff.b_path or ""
        relevant_path = b_path or a_path

        if not _is_code_file(relevant_path):
            continue
        changed_files.append(relevant_path)

        if diff.new_file:
            new_content = _get_file_content_at_ref(repo, new_ref, b_path)
            if new_content:
                new_map = parse_file(b_path, source=new_content)
                if new_map:
                    for sym in new_map.all_public_symbols:
                        symbol_changes.append(SymbolChange(
                            symbol_name=sym.name,
                            qualified_name=sym.qualified_name,
                            change_kind=ChangeKind.ADDED,
                            new_signature=sym.signature,
                            file_path=b_path,
                            summary=f"New symbol added in {b_path}",
                        ))
        elif diff.deleted_file:
            old_content = _get_file_content_at_ref(repo, old_ref, a_path)
            if old_content:
                old_map = parse_file(a_path, source=old_content)
                if old_map:
                    for sym in old_map.all_public_symbols:
                        symbol_changes.append(SymbolChange(
                            symbol_name=sym.name,
                            qualified_name=sym.qualified_name,
                            change_kind=ChangeKind.REMOVED,
                            old_signature=sym.signature,
                            file_path=a_path,
                            summary=f"Symbol removed with deleted file {a_path}",
                        ))
        elif diff.renamed_file:
            symbol_changes.append(SymbolChange(
                symbol_name=Path(b_path).stem,
                qualified_name=b_path,
                change_kind=ChangeKind.RENAMED,
                old_signature=a_path,
                new_signature=b_path,
                file_path=b_path,
                summary=f"File renamed from {a_path} to {b_path}",
            ))
        else:
            old_content = _get_file_content_at_ref(repo, old_ref, a_path)
            new_content = _get_file_content_at_ref(repo, new_ref, b_path)
            if old_content and new_content:
                old_map = parse_file(a_path, source=old_content)
                new_map = parse_file(b_path, source=new_content)
                if old_map and new_map:
                    old_sigs = _symbol_signature_map(old_map.symbols)
                    new_sigs = _symbol_signature_map(new_map.symbols)

                    all_names = set(old_sigs) | set(new_sigs)
                    for qn in sorted(all_names):
                        old_sig = old_sigs.get(qn)
                        new_sig = new_sigs.get(qn)

                        if old_sig and not new_sig:
                            symbol_changes.append(SymbolChange(
                                symbol_name=qn.split(".")[-1],
                                qualified_name=qn,
                                change_kind=ChangeKind.REMOVED,
                                old_signature=old_sig,
                                file_path=b_path,
                                summary=f"Symbol removed from {b_path}",
                            ))
                        elif new_sig and not old_sig:
                            symbol_changes.append(SymbolChange(
                                symbol_name=qn.split(".")[-1],
                                qualified_name=qn,
                                change_kind=ChangeKind.ADDED,
                                new_signature=new_sig,
                                file_path=b_path,
                                summary=f"New symbol added in {b_path}",
                            ))
                        elif old_sig != new_sig:
                            symbol_changes.append(SymbolChange(
                                symbol_name=qn.split(".")[-1],
                                qualified_name=qn,
                                change_kind=ChangeKind.MODIFIED,
                                old_signature=old_sig,
                                new_signature=new_sig,
                                file_path=b_path,
                                summary=f"Signature changed in {b_path}",
                            ))

    return ChangeSet(
        old_ref=old_ref,
        new_ref=new_ref,
        changed_files=changed_files,
        symbol_changes=symbol_changes,
    )
