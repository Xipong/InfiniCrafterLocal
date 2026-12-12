"""Model view of graph operands; never evaluate IL or modify the capture."""
from __future__ import annotations

from collections import defaultdict
import json
import math
from typing import Any

from .mechanics_context import _GRAPH_FIELDS, _GRAPH_ROW_FIELDS

_LITERAL_READING = (
    "In values inputs, a string is a local value ID; a number is an inline IL const integer, "
    'and ["ldc.r4",n] or ["ldc.r8",n] is an inline IL literal at that original precision. '
    '["ldarg",slot,site] reads the original argument slot at the given IL site, '
    "not at the consuming instruction. Repeated sites name the same read. "
    "No arithmetic or branch is evaluated; scoped inputs are not live argument defaults."
)
_READING = (
    "In value inputs a string is a local value ID and an integer is an inline IL const. "
    '["ldc.r4",n] and ["ldc.r8",n] keep native precision. ["ldarg",slot,site] reads the argument '
    'at the original IL site, and ["ldfld",member,receiver,site] reads members[member] on that receiver '
    "at the original site, not at the consumer. Repeated sites name the same read. "
    "Other input arrays are typed IL expressions [opcode,...operands]. Keep the operand order, "
    "numeric conversions and native overflow/float semantics; no expression or branch was evaluated."
)
# These operations consume stack values only, with no checked arithmetic,
# memory access or implicit invocation. Preserve each exact IL opcode.
_EXPRESSIONS = {
    "add": 2, "sub": 2, "mul": 2, "neg": 1,
    "and": 2, "or": 2, "xor": 2, "not": 1,
    "shl": 2, "shr": 2, "shr.un": 2,
    "conv.i4": 1, "conv.u4": 1, "conv.r4": 1, "conv.r8": 1,
    "ceq": 2, "clt": 2, "clt.un": 2, "cgt": 2, "cgt.un": 2,
}


def known_graph_operand(value: Any) -> bool:
    if isinstance(value, str) or type(value) is int:
        return True
    if not isinstance(value, list) or not value or not isinstance(value[0], str):
        return False
    op, *args = value
    if op in ("ldc.r4", "ldc.r8"):
        return len(args) == 1 and type(args[0]) in (int, float)
    if op == "ldarg":
        return len(args) == 2 and type(args[0]) is int and isinstance(args[1], str)
    if op == "ldfld":
        return len(args) == 3 and type(args[0]) is int and known_graph_operand(args[1]) and isinstance(args[2], str)
    return _EXPRESSIONS.get(op) == len(args) and all(known_graph_operand(v) for v in args)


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


def inline_graph_immediates(graph: Any, *, expressions: bool = True) -> None:
    """Lift literal operands and single-use expressions in a recognized graph.

    A row selected as a statement, control dependency, edge coordinate or
    possible write is not a disposable operand. Cross-block dependencies and
    unfamiliar instructions stay in their original representation.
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
    reading = _READING if expressions else _LITERAL_READING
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
        result = _inline(rows, roots, fold_expressions=expressions)
        if result is not None:
            inlined, gain = result
            saved += gain
            plans.append((node, inlined))
    if saved > _size({"operandReading": reading}):
        for node, rows in plans:
            node["values"] = rows
        graph["operandReading"] = reading


def _inline(rows: dict[str, Any], roots: set[str], *, fold_expressions: bool = True) -> tuple[dict[str, Any], int] | None:
    usages: dict[str, tuple[int, int, str]] = {}
    for identity, row in rows.items():
        if (not isinstance(identity, str) or not isinstance(row, list) or len(row) != 4 or not isinstance(row[0], str)
                or not isinstance(row[2], list) or any(not isinstance(i, str) for i in row[2])
                or type(row[3]) is not int):
            return None
        for key in row[2]:
            block, count, _ = usages.get(key, (row[3], 0, ""))
            usages[key] = (block if block == row[3] else -1, count + 1, identity)
    replacements: dict[str, Any] = {}
    expressions: dict[str, tuple[str, Any, list[str]]] = {}
    saved = 0
    for key, (op, operand, inputs, block) in rows.items():
        use_block, count, consumer = usages.get(key, (-1, 0, ""))
        if key in roots or use_block != block or block < 0:
            continue
        if inputs:
            # One consuming instruction at a later actual IL offset. This
            # bounds tree size and excludes cycles/synthetic stack-join IDs.
            if (not fold_expressions or count != 1 or not key.isascii() or not key.isdecimal() or not consumer.isascii()
                    or not consumer.isdecimal() or (len(key), key) >= (len(consumer), consumer)):
                continue
            if (op == "ldfld" and len(inputs) == 1 and isinstance(operand, dict)
                    and set(operand) == {"member"} and type(operand["member"]) is int and operand["member"] >= 0):
                term = [op, operand["member"], *inputs, key]
            elif operand is None and _EXPRESSIONS.get(op) == len(inputs):
                term = [op, *inputs]
            else:
                continue
        elif op == "const" and type(operand) is int:
            term: Any = operand
        elif op in ("ldc.r4", "ldc.r8") and (type(operand) is int or type(operand) is float and math.isfinite(operand)):
            term = [op, operand]
        elif op == "ldarg" and type(operand) is int and operand >= 0 and key.isascii() and key.isdecimal():
            term = [op, operand, key]
        else:
            continue
        key_size = _size(key)
        # One removed object member (including its colon/comma), plus the
        # exact size delta at each input. Single-use subexpressions carry
        # each original input into the consuming row exactly once.
        gain = key_size + _size(rows[key]) + 2 + count * (key_size - _size(term))
        if gain > 0:
            if inputs:
                expressions[key] = (op, operand, inputs)
            else:
                replacements[key] = term
            saved += gain
    if not replacements and not expressions:
        return None

    # Leave large expression islands split at a real source ID so the model
    # never has to read an unbounded nested expression.
    consumers: dict[str, int] = {}
    for key in sorted(expressions, key=lambda identifier: (len(identifier), identifier), reverse=True):
        consumer = usages[key][2]
        depth = consumers.get(consumer, 0)
        if depth >= 6:
            op, operand, inputs = expressions.pop(key)
            term = [op, operand["member"], *inputs, key] if op == "ldfld" else [op, *inputs]
            saved -= 2 * _size(key) + _size(rows[key]) + 2 - _size(term)
        else:
            consumers[key] = depth + 1

    def render(key: str) -> Any:
        if key not in expressions:
            return replacements.get(key, key)
        op, operand, inputs = expressions[key]
        terms = [render(i) for i in inputs]
        return [op, operand["member"], *terms, key] if op == "ldfld" else [op, *terms]

    return ({key: [op, operand, [render(i) for i in inputs], block]
             for key, (op, operand, inputs, block) in rows.items()
             if key not in replacements and key not in expressions}, saved)
