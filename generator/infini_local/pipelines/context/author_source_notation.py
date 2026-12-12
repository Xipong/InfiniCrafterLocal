"""Lossless, local reading notation for repeated Author source diagnostics.

This is a presentation-only normalization after the stage view is complete.
Native captures, code, coverage decisions and the authored runtime are unchanged.
Recognized diagnostics, source locations and repeated code blocks are projected.
Every source record retains its metadata and its exact reconstructed code.
"""
from __future__ import annotations

import copy
import json
import os
from collections import defaultdict
import re
from typing import Any

_EFFECT_SITE = re.compile(
    r"(?P<context>motion_source|motion_dispatch_effect):"
    r"(?P<method>[A-Za-z0-9_.]+):effect_source_site@"
    r"(?P<offset>0|[1-9][0-9]*):(?P<reason>effect_source_site_count_bound)\Z"
)
_LITERAL_KEYS = {"tooltipLines", "tooltipSource", "generatedParent"}
_MIN_SOURCE_BLOCK = 1024
_MIN_ENTRY_CONDITION = 512
_DIAGNOSTIC_READING = (
    "An unresolved row with context, method, reason and ilOffsets records the same extraction failure "
    "at every listed native IL offset, in order, including repetitions. Its exact diagnostic strings are "
    "context + ':' + method + ':effect_source_site@' + offset + ':' + reason. "
    "These are unknown source effects, not proved absence or executed behavior. Other entries remain literal."
)
_LOCATION_READING = (
    "Predicate ilSites are the original native IL sites, not evaluated conditions. Each site gives its "
    "ilOffset and sourceLines: inclusive [first,last] line ranges in the enclosing sourceRecord's C# code, "
    "or null when source mapping is unavailable. Order and repeated ranges/sites are retained. "
    "A mapped site expands to mapping=source_lines with locations containing that same ilOffset, "
    "startLine and endLine; null expands to mapping=unavailable. "
    "An ilSites predicate expands to sourceSites plus mapping=raw_predicate_sites."
)


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _effect_site(row: Any) -> re.Match[str] | None:
    match = _EFFECT_SITE.fullmatch(row) if isinstance(row, str) else None
    if match is None:
        return None
    offset = match["offset"]
    # Native IL offsets are nonnegative Int32 values. Unknown/future values
    # remain literal, before int() can reject an arbitrarily long digit string.
    if len(offset) > 10 or (len(offset) == 10 and offset > "2147483647"):
        return None
    return match


def _diagnostic_runs(rows: list[Any]) -> list[Any]:
    """Group adjacent exact diagnostic patterns, never reorder or deduplicate."""
    result: list[Any] = []
    index = 0
    while index < len(rows):
        match = _effect_site(rows[index])
        if match is None:
            result.append(copy.deepcopy(rows[index]))
            index += 1
            continue
        group = {key: match[key] for key in ("context", "method", "reason")}
        offsets = [int(match["offset"])]
        end = index + 1
        while end < len(rows):
            following = _effect_site(rows[end])
            if following is None or any(following[key] != group[key] for key in group):
                break
            offsets.append(int(following["offset"]))
            end += 1
        grouped = {**group, "ilOffsets": offsets}
        original = rows[index:end]
        result.extend([grouped] if _size(grouped) < _size(original) else copy.deepcopy(original))
        index = end
    return result


def _source_sites(value: dict[str, Any]) -> dict[str, Any] | None:
    """Name IL sites and line ranges directly, without nested repeated offsets."""
    if (set(value) != {"id", "sourceSites", "mapping"}
            or not isinstance(value["id"], str) or not value["id"]
            or value["mapping"] != "raw_predicate_sites"
            or not isinstance(value["sourceSites"], list) or not value["sourceSites"]):
        return None
    sites = []
    for site in value["sourceSites"]:
        if (not isinstance(site, dict) or type(site.get("ilOffset")) is not int
                or site["ilOffset"] < 0):
            return None
        if set(site) == {"mapping", "ilOffset"} and site["mapping"] == "unavailable":
            sites.append({"ilOffset": site["ilOffset"], "sourceLines": None})
            continue
        if (set(site) != {"mapping", "ilOffset", "locations"} or site["mapping"] != "source_lines"
                or not isinstance(site["locations"], list) or not site["locations"]):
            return None
        lines = []
        for row in site["locations"]:
            if (not isinstance(row, dict) or set(row) != {"ilOffset", "startLine", "endLine"}
                    or type(row["ilOffset"]) is not int or row["ilOffset"] != site["ilOffset"]
                    or type(row["startLine"]) is not int or type(row["endLine"]) is not int
                    or not 1 <= row["startLine"] <= row["endLine"]):
                return None
            lines.append([row["startLine"], row["endLine"]])
        sites.append({"ilOffset": site["ilOffset"], "sourceLines": lines})
    result = {"id": value["id"], "ilSites": sites}
    return result if _size(result) < _size(value) else None


