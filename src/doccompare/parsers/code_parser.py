"""Source code parser using tree-sitter for AST extraction and loppers for skeletons."""

from __future__ import annotations

import logging
from pathlib import Path

from tree_sitter import Language, Node, Parser

from doccompare.models.code_map import (
    CodeFileMap,
    CodeMap,
    Import,
    Parameter,
    Symbol,
    SymbolKind,
)

logger = logging.getLogger(__name__)

# Map file extensions to (tree-sitter language module, language name)
_LANG_REGISTRY: dict[str, tuple[str, str]] = {
    ".py": ("tree_sitter_python", "python"),
    ".js": ("tree_sitter_javascript", "javascript"),
    ".ts": ("tree_sitter_typescript", "typescript"),
    ".tsx": ("tree_sitter_typescript", "tsx"),
    ".go": ("tree_sitter_go", "go"),
    ".rs": ("tree_sitter_rust", "rust"),
    ".java": ("tree_sitter_java", "java"),
}

_parser_cache: dict[str, Parser] = {}


def _get_parser(ext: str) -> tuple[Parser, str] | None:
    """Return a (Parser, language_name) for the given file extension, or None."""
    entry = _LANG_REGISTRY.get(ext)
    if entry is None:
        return None
    mod_name, lang_name = entry

    if lang_name in _parser_cache:
        return _parser_cache[lang_name], lang_name

    try:
        import importlib

        mod = importlib.import_module(mod_name)
        if lang_name == "tsx":
            lang_fn = mod.language_tsx
        elif lang_name == "typescript":
            lang_fn = mod.language_typescript
        else:
            lang_fn = mod.language
        parser = Parser(Language(lang_fn()))
        _parser_cache[lang_name] = parser
        return parser, lang_name
    except Exception:
        logger.warning("Could not load tree-sitter grammar for %s", lang_name, exc_info=True)
        return None


# ---- AST node text helpers ------------------------------------------------

def _node_text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _find_child(node: Node, *types: str) -> Node | None:
    for child in node.children:
        if child.type in types:
            return child
    return None


def _find_children(node: Node, *types: str) -> list[Node]:
    return [c for c in node.children if c.type in types]


# ---- Python-specific extraction -------------------------------------------

def _extract_docstring(body_node: Node, source: bytes) -> str | None:
    """Extract the first expression_statement -> string from a block body."""
    if body_node is None:
        return None
    for child in body_node.children:
        if child.type == "expression_statement":
            for sub in child.children:
                if sub.type == "string":
                    raw = _node_text(sub, source)
                    return raw.strip("\"'").strip()
            break
        if child.type not in ("comment", "newline"):
            break
    return None


def _extract_parameters_python(params_node: Node, source: bytes) -> list[Parameter]:
    """Extract parameters from a Python parameters node."""
    result: list[Parameter] = []
    if params_node is None:
        return result
    for child in params_node.children:
        if child.type in ("identifier", "typed_parameter", "default_parameter",
                          "typed_default_parameter", "list_splat_pattern",
                          "dictionary_splat_pattern"):
            name = ""
            type_ann = None
            default = None

            if child.type == "identifier":
                name = _node_text(child, source)
            elif child.type == "typed_parameter":
                name_node = _find_child(child, "identifier")
                type_node = _find_child(child, "type")
                if name_node:
                    name = _node_text(name_node, source)
                if type_node:
                    type_ann = _node_text(type_node, source)
            elif child.type == "default_parameter":
                name_node = _find_child(child, "identifier")
                if name_node:
                    name = _node_text(name_node, source)
                val_nodes = [c for c in child.children if c.type not in ("identifier", "=")]
                if val_nodes:
                    default = _node_text(val_nodes[0], source)
            elif child.type == "typed_default_parameter":
                name_node = _find_child(child, "identifier")
                type_node = _find_child(child, "type")
                if name_node:
                    name = _node_text(name_node, source)
                if type_node:
                    type_ann = _node_text(type_node, source)
                val_nodes = [c for c in child.children
                             if c.type not in ("identifier", "type", "=", ":")]
                if val_nodes:
                    default = _node_text(val_nodes[0], source)
            elif child.type == "list_splat_pattern":
                name_node = _find_child(child, "identifier")
                name = "*" + (_node_text(name_node, source) if name_node else "")
            elif child.type == "dictionary_splat_pattern":
                name_node = _find_child(child, "identifier")
                name = "**" + (_node_text(name_node, source) if name_node else "")

            if name and name != "self" and name != "cls":
                result.append(Parameter(name=name, type_annotation=type_ann, default=default))
    return result


