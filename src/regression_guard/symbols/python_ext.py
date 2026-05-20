"""Python symbol extractor using tree-sitter."""

from __future__ import annotations

import warnings
from typing import Any

from regression_guard.models import Symbol


def _get_parser() -> Any:
    # tree-sitter-languages prints a deprecation warning on import; silence it locally.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        from tree_sitter_languages import get_parser

        return get_parser("python")


_PARSER = None


def _parser() -> Any:
    global _PARSER
    if _PARSER is None:
        _PARSER = _get_parser()
    return _PARSER


def _node_text(node: Any, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _signature_line(node: Any, source_bytes: bytes) -> str:
    """Return the first line of the node's body, trimmed."""
    text = _node_text(node, source_bytes)
    first = text.split("\n", 1)[0].strip()
    return first[:200]


class PythonExtractor:
    """Extract function/method/class symbols from Python source."""

    def extract(self, source: str, file_path: str) -> list[Symbol]:
        source_bytes = source.encode("utf-8")
        tree = _parser().parse(source_bytes)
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
            if child.type == "decorated_definition":
                inner = child.child_by_field_name("definition")
                if inner is not None:
                    self._handle_def(inner, child, source_bytes, file_path, class_stack, out)
            elif child.type in ("function_definition", "class_definition"):
                self._handle_def(child, child, source_bytes, file_path, class_stack, out)
            else:
                # Descend into module-level blocks (e.g. if __name__ == "__main__":)
                self._walk(child, source_bytes, file_path, class_stack, out)

    def _handle_def(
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

        if def_node.type == "function_definition":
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
        elif def_node.type == "class_definition":
            out.append(
                Symbol(
                    name=qualified,
                    kind="class",
                    file_path=file_path,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    start_line=span_node.start_point[0] + 1,
                    end_line=span_node.end_point[0] + 1,
                    signature=_signature_line(def_node, source_bytes),
                )
            )
            body = def_node.child_by_field_name("body")
            if body is not None:
                self._walk(body, source_bytes, file_path, [*class_stack, name], out)