def _map_dict(value: dict, transform, owned: bool) -> dict:
    if not owned:
        return {key: transform(key, child) for key, child in value.items()}
    result = value
    for key, child in value.items():
        updated = transform(key, child)
        if updated is not child:
            if result is value:
                result = value.copy()
            result[key] = updated
    return result


def _map_list(value: list, transform, owned: bool) -> list:
    if not owned:
        return [transform(child) for child in value]
    result = value
    for index, child in enumerate(value):
        updated = transform(child)
        if updated is not child:
            if result is value:
                result = value.copy()
            result[index] = updated
    return result


def compact_author_parent_context(context: dict[str, Any], *, owned: bool = False) -> dict[str, Any]:
    """Keep all current-stage facts with a self-contained, reversible notation.

    No provider/runtime schema or additional model action is involved. Existing
    source references retain their indices and scopes. Shared code blocks have
    a separate, explicitly named table and never change nativeSourceFacts indices.
    Literal/generated data and unrecognized rows are never interpreted.
    An owned stage view can share unchanged branches between alternatives;
    neither branch is mutated while selecting the final wire representation.
    """
    has_long_condition = False
    has_diagnostics = False

    def collision(value: Any) -> bool:
        nonlocal has_long_condition, has_diagnostics
        if isinstance(value, dict):
            if isinstance(value.get("entryCondition"), str) and len(value["entryCondition"]) >= _MIN_ENTRY_CONDITION:
                has_long_condition = True
            if not has_diagnostics:
                gaps = value.get("unresolved")
                has_diagnostics = "sourceSites" in value or (
                    isinstance(gaps, list) and any(_effect_site(gap) for gap in gaps))
            if ("parentContextNotation" in value or "byILBlock" in value or "conditionRuns" in value
                    or "unknownMotionSites" in value or len(value) == 2 and "id" in value and "ilSites" in value
                    or len(value) == 4 and "ilOffsets" in value and {"context", "method", "reason"} <= value.keys()):
                return True
            for key, child in value.items():
                if isinstance(child, (dict, list)) and key not in _LITERAL_KEYS and collision(child):
                    return True
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, (dict, list)) and collision(child):
                    return True
        return False

    # A future literal using our output notation cannot be distinguished from
    # a projected row by the reader. Keep the complete context literal instead.
    if collision(context):
        return context if owned else copy.deepcopy(context)
    used: set[str] = set()

    def visit(value: Any) -> Any:
        if isinstance(value, list):
            return _map_list(value, visit, owned)
        if not isinstance(value, dict):
            return value if owned else copy.deepcopy(value)
        sites = _source_sites(value)
        if sites is not None:
            used.add("sourceLocations")
            return sites
        def update(key: str, child: Any) -> Any:
            if key in _LITERAL_KEYS:
                return child if owned else copy.deepcopy(child)
            if key == "unresolved" and isinstance(child, list):
                grouped = _diagnostic_runs(child)
                if grouped != child:
                    used.add("unresolvedDiagnostics")
                    return grouped
                return child if owned else grouped
            return visit(child)
        return _map_dict(value, update, owned)

    selected = context
    if has_diagnostics:
        result = visit(context)
        guides = {"unresolvedDiagnostics": _DIAGNOSTIC_READING, "sourceLocations": _LOCATION_READING}
        if used:
            result = {"parentContextNotation": {key: text for key, text in guides.items() if key in used}, **result}
            if _size(result) < _size(context):
                selected = result
    text = compact_author_source_text(selected, owned=owned)
    if has_long_condition:
        text = _share_local_entry_condition(text, owned=owned)
    return _compact_native_runs(text)