def _extract_return_type_python(node: Node, source: bytes) -> str | None:
    type_node = _find_child(node, "type")
    if type_node:
        return _node_text(type_node, source)
    return None


def _extract_decorators(node: Node, source: bytes) -> list[str]:
    return [_node_text(d, source) for d in _find_children(node, "decorator")]


def _is_public(name: str) -> bool:
    return not name.startswith("_")


def _extract_function_python(
    node: Node, source: bytes, parent_name: str = ""
) -> Symbol:
    """Extract a Symbol from a function_definition node."""
    name_node = _find_child(node, "identifier")
    name = _node_text(name_node, source) if name_node else "<anonymous>"
    params_node = _find_child(node, "parameters")
    body_node = _find_child(node, "block")

    qualified = f"{parent_name}.{name}" if parent_name else name
    kind = SymbolKind.METHOD if parent_name else SymbolKind.FUNCTION

    first_line = node.start_point[0] + 1
    sig_end = (body_node.start_point[0] if body_node else node.end_point[0]) + 1
    signature_text = source[node.start_byte:].decode("utf-8", errors="replace")
    sig_lines = signature_text.split("\n")
    sig_part: list[str] = []
    for line in sig_lines:
        sig_part.append(line)
        if ":" in line and ("def " in line or line.strip().endswith(":")):
            break

    return Symbol(
        kind=kind,
        name=name,
        qualified_name=qualified,
        signature="\n".join(sig_part).rstrip(":").strip(),
        parameters=_extract_parameters_python(params_node, source),
        return_type=_extract_return_type_python(node, source),
        docstring=_extract_docstring(body_node, source),
        decorators=_extract_decorators(node, source),
        start_line=first_line,
        end_line=node.end_point[0] + 1,
        is_public=_is_public(name),
    )


def _extract_class_python(node: Node, source: bytes) -> Symbol:
    """Extract a Symbol (with children) from a class_definition node."""
    name_node = _find_child(node, "identifier")
    name = _node_text(name_node, source) if name_node else "<anonymous>"
    body_node = _find_child(node, "block")

    methods: list[Symbol] = []
    if body_node:
        for child in body_node.children:
            if child.type == "function_definition":
                methods.append(_extract_function_python(child, source, parent_name=name))
            elif child.type == "decorated_definition":
                fn = _find_child(child, "function_definition")
                if fn:
                    sym = _extract_function_python(fn, source, parent_name=name)
                    sym.decorators = _extract_decorators(child, source)
                    methods.append(sym)

    sig_text = f"class {name}"
    arg_list = _find_child(node, "argument_list")
    if arg_list:
        sig_text += _node_text(arg_list, source)

    return Symbol(
        kind=SymbolKind.CLASS,
        name=name,
        qualified_name=name,
        signature=sig_text,
        docstring=_extract_docstring(body_node, source),
        decorators=_extract_decorators(node, source),
        start_line=node.start_point[0] + 1,
        end_line=node.end_point[0] + 1,
        children=methods,
        is_public=_is_public(name),
    )


def _extract_imports_python(root: Node, source: bytes) -> list[Import]:
    imports: list[Import] = []
    for child in root.children:
        if child.type == "import_statement":
            name_node = _find_child(child, "dotted_name")
            if name_node:
                imports.append(Import(module=_node_text(name_node, source)))
        elif child.type == "import_from_statement":
            mod_node = _find_child(child, "dotted_name", "relative_import")
            names = _find_children(child, "dotted_name")
            mod = _node_text(mod_node, source) if mod_node else ""
            imported: list[str] = []
            for n in names:
                txt = _node_text(n, source)
                if txt != mod:
                    imported.append(txt)
            aliased = _find_children(child, "aliased_import")
            for a in aliased:
                n = _find_child(a, "dotted_name", "identifier")
                if n:
                    imported.append(_node_text(n, source))
            imports.append(Import(module=mod, names=imported, is_from_import=True))
    return imports


# ---- JS/TS import extraction -----------------------------------------------

