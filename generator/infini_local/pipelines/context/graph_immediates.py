"""Model view of graph operands; never evaluate IL or modify the capture."""
from __future__ import annotations

from collections import defaultdict
import json
import math
from typing import Any

from .mechanics_context import _GRAPH_FIELDS, _GRAPH_ROW_FIELDS

_READING = (
    "In values inputs, a string is a local value ID; a number is an inline IL const integer, "
    'and ["ldc.r4",n] or ["ldc.r8",n] is an inline IL literal at that original precision. '
    '["ldarg",slot,site] reads the original argument slot at the given IL site, '
    "not at the consuming instruction. Repeated sites name the same read. "
    "No arithmetic or branch is evaluated; scoped inputs are not live argument defaults."
)
_ROW_FIELDS = _GRAPH_ROW_FIELDS["nodes"] | {"bodySource"}
_EDGE_FIELDS = _GRAPH_ROW_FIELDS["edges"] | {"argumentBindings"}


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _externally_used(node: dict[str, Any], edges: list[dict[str, Any]]) -> set[str] | None:
    """IDs named outside inputs must retain their rows and offsets."""
    roots = set()
    for stmt in node.get("statements", []):
        if not isinstance(stmt, str):
            return None
        roots.add(stmt)
    for block in node.get("blocks", []):
        if (not isinstance(block, list) or len(block) != 4 or type(block[0]) is not int
                or not isinstance(block[1], list) or any(type(i) is not int for i in block[1])
                or block[2] is not None and type(block[2]) is not int
                or not isinstance(block[3], list) or any(not isinstance(i, str) for i in block[3])):
            return None
        if block[2] is not None:
            roots.add(str(block[2]))
        roots.update(block[3])
    writes = node.get("possibleLocalWrites", {})
    if not isinstance(writes, dict):
        return None
    for target, sources in writes.items():
        if not isinstance(target, str) or not isinstance(sources, list) or any(not isinstance(i, str) for i in sources):
            return None
        roots.add(target)
        roots.update(sources)

    def coordinates(value: Any) -> None:
        # Some edge kinds carry structured identity/provenance. Over-retain
        # any matching numeric coordinate rather than infer an edge grammar.
        if isinstance(value, dict):
            for child in value.values():
                coordinates(child)
        elif isinstance(value, list):
            for child in value:
                coordinates(child)
        elif isinstance(value, str) or type(value) is int:
            roots.add(str(value))

    for name in ("nativeIdentity", "blockedIdentityReads"):
        coordinates(node.get(name))
    for edge in edges:
        coordinates(edge.get("at"))
        coordinates(edge.get("context"))
        coordinates(edge.get("argumentBindings"))
    return roots


def inline_graph_immediates(graph: Any) -> None:
    """Replace pure literal rows by literal operands only in a recognized graph.

    A row selected as a statement, control dependency, edge coordinate or
    possible write is not a disposable operand. Cross-block loads, live values
    and every unknown graph shape remain in their original representation.
    Call only on the owned Author view, after whole-method binding.
    """
    if (not isinstance(graph, dict) or set(graph) - _GRAPH_FIELDS
            or graph.get("source") != "parent_reachable_compiled_source_graph"
            or type(graph.get("version")) is not int or graph["version"] != 1
            or not isinstance(graph.get("nodes"), list) or not isinstance(graph.get("edges"), list)):
        return
    by_node: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for edge in graph["edges"]:
        if (not isinstance(edge, dict) or set(edge) - _EDGE_FIELDS
                or "from" in edge and type(edge["from"]) is not int):
            return
        if "from" in edge:
            by_node[edge["from"]].append(edge)
    plans = []
    saved = 0
    for node in graph["nodes"]:
        if (not isinstance(node, dict) or set(node) - _ROW_FIELDS or "fragments" in node
                or type(node.get("id")) is not int or not isinstance(node.get("values"), dict)
                or not isinstance(node.get("statements", []), list) or not isinstance(node.get("blocks", []), list)):
            continue
        rows = node["values"]
        roots = _externally_used(node, by_node.get(node["id"], []))
        if roots is None:
            continue
        result = _inline(rows, roots)
        if result is not None:
            inlined, gain = result
            saved += gain
            plans.append((node, inlined))
    if saved > _size({"operandReading": _READING}):
        for node, rows in plans:
            node["values"] = rows
        graph["operandReading"] = _READING


def _inline(rows: dict[str, Any], roots: set[str]) -> tuple[dict[str, Any], int] | None:
    usages: dict[str, tuple[int, int]] = {}
    for identity, row in rows.items():
        if (not isinstance(identity, str) or not isinstance(row, list) or len(row) != 4 or not isinstance(row[0], str)
                or not isinstance(row[2], list) or any(not isinstance(i, str) for i in row[2])
                or type(row[3]) is not int):
            return None
        for key in row[2]:
            block, count = usages.get(key, (row[3], 0))
            usages[key] = (block if block == row[3] else -1, count + 1)
    replacements: dict[str, Any] = {}
    saved = 0
    for key, (op, operand, inputs, block) in rows.items():
        use_block, count = usages.get(key, (-1, 0))
        if key in roots or inputs or use_block != block or block < 0:
            continue
        if op == "const" and type(operand) is int:
            term: Any = operand
        elif op in ("ldc.r4", "ldc.r8") and (type(operand) is int or type(operand) is float and math.isfinite(operand)):
            term = [op, operand]
        elif op == "ldarg" and type(operand) is int and operand >= 0 and key.isascii() and key.isdecimal():
            term = [op, operand, key]
        else:
            continue
        key_size = _size(key)
        # One removed object member (including its colon/comma), plus the
        # exact size delta at each input. A consumer always survives: by
        # definition every removed row has no inputs of its own.
        gain = key_size + _size(rows[key]) + 2 + count * (key_size - _size(term))
        if gain > 0:
            replacements[key] = term
            saved += gain
    if not replacements:
        return None
    return ({key: [op, operand, [replacements.get(i, i) for i in inputs], block]
             for key, (op, operand, inputs, block) in rows.items() if key not in replacements}, saved)