_SOURCE_TEXT_READING = (
    "sourceTextParts concatenates literal strings and nativeSourceText[sourceText] entries in order "
    "to recover the record's exact C# code, including all line endings. Source-line mappings refer to "
    "that reconstructed code. Each record keeps its own identity, guards, coverage and provenance; "
    "shared text does not make records or their execution equivalent."
)
_SOURCE_TEXT_VALUE_READING = (
    " A nativeSourceFacts entry {sourceTextValueParts:[...]} uses the same concatenation to represent "
    "a string, not an object. Every sourceSameAs reference to that entry still resolves to the exact "
    "original string, including references outside code; existing indices are unchanged."
)
_SOURCE_TEXT_KEYS = {"sourceTextParts", "sourceTextValueParts", "nativeSourceText", "sourceTextNotation", "sourceText"}
_SOURCE_CODE_COVERAGE = {
    "approximate_identity_ast_regions", "approximate_identity_ast_method",
    "conditional_ast_regions", "identity_specialized_method", "whole_method",
}


_TextGroups = dict[tuple[str, str], list[tuple[dict[str, Any], str, int | None]]]


def compact_author_source_text(context: dict[str, Any], *, owned: bool = False) -> dict[str, Any]:
    """Collect both alternatives once; materialize only profitable edits.

    Adding a pooled body can shorten a group's common blocks. Compare the
    complete alternatives, including their guides, against the original.
    """
    def records(value: Any):
        if isinstance(value, dict):
            yield value
            for key, child in value.items():
                if key not in _LITERAL_KEYS:
                    yield from records(child)
        elif isinstance(value, list):
            for child in value:
                yield from records(child)

    facts = context.get("nativeSourceFacts", [])
    if not isinstance(facts, list):
        facts = []

    def code_value(value: Any) -> tuple[str, int | None] | None:
        """Follow only exact existing references, retaining the terminal string's slot."""
        index = None
        seen: set[int] = set()
        while isinstance(value, dict) and set(value) == {"sourceSameAs"}:
            index = value["sourceSameAs"]
            if type(index) is not int or not 0 <= index < len(facts) or index in seen:
                return None
            seen.add(index)
            value = facts[index]
        return (value, index) if isinstance(value, str) else None

    inline: _TextGroups = defaultdict(list)
    pooled: _TextGroups = defaultdict(list)
    has_pooled = False
    for row in records(context):
        if _SOURCE_TEXT_KEYS.intersection(row):
            return context if owned else copy.deepcopy(context)
        method, coverage = row.get("method"), row.get("coverage")
        if (isinstance(method, str) and isinstance(coverage, str)
                and coverage in _SOURCE_CODE_COVERAGE):
            resolved = code_value(row.get("code"))
            if resolved is not None:
                pooled[method, coverage].append((row, *resolved))
                if resolved[1] is None:
                    inline[method, coverage].append((row, *resolved))
                else:
                    has_pooled = True
    best = context
    alternatives = (inline, pooled) if has_pooled else (inline,)
    for groups in alternatives:
        proposal = _compact_author_source_text(context, groups, owned=owned)
        if proposal is not context and _size(proposal) < _size(best):
            best = proposal
    return copy.deepcopy(context) if best is context and not owned else best