def _extract_imports_js(root: Node, source: bytes) -> list[Import]:
    """Extract imports from JS/TS import statements and require() calls."""
    imports: list[Import] = []

    def _walk_imports(node: Node) -> None:
        if node.type == "import_statement":
            source_node = _find_child(node, "string")
            module = _node_text(source_node, source).strip("'\"") if source_node else ""
            names: list[str] = []

            import_clause = _find_child(node, "import_clause")
            if import_clause:
                for child in import_clause.children:
                    if child.type == "identifier":
                        names.append(_node_text(child, source))
                    elif child.type == "named_imports":
                        for spec in child.children:
                            if spec.type == "import_specifier":
                                name_node = _find_child(spec, "identifier")
                                if name_node:
                                    names.append(_node_text(name_node, source))
                    elif child.type == "namespace_import":
                        star_name = _find_child(child, "identifier")
                        if star_name:
                            names.append(_node_text(star_name, source))

            imports.append(Import(
                module=module, names=names, is_from_import=True,
            ))

        elif node.type in ("lexical_declaration", "variable_declaration"):
            for decl in node.children:
                if decl.type == "variable_declarator":
                    value = _find_child(decl, "call_expression")
                    if value:
                        fn = _find_child(value, "identifier")
                        if fn and _node_text(fn, source) == "require":
                            args = _find_child(value, "arguments")
                            if args:
                                str_node = _find_child(args, "string")
                                if str_node:
                                    module = _node_text(str_node, source).strip("'\"")
                                    name_node = _find_child(decl, "identifier", "object_pattern")
                                    names = []
                                    if name_node and name_node.type == "identifier":
                                        names.append(_node_text(name_node, source))
                                    elif name_node and name_node.type == "object_pattern":
                                        for prop in name_node.children:
                                            if prop.type == "shorthand_property_identifier_pattern":
                                                names.append(_node_text(prop, source))
                                            elif prop.type == "pair_pattern":
                                                val = _find_child(prop, "identifier")
                                                if val:
                                                    names.append(_node_text(val, source))
                                    imports.append(Import(
                                        module=module, names=names, is_from_import=True,
                                    ))

        for child in node.children:
            _walk_imports(child)

    _walk_imports(root)
    return imports


# ---- JS/TS exported component / function detection -------------------------

def _extract_exported_names_js(root: Node, source: bytes) -> set[str]:
    """Find names that are exported (default or named) — these are public API."""
    exported: set[str] = set()

    def _walk_exports(node: Node) -> None:
        if node.type == "export_statement":
            for child in node.children:
                if child.type in ("function_declaration", "class_declaration"):
                    name_node = _find_child(child, "identifier")
                    if name_node:
                        exported.add(_node_text(name_node, source))
                elif child.type == "lexical_declaration":
                    for decl in child.children:
                        if decl.type == "variable_declarator":
                            name_node = _find_child(decl, "identifier")
                            if name_node:
                                exported.add(_node_text(name_node, source))
                elif child.type == "identifier":
                    exported.add(_node_text(child, source))
                elif child.type == "export_clause":
                    for spec in child.children:
                        if spec.type == "export_specifier":
                            name_node = _find_child(spec, "identifier")
                            if name_node:
                                exported.add(_node_text(name_node, source))

        for child in node.children:
            _walk_exports(child)

    _walk_exports(root)
    return exported


# ---- Generic extraction for other languages --------------------------------

def _extract_generic(root: Node, source: bytes, language: str) -> list[Symbol]:
    """Fallback extractor that pulls function/class-like nodes from any language."""
    symbols: list[Symbol] = []
    func_types = {
        "function_definition", "function_declaration", "method_definition",
        "method_declaration", "arrow_function", "function_item", "fn_item",
    }
    class_types = {
        "class_definition", "class_declaration", "struct_item",
        "impl_item", "interface_declaration", "type_declaration",
    }

    is_js = language in ("javascript", "typescript", "tsx")
    exported_names = _extract_exported_names_js(root, source) if is_js else set()

    def _name_for_arrow(node: Node) -> str | None:
        """Try to get the variable name for `const foo = () => {}`."""
        parent = node.parent
        if parent and parent.type == "variable_declarator":
            name_node = _find_child(parent, "identifier")
            if name_node:
                return _node_text(name_node, source)
        return None

    def _walk(node: Node, parent_name: str = "") -> None:
        if node.type in func_types:
            name_node = _find_child(node, "identifier", "name", "property_identifier")
            name = _node_text(name_node, source) if name_node else None
            if not name and node.type == "arrow_function":
                name = _name_for_arrow(node)
            if not name:
                name = "<anonymous>"
            qualified = f"{parent_name}.{name}" if parent_name else name
            is_public = name in exported_names if is_js else _is_public(name)
            symbols.append(Symbol(
                kind=SymbolKind.METHOD if parent_name else SymbolKind.FUNCTION,
                name=name,
                qualified_name=qualified,
                signature=_node_text(node, source).split("{")[0].strip().split("\n")[0],
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                is_public=is_public,
            ))
        elif node.type in class_types:
            name_node = _find_child(node, "identifier", "name", "type_identifier")
            name = _node_text(name_node, source) if name_node else "<anonymous>"
            children: list[Symbol] = []
            body = _find_child(node, "block", "class_body", "declaration_list",
                               "field_declaration_list")
            if body:
                for c in body.children:
                    if c.type in func_types:
                        fn_name_node = _find_child(c, "identifier", "name",
                                                   "property_identifier")
                        fn_name = _node_text(fn_name_node, source) if fn_name_node else "?"
                        children.append(Symbol(
                            kind=SymbolKind.METHOD,
                            name=fn_name,
                            qualified_name=f"{name}.{fn_name}",
                            signature=_node_text(c, source).split("{")[0].strip().split("\n")[0],
                            start_line=c.start_point[0] + 1,
                            end_line=c.end_point[0] + 1,
                            is_public=_is_public(fn_name),
                        ))
            is_public = name in exported_names if is_js else _is_public(name)
            symbols.append(Symbol(
                kind=SymbolKind.CLASS,
                name=name,
                qualified_name=name,
                signature=_node_text(node, source).split("{")[0].strip(),
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                children=children,
                is_public=is_public,
            ))
        elif is_js and node.type == "lexical_declaration":
            # Capture `const Foo = () => {}` and `const Bar = function() {}`
            for decl in node.children:
                if decl.type == "variable_declarator":
                    value = None
                    for c in decl.children:
                        if c.type in ("arrow_function", "function"):
                            value = c
                            break
                    if value:
                        name_node = _find_child(decl, "identifier")
                        name = _node_text(name_node, source) if name_node else "<anonymous>"
                        qualified = f"{parent_name}.{name}" if parent_name else name
                        is_pub = name in exported_names
                        symbols.append(Symbol(
                            kind=SymbolKind.FUNCTION,
                            name=name,
                            qualified_name=qualified,
                            signature=_node_text(node, source).split("{")[0].strip().split("\n")[0],
                            start_line=node.start_point[0] + 1,
                            end_line=node.end_point[0] + 1,
                            is_public=is_pub,
                        ))
        else:
            for c in node.children:
                _walk(c, parent_name)

    _walk(root)
    return symbols


