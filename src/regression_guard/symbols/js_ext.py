"""JavaScript/TypeScript symbol extractor using tree-sitter."""

from __future__ import annotations

import warnings
from typing import Any

from regression_guard.models import Symbol

_PARSER_CACHE: dict[str, Any] = {}


def _get_parser(language: str) -> Any:
    if language in _PARSER_CACHE:
        return _PARSER_CACHE[language]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        from tree_sitter_languages import get_parser

        parser = get_parser(language)
    _PARSER_CACHE[language] = parser
    return parser


def _node_text(node: Any, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _signature_line(node: Any, source_bytes: bytes) -> str:
    text = _node_text(node, source_bytes)
    first = text.split("\n", 1)[0].strip()
    return first[:200]


_FUNCTION_NODE_TYPES = {
    "function_declaration",
    "function_expression",
    "arrow_function",
    "generator_function_declaration",
}

_CLASS_NODE_TYPES = {"class_declaration", "class"}


class JsTsExtractor:
    """Extract function/method/class symbols from JS, TS, or TSX source."""

    def __init__(self, language: str = "javascript") -> None:
        if language not in {"javascript", "typescript", "tsx"}:
            raise ValueError(f"Unsupported language: {language}")
        self.language = language

    def extract(self, source: str, file_path: str) -> list[Symbol]:
        source_bytes = source.encode("utf-8")
        tree = _get_parser(self.language).parse(source_bytes)
        symbols: list[Symbol] = []
        self._walk(tree.root_node, source_bytes, file_path, [], symbols)
        return symbols

    def _walk(
        self,
        node: Any,
        source_bytes: bytes,
        file_path: str,
        class_stack: list[str],
        out: list[Symbol],
    ) -> None:
        for child in node.children:
            t = child.type
            if t == "export_statement":
                self._walk(child, source_bytes, file_path, class_stack, out)
                continue
            if t == "function_declaration" or t == "generator_function_declaration":
                self._add_function(child, child, source_bytes, file_path, class_stack, out)
                continue
            if t in _CLASS_NODE_TYPES:
                self._add_class(child, source_bytes, file_path, class_stack, out)
                continue
            if t in ("lexical_declaration", "variable_declaration"):
                self._handle_var_decl(child, source_bytes, file_path, class_stack, out)
                continue
            if t == "interface_declaration":
                self._add_interface(child, source_bytes, file_path, class_stack, out)
                continue
            if t == "type_alias_declaration":
                self._add_type_alias(child, source_bytes, file_path, class_stack, out)
                continue
            self._walk(child, source_bytes, file_path, class_stack, out)

    def _handle_var_decl(
        self,
        node: Any,
        source_bytes: bytes,
        file_path: str,
        class_stack: list[str],
        out: list[Symbol],
    ) -> None:
        # Find variable_declarators with a function-shaped value
        for c in node.children:
            if c.type != "variable_declarator":
                continue
            name_node = c.child_by_field_name("name")
            value_node = c.child_by_field_name("value")
            if name_node is None or value_node is None:
                continue
            if value_node.type in _FUNCTION_NODE_TYPES:
                name = _node_text(name_node, source_bytes)
                qualified = ".".join([*class_stack, name])
                kind = "method" if class_stack else "function"
                out.append(
                    Symbol(
                        name=qualified,
                        kind=kind,
                        file_path=file_path,
                        start_byte=node.start_byte,
                        end_byte=node.end_byte,
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        signature=_signature_line(node, source_bytes),
                    )
                )

    def _add_function(
        self,
        def_node: Any,
        span_node: Any,
        source_bytes: bytes,
        file_path: str,
        class_stack: list[str],
        out: list[Symbol],
    ) -> None:
        name_node = def_node.child_by_field_name("name")
        if name_node is None:
            return
        name = _node_text(name_node, source_bytes)
        qualified = ".".join([*class_stack, name])
        kind = "method" if class_stack else "function"
        out.append(
            Symbol(
                name=qualified,
                kind=kind,
                file_path=file_path,
                start_byte=span_node.start_byte,
                end_byte=span_node.end_byte,
                start_line=span_node.start_point[0] + 1,
                end_line=span_node.end_point[0] + 1,
                signature=_signature_line(def_node, source_bytes),
            )
        )

    def _add_class(
        self,
        node: Any,
        source_bytes: bytes,
        file_path: str,
        class_stack: list[str],
        out: list[Symbol],
    ) -> None:
        name_node = node.child_by_field_name("name")
        name = _node_text(name_node, source_bytes) if name_node is not None else "<anon>"
        qualified = ".".join([*class_stack, name])
        out.append(
            Symbol(
                name=qualified,
                kind="class",
                file_path=file_path,
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                signature=_signature_line(node, source_bytes),
            )
        )
        body = node.child_by_field_name("body")
        if body is None:
            return
        for member in body.children:
            if member.type == "method_definition":
                mname_node = member.child_by_field_name("name")
                if mname_node is None:
                    continue
                mname = _node_text(mname_node, source_bytes)
                out.append(
                    Symbol(
                        name=".".join([*class_stack, name, mname]),
                        kind="method",
                        file_path=file_path,
                        start_byte=member.start_byte,
                        end_byte=member.end_byte,
                        start_line=member.start_point[0] + 1,
                        end_line=member.end_point[0] + 1,
                        signature=_signature_line(member, source_bytes),
                    )
                )
            elif member.type == "field_definition":
                # TypeScript class field that may hold an arrow function
                value_node = member.child_by_field_name("value")
                name_node = member.child_by_field_name("name") or member.child_by_field_name(
                    "property"
                )
                if value_node is None or name_node is None:
                    continue
                if value_node.type in _FUNCTION_NODE_TYPES:
                    fname = _node_text(name_node, source_bytes)
                    out.append(
                        Symbol(
                            name=".".join([*class_stack, name, fname]),
                            kind="method",
                            file_path=file_path,
                            start_byte=member.start_byte,
                            end_byte=member.end_byte,
                            start_line=member.start_point[0] + 1,
                            end_line=member.end_point[0] + 1,
                            signature=_signature_line(member, source_bytes),
                        )
                    )

    def _add_interface(
        self,
        node: Any,
        source_bytes: bytes,
        file_path: str,
        class_stack: list[str],
        out: list[Symbol],
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = _node_text(name_node, source_bytes)
        out.append(
            Symbol(
                name=".".join([*class_stack, name]),
                kind="class",  # treat interfaces as class-like for v0
                file_path=file_path,
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                signature=_signature_line(node, source_bytes),
            )
        )

    def _add_type_alias(
        self,
        node: Any,
        source_bytes: bytes,
        file_path: str,
        class_stack: list[str],
        out: list[Symbol],
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = _node_text(name_node, source_bytes)
        out.append(
            Symbol(
                name=".".join([*class_stack, name]),
                kind="class",
                file_path=file_path,
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                signature=_signature_line(node, source_bytes),
            )
        )