def _compact_author_source_text(context: dict[str, Any], groups: _TextGroups, *, owned: bool) -> dict[str, Any]:
    """Plan exact prefix, distinct middle and suffix without modifying the input.

    Method and coverage only group comparisons. Actual character equality
    establishes sharing. Existing references keep their original indices.
    """
    facts = context.get("nativeSourceFacts", [])
    edits: dict[int, dict[str, Any]] = {}
    shared: list[str] = []
    changed_facts: dict[int, dict[str, Any]] = {}
    for entries in groups.values():
        if len(entries) < 2 or any(slot in changed_facts for _, _, slot in entries if slot is not None):
            continue
        codes = [code for _, code, _ in entries]
        # A common block can never exceed the shortest complete body.
        if min(map(len, codes)) < _MIN_SOURCE_BLOCK:
            continue
        prefix = os.path.commonprefix(codes)
        prefix = prefix[:prefix.rfind("\n") + 1]
        suffix = os.path.commonprefix([code[len(prefix):][::-1] for code in codes])[::-1]
        suffix = suffix[suffix.find("\n") + 1:] if "\n" in suffix else ""
        # Share substantial readable bodies, not boilerplate headers or short lines.
        # This is an encoding threshold, never an evidence truncation/budget.
        prefix = prefix if len(prefix) >= _MIN_SOURCE_BLOCK and prefix.count("\n") >= 2 else ""
        suffix = suffix if len(suffix) >= _MIN_SOURCE_BLOCK and suffix.count("\n") >= 2 else ""
        if not prefix and not suffix:
            continue
        index = len(shared)
        blocks = [part for part in (prefix, suffix) if part]
        replacements = []
        pooled: dict[int, dict[str, Any]] = {}
        originals = []
        for row, code, slot in entries:
            middle = code[len(prefix):len(code) - len(suffix)] if suffix else code[len(prefix):]
            pieces: list[Any] = []
            if prefix:
                pieces.append({"sourceText": index})
            if middle:
                pieces.append(middle)
            if suffix:
                pieces.append({"sourceText": index + bool(prefix)})
            if slot is None:
                originals.append(row)
                replacements.append((row, {("sourceTextParts" if key == "code" else key):
                                          (pieces if key == "code" else value) for key, value in row.items()}))
            elif slot not in pooled:
                # One physical string may have many code and non-code readers.
                # Replace its value once, without inlining or renumbering aliases.
                originals.append(facts[slot])
                pooled[slot] = {"sourceTextValueParts": pieces}
        projected = [replacement for _, replacement in replacements] + list(pooled.values())
        if _size(projected) + _size(blocks) >= _size(originals):
            continue
        shared.extend(blocks)
        edits.update((id(row), replacement) for row, replacement in replacements)
        changed_facts.update(pooled)
    if not shared:
        return context

    def project(value: Any) -> Any:
        if isinstance(value, dict):
            row = edits.get(id(value), value)
            return _map_dict(row, lambda k, v: (v if owned else copy.deepcopy(v)) if k in _LITERAL_KEYS else project(v), owned)
        if isinstance(value, list):
            return _map_list(value, project, owned)
        return value if owned else copy.deepcopy(value)

    if changed_facts:
        context = {**context, "nativeSourceFacts": [changed_facts.get(i, v) for i, v in enumerate(facts)]}
    result = project(context)
    result["nativeSourceText"] = shared
    result["sourceTextNotation"] = _SOURCE_TEXT_READING + (_SOURCE_TEXT_VALUE_READING if changed_facts else "")
    return result


_ENTRY_CONDITION_READING = (
    "In sourceTextParts, {entryCondition:true} inserts this same record's complete entryCondition string. "
    "Concatenate the pieces in order to reconstruct the exact code; it does not evaluate or waive the guard. "
    "Source paths and snippets remain conditional static evidence, not observed gameplay."
)