# ---- Public API ------------------------------------------------------------

def _get_skeleton(source: str, language: str) -> str:
    """Get loppers skeleton; return original source on failure."""
    try:
        from loppers import extract_skeleton
        return extract_skeleton(source, language)
    except Exception:
        logger.debug("loppers skeleton extraction failed for %s", language, exc_info=True)
        return source


def parse_file(path: str | Path, source: str | None = None) -> CodeFileMap | None:
    """Parse a single source file and return its CodeFileMap.

    If *source* is not provided, the file is read from disk.
    Returns None for unsupported file types.
    """
    path = Path(path)
    ext = path.suffix.lower()
    result = _get_parser(ext)
    if result is None:
        return None
    parser, lang_name = result

    if source is None:
        source = path.read_text(errors="replace")

    source_bytes = source.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    if lang_name == "python":
        symbols: list[Symbol] = []
        for child in root.children:
            if child.type == "function_definition":
                symbols.append(_extract_function_python(child, source_bytes))
            elif child.type == "class_definition":
                symbols.append(_extract_class_python(child, source_bytes))
            elif child.type == "decorated_definition":
                fn = _find_child(child, "function_definition")
                cls = _find_child(child, "class_definition")
                if fn:
                    sym = _extract_function_python(fn, source_bytes)
                    sym.decorators = _extract_decorators(child, source_bytes)
                    symbols.append(sym)
                elif cls:
                    sym = _extract_class_python(cls, source_bytes)
                    sym.decorators = _extract_decorators(child, source_bytes)
                    symbols.append(sym)

        imports = _extract_imports_python(root, source_bytes)
        module_doc = _extract_docstring(root, source_bytes)
    else:
        symbols = _extract_generic(root, source_bytes, lang_name)
        if lang_name in ("javascript", "typescript", "tsx"):
            imports = _extract_imports_js(root, source_bytes)
        else:
            imports = []
        module_doc = None

    skeleton = _get_skeleton(source, lang_name)

    return CodeFileMap(
        file_path=str(path),
        language=lang_name,
        module_docstring=module_doc,
        imports=imports,
        symbols=symbols,
        skeleton=skeleton,
        raw_source=source,
    )


def parse_directory(root: str | Path, extensions: set[str] | None = None) -> CodeMap:
    """Recursively parse all supported source files under *root*."""
    root = Path(root)
    if extensions is None:
        extensions = set(_LANG_REGISTRY.keys())

    files: list[CodeFileMap] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in extensions:
            continue
        skip_parts = {".git", "__pycache__", "node_modules", ".venv", "venv", ".tox"}
        if skip_parts & set(path.parts):
            continue
        result = parse_file(path)
        if result is not None:
            result.file_path = str(path.relative_to(root))
            files.append(result)

    return CodeMap(root_path=str(root), files=files)
