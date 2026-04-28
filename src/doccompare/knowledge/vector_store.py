"""ChromaDB vector store for semantic search over code and documentation.

Two collections:
  - code_chunks: one document per symbol (signature + docstring + skeleton)
  - doc_chunks:  one document per documentation section

Uses ChromaDB's default embedding function (all-MiniLM-L6-v2 via ONNX)
which runs locally with zero API cost.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import chromadb

from doccompare.models.call_graph import CallGraph
from doccompare.models.code_map import CodeMap, Symbol
from doccompare.models.doc_map import DocMap

logger = logging.getLogger(__name__)

_CODE_COLLECTION = "code_chunks"
_DOC_COLLECTION = "doc_chunks"


class VectorStore:
    """Wrapper around ChromaDB for indexing and querying code/doc embeddings."""

    def __init__(self, persist_path: str | Path | None = None):
        if persist_path:
            path = Path(persist_path)
            path.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(path))
        else:
            self._client = chromadb.EphemeralClient()

        self._code_col = self._client.get_or_create_collection(
            name=_CODE_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
        self._doc_col = self._client.get_or_create_collection(
            name=_DOC_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )

    # ------------------------------------------------------------------
    # Indexing
    # ------------------------------------------------------------------

    def index_code(
        self,
        code_map: CodeMap,
        call_graph: CallGraph | None = None,
    ) -> int:
        """Index all public symbols from the CodeMap into the code collection.

        Returns the number of symbols indexed.
        """
        reachable_set = set(call_graph.reachable) if call_graph else set()
        entry_set = set(call_graph.entry_points) if call_graph else set()
        fan_in_map = call_graph.fan_in if call_graph else {}

        ids: list[str] = []
        documents: list[str] = []
        metadatas: list[dict] = []
        seen_ids: set[str] = set()

        for f in code_map.files:
            for sym in f.all_public_symbols:
                doc_text = self._symbol_to_text(sym, f.skeleton)
                sym_id = hashlib.md5(
                    f"{f.file_path}:{sym.qualified_name}:{sym.start_line}".encode()
                ).hexdigest()

                if sym_id in seen_ids:
                    continue
                seen_ids.add(sym_id)

                ids.append(sym_id)
                documents.append(doc_text)
                metadatas.append({
                    "qualified_name": sym.qualified_name,
                    "name": sym.name,
                    "file_path": f.file_path,
                    "kind": sym.kind.value,
                    "is_reachable": sym.qualified_name in reachable_set if call_graph else True,
                    "is_entry_point": sym.qualified_name in entry_set,
                    "fan_in": fan_in_map.get(sym.qualified_name, 0),
                    "has_docstring": bool(sym.docstring),
                })

        if ids:
            self._code_col.upsert(ids=ids, documents=documents, metadatas=metadatas)

        logger.info("Indexed %d code symbols", len(ids))
        return len(ids)

    def index_docs(self, doc_map: DocMap) -> int:
        """Index all documentation sections into the doc collection.

        Returns the number of sections indexed.
        """
        ids: list[str] = []
        documents: list[str] = []
        metadatas: list[dict] = []
        seen_ids: set[str] = set()

        for f in doc_map.files:
            for idx, section in enumerate(f.sections):
                content = section.content.strip()
                if not content:
                    continue

                header_str = " > ".join(section.header_path) if section.header_path else "(root)"
                sec_id = hashlib.md5(
                    f"{section.file_path}:{header_str}:{section.start_line}:{idx}".encode()
                ).hexdigest()

                if sec_id in seen_ids:
                    continue
                seen_ids.add(sec_id)

                ids.append(sec_id)
                documents.append(content[:8000])
                metadatas.append({
                    "file_path": section.file_path,
                    "header_path": header_str,
                    "header_level": section.header_level,
                    "has_code_blocks": section.has_code_blocks,
                    "referenced_symbols": ",".join(section.referenced_symbols[:20]),
                })

        if ids:
            self._doc_col.upsert(ids=ids, documents=documents, metadatas=metadatas)

        logger.info("Indexed %d doc sections", len(ids))
        return len(ids)

    # ------------------------------------------------------------------
    # Querying
    # ------------------------------------------------------------------

    def find_related_code(
        self,
        query: str,
        n_results: int = 10,
        where: dict | None = None,
    ) -> list[dict]:
        """Find code symbols semantically related to a query string."""
        kwargs: dict = {"query_texts": [query], "n_results": n_results}
        if where:
            kwargs["where"] = where
        results = self._code_col.query(**kwargs)
        return self._unpack_results(results)

    def find_related_docs(
        self,
        query: str,
        n_results: int = 10,
        where: dict | None = None,
    ) -> list[dict]:
        """Find documentation sections semantically related to a query string."""
        kwargs: dict = {"query_texts": [query], "n_results": n_results}
        if where:
            kwargs["where"] = where
        results = self._doc_col.query(**kwargs)
        return self._unpack_results(results)

    def find_docs_for_symbol(self, symbol_name: str, n_results: int = 5) -> list[dict]:
        """Find documentation that likely covers a given symbol."""
        return self.find_related_docs(
            f"documentation for {symbol_name} function",
            n_results=n_results,
        )

    def find_code_for_doc_section(self, doc_content: str, n_results: int = 5) -> list[dict]:
        """Find code symbols that a documentation section is likely describing."""
        return self.find_related_code(doc_content[:2000], n_results=n_results)

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    @property
    def code_count(self) -> int:
        return self._code_col.count()

    @property
    def doc_count(self) -> int:
        return self._doc_col.count()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _symbol_to_text(sym: Symbol, file_skeleton: str = "") -> str:
        """Convert a Symbol to a text document for embedding."""
        parts: list[str] = []
        parts.append(f"{sym.kind.value}: {sym.qualified_name}")
        if sym.signature:
            parts.append(f"Signature: {sym.signature}")
        if sym.docstring:
            parts.append(f"Docstring: {sym.docstring}")
        if sym.parameters:
            param_strs = []
            for p in sym.parameters:
                s = p.name
                if p.type_annotation:
                    s += f": {p.type_annotation}"
                param_strs.append(s)
            parts.append(f"Parameters: {', '.join(param_strs)}")
        if sym.return_type:
            parts.append(f"Returns: {sym.return_type}")
        if sym.decorators:
            parts.append(f"Decorators: {', '.join(sym.decorators[:3])}")
        return "\n".join(parts)

    @staticmethod
    def _unpack_results(results: dict) -> list[dict]:
        """Convert ChromaDB query results into a flat list of dicts."""
        items: list[dict] = []
        if not results or not results.get("ids"):
            return items

        ids = results["ids"][0]
        documents = results.get("documents", [[]])[0]
        metadatas = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]

        for i in range(len(ids)):
            item: dict = {"id": ids[i]}
            if i < len(documents):
                item["document"] = documents[i]
            if i < len(metadatas):
                item.update(metadatas[i])
            if i < len(distances):
                item["distance"] = distances[i]
            items.append(item)
        return items