def _share_local_entry_condition(context: dict[str, Any], *, owned: bool = False) -> dict[str, Any]:
    """Reference one long, verbatim sibling guard instead of repeating its text.

    No source is parsed or inferred. Each changed record retains the full
    readable condition locally and two literal surrounding code fragments.
    Existing tables, scopes, conditions and dependencies are untouched.
    """
    def collision(value: Any) -> bool:
        if isinstance(value, dict):
            if set(value) == {"entryCondition"} and value["entryCondition"] is True:
                return True
            return any(collision(v) for k, v in value.items() if k not in _LITERAL_KEYS)
        return isinstance(value, list) and any(collision(v) for v in value)

    if collision(context):
        return context if owned else copy.deepcopy(context)
    changed = False

    def visit(value: Any) -> Any:
        nonlocal changed
        if isinstance(value, list):
            return _map_list(value, visit, owned)
        if not isinstance(value, dict):
            return value if owned else copy.deepcopy(value)
        result = _map_dict(value, lambda k, v: (v if owned else copy.deepcopy(v)) if k in _LITERAL_KEYS else visit(v), owned)
        code, condition = result.get("code"), result.get("entryCondition")
        if (isinstance(code, str) and isinstance(condition, str) and len(condition) >= _MIN_ENTRY_CONDITION
                and "sourceTextParts" not in result
                and result.get("coverage") == "conditional_source_region; external_inputs_explicit"
                and code.count(condition) == 1):
            prefix, suffix = code.split(condition)
            candidate = {k: v for k, v in result.items() if k != "code"}
            candidate["sourceTextParts"] = [prefix, {"entryCondition": True}, suffix]
            if _size(candidate) < _size(result):
                result = candidate
                changed = True
        return result

    result = visit(context)
    if not changed:
        return result
    old_reading = result.get("sourceTextNotation")
    if old_reading is not None and not isinstance(old_reading, str):
        return context if owned else copy.deepcopy(context)
    result["sourceTextNotation"] = ((old_reading + " ") if old_reading else "") + _ENTRY_CONDITION_READING
    return result if _size(result) < _size(context) else copy.deepcopy(context)


# Wire-only notation, local to the row it describes. No additional lookup
# tables and no reassignment of native source or predicate IDs.
_RUN_READING = {
    "byILBlock": (
        "values.byILBlock groups adjacent IL rows as [block, [id, opcode, operand, ...inputIDs], ...]. "
        "Each id still means [opcode, operand, inputIDs, block]. Row order is source order, not execution."
    ),
    "conditionRuns": (
        "enclosingConditions.conditionRuns groups adjacent tests needing the same requiredArm. "
        "Each listed condition requires that arm, in order, including duplicates. Other entries stay literal."
    ),
    "unknownMotionSites": (
        "Each unknownMotionSites pair [program, IL offset] is a separate unknown at "
        "prefix[program].graphCapture: effect_source_site@offset:effect_source_site_count_bound. "
        "These extraction limits do not prove the absence of effects."
    ),
}
_MOTION_PATH = re.compile(r"(.+\.attackReference\.motion\.programs)\[(0|[1-9][0-9]{0,9})\]\.graphCapture")
_MOTION_GAP = re.compile(r"effect_source_site@(0|[1-9][0-9]{0,9}):effect_source_site_count_bound")


def _block_values(values: Any, *, immediates: bool = False) -> dict[str, Any] | None:
    if not isinstance(values, dict) or len(values) < 4:
        return None
    if immediates:
        from .graph_immediates import known_graph_operand
    else:
        def known_graph_operand(value: Any) -> bool:
            return isinstance(value, str)

    blocks: list[list[Any]] = []
    for identity, row in values.items():
        if not isinstance(identity, str) or not isinstance(row, list) or len(row) != 4:
            return None
        opcode, operand, inputs, block = row
        if (type(block) is not int or block < 0 or not isinstance(opcode, str)
                or not isinstance(inputs, list) or not all(known_graph_operand(v) for v in inputs)):
            return None
        if not blocks or blocks[-1][0] != block:
            blocks.append([block])
        blocks[-1].append([identity, opcode, operand, *inputs])
    return {"byILBlock": blocks}


def _condition_runs(rows: Any) -> dict[str, Any] | None:
    if not isinstance(rows, list) or len(rows) < 3:
        return None
    result: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        if set(row) == {"sourceSameAs"}:
            result.append(row)  # existing references delimit runs
            continue
        if (set(row) != {"condition", "requiredArm"} or not isinstance(row["condition"], str)
                or row["requiredArm"] not in ("true", "false")):
            return None
        if not result or row["requiredArm"] != result[-1].get("requiredArm"):
            result.append({"requiredArm": row["requiredArm"], "conditions": []})
        result[-1]["conditions"].append(row["condition"])
    return {"conditionRuns": result}


def _motion_site(row: Any) -> tuple[str, int, int] | None:
    if not isinstance(row, dict) or set(row) != {"sourcePath", "value"}:
        return None
    value = row["value"]
    if (not isinstance(value, dict) or set(value) != {"coverage", "unresolved"}
            or value["coverage"] != "unknown" or not isinstance(value["unresolved"], str)
            or not isinstance(row["sourcePath"], str)):
        return None
    gap = _MOTION_GAP.fullmatch(value["unresolved"])
    path = _MOTION_PATH.fullmatch(row["sourcePath"]) if gap else None
    if not gap or not path or max(int(path[2]), int(gap[1])) > 2147483647:
        return None
    return path[1], int(path[2]), int(gap[1])


def _motion_runs(rows: Any) -> list[Any] | None:
    if not isinstance(rows, list) or len(rows) < 2:
        return None
    result = []
    previous = None
    grouped = False
    for row in rows:
        site = _motion_site(row)
        if site and previous and site[0] == previous[0]:
            if "unknownMotionSites" not in result[-1]:
                result[-1] = {"prefix": site[0], "coverage": "unknown", "unknownMotionSites": [list(previous[1:])]}
            result[-1]["unknownMotionSites"].append(list(site[1:]))
            grouped = True
        else:
            result.append(row)
        previous = site
    return result if grouped else None


def _compact_native_runs(context: dict[str, Any]) -> dict[str, Any]:
    """Visit only the three known owner paths, never the whole dossier again."""
    parents = context.get("parents")
    if not isinstance(parents, dict):
        return context
    plans: dict[str, list[tuple[int, tuple, Any]]] = defaultdict(list)

    def plan(kind: str, path: tuple, original: Any, proposal: Any) -> None:
        if proposal is not None:
            saved = _size(original) - _size(proposal)
            if saved > 0:
                plans[kind].append((saved, path, proposal))

    def read(value: Any, *names: str) -> Any:
        for name in names:
            if not isinstance(value, dict):
                return None
            value = value.get(name)
        return value

    for label, parent in parents.items():
        raw = read(parent, "packet", "raw")
        if not isinstance(raw, dict) or "generatedParent" in raw:
            continue
        root = ("parents", label, "packet", "raw")
        graph = read(raw, "item", "parentSourceGraph")
        nodes = read(graph, "nodes")
        if (isinstance(nodes, list) and graph.get("source") == "parent_reachable_compiled_source_graph"
                and type(graph.get("version")) is int and graph["version"] == 1):
            for i, node in enumerate(nodes):
                values = read(node, "values")
                plan("byILBlock", (*root, "item", "parentSourceGraph", "nodes", i, "values"),
                     values, _block_values(values, immediates="operandReading" in graph))
        mechanics = raw.get("mechanics")
        dispatch = read(mechanics, "itemRules", "nativeItemDispatchReference")
        roots = read(dispatch, "roots")
        if (isinstance(roots, list) and dispatch.get("source") == "conditional_native_item_dispatch_csharp"
                and type(dispatch.get("version")) is int and dispatch["version"] == 1):
            for i, entry in enumerate(roots):
                records = read(entry, "records")
                if not isinstance(records, list):
                    continue
                for j, record in enumerate(records):
                    if read(record, "coverage") != "conditional_source_region_with_unresolved_inputs":
                        continue
                    rows = record.get("enclosingConditions")
                    plan("conditionRuns", (*root, "mechanics", "itemRules", "nativeItemDispatchReference",
                                           "roots", i, "records", j, "enclosingConditions"), rows, _condition_runs(rows))
        facts = read(mechanics, "uncertainty", "sourceFacts")
        plan("unknownMotionSites", (*root, "mechanics", "uncertainty", "sourceFacts"), facts, _motion_runs(facts))

    # Copy only the edited paths: another packet or a protected tooltip can
    # refer to the very same Python list, but must keep its literal representation.
    def replace(root: Any, path: tuple, value: Any) -> Any:
        if not path:
            return value
        edited = root.copy()
        edited[path[0]] = replace(root[path[0]], path[1:], value)
        return edited

    guides = dict(context.get("parentContextNotation", {}))
    for kind, entries in plans.items():
        guide = {kind: _RUN_READING[kind]}
        if sum(saved for saved, _, _ in entries) <= _size({"parentContextNotation": guide}):
            continue
        guides.update(guide)
        for _, path, value in entries:
            context = replace(context, path, value)
    if not guides:
        return context
    return {"parentContextNotation": guides,
            **{name: value for name, value in context.items() if name != "parentContextNotation"}}
