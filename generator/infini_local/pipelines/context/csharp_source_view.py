"""Read-only projection of producer-certified native C# source.

The native capture keeps its original graphs. This owner only replaces explicitly
named, certificate-matched graph locations in a detached model-facing copy.
"""
from __future__ import annotations

import copy
import hashlib
import re
from typing import Any

from infini_local.pipelines.context.attack_behavior import (
    _PROGRAM_FIELDS, _ROW_FIELDS, _identity_edge_index, _known_identity_receipt_fields,
    _method_definition_token, _projectile_identity, _same_graph_token, _same_projectile_identity,
)

SOURCE_READING = (
    "Read-only decompiled C# source, never executable Author code or an imported behavior. "
    "A certified whole-method C# record takes priority over a partial captured graph, regardless of size. "
    "Its proved identity specialization may replace it when smaller. Conditional region records compete "
    "with their matching graphs by size only after exact coverage checks. Unused source records stay diagnostic. "
    "nativeCSharpSourceRef resolves to nativeCSharpSource.records.id in this same parent reference. "
    "A whole_method record retains all its source branches; identity_specialized_method retains the producer-proven identity paths with explicit identitySpecialization limits; conditional_ast_regions retains only the "
    "producer-certified closed regions and their explicit entry/coverage limits. Source calls/hooks and "
    "enclosing flow are not evaluated. Record coverage, entry limits and unresolveds remain here; "
    "Uncovered graphCapture failures stay unknown; raw reader limits superseded by verified source stay in diagnostics. The view does not prove "
    "effects of unshown callees/property accessors, behavior under native detours/global aliases, or "
    "caller identity preservation. sourceLocation binds requiredPredicates IDs to certified IL/source "
    "locations; unavailable mappings remain unknown, never true conditions or guaranteed spawns."
)
_CERT = ("method", "sourceModuleVersionId", "sourceMethodSha256")
_REFERENCE_FIELDS = {"source", "version", "identityPredicates", "scope", "units", "motionDispatch",
    "motionDispatchEffects", "motion", "collision", "draw", "positionIntegration", "sourceMethods", "coverage",
    "admission", "nativeCSharpSource", "lifecycle", "interactionSources"}
_RECORD_FIELDS = {"id", *_CERT, "metadataToken", "assemblySha256", "decompiler", "coverage", "graphPaths",
    "code", "codeSha256", "locations", "unresolved", "entryGuards", "coveredWindows"}
_CAPTURE_FIELDS = _PROGRAM_FIELDS | {"identitySelected", "identitySelection", "identitySelectionUnavailable"}
_MODEL_SOURCE = "read_only_native_csharp_view"
_MODEL_SCOPE = ("Gameplay source view: code, entry conditions, coverage and unresolveds retain the selected certified representation. "
    "PE/IL/decompiler certificates, hashes and graph-proof paths remain in the raw diagnostic capture.")
_LIFECYCLE_SCOPE = ("Conditional source regions only. The original guard must be reached; enclosing flow, hooks, captured-entry identity preservation and all other Kill regions remain unknown. Live type/owner/state predicates are not evaluated. No source record proves execution or absence of other effects.")
_LIFECYCLE_CALL_SCOPE = ("conditional_lifecycle_source_candidate; full_guards_and_arguments_in_source_region; enclosing_flow_hooks_and_entry_identity_unknown; not_an_executed_spawn")


def project_lifecycle_source(reference: dict[str, Any]) -> dict[str, Any]:
    """Project the separate direct-source contract, never a tiny replacement graph.

    A malformed/new record is literal passthrough. Complete region code, live
    guards, call anchors, and all refusals survive independently of graph sizes.
    """
    out = copy.deepcopy(reference)
    if (reference.get("source") != "read_only_native_attack_source"
            or type(reference.get("version")) is not int or reference["version"] != 1
            or not set(reference) <= _REFERENCE_FIELDS):
        return out
    value = reference.get("lifecycle")
    fields = {"source", "version", "root", "relevanceIdentity", "scope", "records", "unresolved", "rootCertificate"}
    if (not isinstance(value, dict) or set(value) != fields
            or value["source"] != "verified_conditional_native_lifecycle_csharp"
            or type(value["version"]) is not int or value["version"] != 1 or value["root"] != "Kill"
            or not _same_projectile_identity(value["relevanceIdentity"], reference.get("identityPredicates"))
            or value["scope"] != _LIFECYCLE_SCOPE
            or not isinstance(value["unresolved"], list) or any(not isinstance(row, str) for row in value["unresolved"])
            or not isinstance(value["records"], list)):
        return out
    cert = _certificate(value["rootCertificate"])
    if (cert is None or set(value["rootCertificate"]) != set(_CERT) or cert[0] != "Terraria.Projectile.Kill"
            or not _sha(cert[2])):
        return out
    record_fields = {*_CERT, "id", "metadataToken", "assemblySha256", "decompiler", "coverage", "code",
                     "codeSha256", "entryCondition", "identityWitnesses", "spawnSites", "locations"}
    call_fields = {*_CERT, "at", "projectileTypes", "requiredPredicates", "unresolved"}
    projected, ids, sites = [], set(), set()
    for record in value["records"]:
        if (not isinstance(record, dict) or set(record) != record_fields or _certificate(record) != cert
                or not _integer(record["metadataToken"]) or not _sha(record["assemblySha256"])
                or not isinstance(record["code"], str) or not record["code"].strip()
                or not _sha(record["codeSha256"])
                or hashlib.sha256(record["code"].encode("utf-8")).hexdigest() != record["codeSha256"]
                or record["coverage"] != "conditional_closed_lexical_region"
                or not isinstance(record["entryCondition"], str) or not record["entryCondition"]
                or not record["code"].startswith("if (" + record["entryCondition"] + ")")
                or record["id"] != f'lifecycle:{cert[1]}:{record["metadataToken"]}:{record["codeSha256"]}'
                or record["id"] in ids):
            return out
        ids.add(record["id"])
        engine = record["decompiler"]
        if (not isinstance(engine, dict) or engine != {"name": "ICSharpCode.Decompiler", "version": "8.2.0.7535",
                "assemblySha256": "d174072a16aa758a39d160f70ce924103898fae2b8506b48f70d6909e25a1fd0",
                "settings": "csharp_default_no_indentation_v1"}):
            return out
        witnesses = record["identityWitnesses"]
        if not isinstance(witnesses, list) or not witnesses:
            return out
        for witness in witnesses:
            if (not isinstance(witness, dict) or set(witness) != {"field", "literal"}
                    or not isinstance(witness["field"], str) or witness["field"] not in {"Terraria.Projectile.type", "Terraria.Projectile.aiStyle"}
                    or type(witness["literal"]) is not int
                    or witness["literal"] != value["relevanceIdentity"][witness["field"].removeprefix("Terraria.")]):
                return out
        locations = record["locations"]
        if not isinstance(locations, list):
            return out
        anchors = set()
        for location in locations:
            if not isinstance(location, dict) or not _integer(location.get("ilOffset")) or location["ilOffset"] in anchors:
                return out
            anchors.add(location["ilOffset"])
            if set(location) == {"ilOffset", "unresolved"}:
                if location["unresolved"] != "decompiler_source_location_unavailable":
                    return out
            elif (set(location) != {"ilOffset", "startLine", "endLine"}
                    or not _integer(location["startLine"]) or not _integer(location["endLine"])
                    or not 1 <= location["startLine"] <= location["endLine"] <= len(record["code"].split("\n"))):
                return out
        if not isinstance(record["spawnSites"], list) or not record["spawnSites"]:
            return out
        calls = []
        for call in record["spawnSites"]:
            if (not isinstance(call, dict) or set(call) != call_fields or _certificate(call) != cert
                    or not _integer(call["at"]) or call["at"] not in anchors or call["at"] in sites
                    or not isinstance(call["projectileTypes"], list) or len(call["projectileTypes"]) > 1
                    or any(type(item) is not int for item in call["projectileTypes"])
                    or not isinstance(call["requiredPredicates"], list)
                    or any(not isinstance(item, str) or not re.fullmatch(r"b\d+", item)
                           or int(item[1:]) not in anchors for item in call["requiredPredicates"])
                    or len(call["requiredPredicates"]) != len(set(call["requiredPredicates"]))
                    or call["unresolved"] != _LIFECYCLE_CALL_SCOPE + ("; spawn_type_requires_runtime_expression" if not call["projectileTypes"] else "")):
                return out
            sites.add(call["at"])
            calls.append({key: copy.deepcopy(child) for key, child in call.items() if key not in _CERT})
        projected.append({"id": f"l{len(projected)}", **{key: copy.deepcopy(record[key]) for key in (
            "method", "coverage", "code", "entryCondition", "identityWitnesses", "locations")}, "spawnSites": calls})
    out["lifecycle"] = {key: copy.deepcopy(value[key]) for key in ("version", "root", "relevanceIdentity", "scope", "unresolved")}
    out["lifecycle"].update(source="read_only_conditional_native_lifecycle_csharp", records=projected)
    return out


def _guards_match_identity(guards: list, identity: Any) -> bool:
    return (bool(guards) and _projectile_identity(identity)
            and all(guard["literal"] == identity[guard["field"].removeprefix("Terraria.")] for guard in guards))


def _model_records(reference: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    envelope = reference.get("nativeCSharpSource")
    if (not isinstance(envelope, dict) or set(envelope) != {"source", "version", "records", "unresolved", "scope"}
            or envelope["source"] != _MODEL_SOURCE or type(envelope["version"]) is not int or envelope["version"] != 1
            or envelope["scope"] != _MODEL_SCOPE or not isinstance(envelope["records"], list)
            or not isinstance(envelope["unresolved"], list)):
        return None
    if any(not isinstance(row, dict) or set(row) != {"method", "unresolved"}
           or not all(isinstance(value, str) for value in row.values()) for row in envelope["unresolved"]):
        return None
    result = {}
    for record in envelope["records"]:
        if (not isinstance(record, dict) or set(record) not in ({"id", "method", "code", "coverage", "entryGuards", "unresolved"}, {"id", "method", "code", "coverage", "entryGuards", "unresolved", "identitySpecialization"})
                or any(not isinstance(record[key], str) or not record[key] for key in ("id", "method", "code"))
                or record["id"] in result or not isinstance(record["coverage"], str)
                or record["coverage"] not in {"whole_method", "conditional_ast_regions", "identity_specialized_method"}
                or not isinstance(record["unresolved"], list) or any(not isinstance(value, str) for value in record["unresolved"])
                or not isinstance(record["entryGuards"], list)):
            return None
        if record["coverage"] == "identity_specialized_method":
            identity = record.get("identitySpecialization")
            if (not isinstance(identity, dict) or set(identity) != {"identityPredicates", "scope"}
                    or not _same_projectile_identity(identity["identityPredicates"], reference.get("identityPredicates"))
                    or identity["scope"] not in _IDENTITY_SCOPES):
                return None
        elif "identitySpecialization" in record:
            return None
        for guard in record["entryGuards"]:
            if (not isinstance(guard, dict) or set(guard) != {"field", "operator", "literal", "scope"}
                    or not isinstance(guard["field"], str) or guard["field"] not in {
                        "Terraria.Projectile.type", "Terraria.Projectile.aiStyle"}
                    or guard["operator"] != "==" or type(guard["literal"]) is not int
                    or guard["scope"] != "only_if_original_guard_is_reached; enclosing_dispatch_unknown"):
                return None
        if record["coverage"] == "conditional_ast_regions":
            if not _guards_match_identity(record["entryGuards"], reference.get("identityPredicates")):
                return None
        elif record["entryGuards"]:
            return None
        result[record["id"]] = record
    return result


def _model_source_record(record: dict[str, Any]) -> dict[str, Any]:
    """One declared gameplay projection of an already verified source record."""
    return {**{key: copy.deepcopy(record[key]) for key in (
        "method", "code", "coverage", "unresolved", "identitySpecialization") if key in record},
        "entryGuards": [{key: copy.deepcopy(value) for key, value in guard.items() if key != "ilOffset"}
                        for guard in record.get("entryGuards", [])]}


_IL_PROJECTION_BUDGET = re.compile(
    r"connected_source_(?:dependency_count|expression_work)_bound:[0-9]+>[0-9]+\Z")


def _resolved_il_budget(graph: Any, record: dict[str, Any]) -> str | None:
    """The one graph reader hit a bound; a complete independent read has the code."""
    if (not isinstance(graph, dict)
            or set(graph) - {"identitySelected"} != {*_CERT, "metadataToken", "coverage", "unresolved"}
            or graph.get("coverage") != "unknown"
            or _definition(graph) is None or _definition(graph) != _definition(record)
            or record.get("coverage") not in {"whole_method", "identity_specialized_method"}
            or record.get("coverage") == "identity_specialized_method" and "identitySelected" not in graph
            or record.get("entryGuards") != [] or record.get("unresolved") != []):
        return None
    reason = graph["unresolved"]
    return reason if isinstance(reason, str) and _IL_PROJECTION_BUDGET.fullmatch(reason) else None


def _compact_model_view(reference: dict[str, Any], records: dict[str, dict[str, Any]],
                        calls: list[dict[str, Any]] | None, bindings: dict[int, str], predicates: dict
                        ) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """Build the detached delivery once, skipping the graphs being replaced.

    Paths, never object identity, grant replacement. Two paths may even share the
    same Python object, and an unselected path must still retain its graph.
    """
    ids = {identity: f"s{index}" for index, identity in enumerate(records)}
    by_delivery_id = {ids[identity]: record for identity, record in records.items()}
    replacements: dict[Any, Any] = {}
    for identity, record in records.items():
        for path in record["graphPaths"]:
            branch = replacements
            for part in path[:-1]:
                branch = branch.setdefault(part, {})
            branch[path[-1]] = ids[identity]

    def visit(value: Any, branch: dict | str | None = None) -> Any:
        if isinstance(branch, str):
            diagnostic = _identity_failure_capture(value, selected_key="identitySelected")
            if _resolved_il_budget(value, by_delivery_id[branch]):
                diagnostic.pop("coverage", None)
                diagnostic.pop("unresolved", None)
            return {"nativeCSharpSourceRef": branch,
                    **({"graphCapture": diagnostic} if diagnostic else {})}
        if isinstance(value, dict):
            if branch:
                return {key: visit(child, branch.get(key)) for key, child in value.items()}
            return {key: visit(child) for key, child in value.items()}
        if isinstance(value, list):
            if branch:
                return [visit(child, branch.get(index)) for index, child in enumerate(value)]
            return [visit(child) for child in value]
        return value if type(value) in (str, int, float, bool, type(None)) else copy.deepcopy(value)

    out = {key: visit(child, replacements.get(key)) for key, child in reference.items() if key != "nativeCSharpSource"}
    if not records:
        return out, copy.deepcopy(calls)
    # The producer's top-level motion_source gaps echo individual failed
    # programs. Drop the exact echo only when every matching program has the
    # independently verified body; unrelated refusals remain visible.
    raw_motion = reference.get("motion")
    programs = raw_motion.get("programs") if isinstance(raw_motion, dict) else None
    coverage = out.get("coverage")
    if isinstance(programs, list) and isinstance(coverage, dict) and isinstance(coverage.get("unresolved"), list):
        resolved, remaining = set(), set()
        for index, graph in enumerate(programs):
            if not isinstance(graph, dict) or graph.get("coverage") != "unknown":
                continue
            method, reason = graph.get("method"), graph.get("unresolved")
            if not isinstance(method, str) or not isinstance(reason, str) or not _IL_PROJECTION_BUDGET.fullmatch(reason):
                continue
            gap = f"motion_source:{method}:{reason}"
            identifier = replacements.get("motion", {}).get("programs", {}).get(index)
            if isinstance(identifier, str) and _resolved_il_budget(graph, by_delivery_id[identifier]):
                resolved.add(gap)
            else:
                remaining.add(gap)
        resolved.difference_update(remaining)
        if resolved:
            coverage["unresolved"] = [gap for gap in coverage["unresolved"] if not isinstance(gap, str) or gap not in resolved]
    out["nativeCSharpSourceReading"] = SOURCE_READING
    out["nativeCSharpSource"] = {"source": _MODEL_SOURCE, "version": 1, "scope": _MODEL_SCOPE,
        "unresolved": copy.deepcopy(reference["nativeCSharpSource"]["unresolved"]),
        "records": [{"id": ids[identity], **_model_source_record(record)}
                    for identity, record in records.items()]}
    return out, _linked_calls(calls, records, ids, bindings, predicates)


def _integer(value: Any) -> bool:
    return type(value) is int and value >= 0


def _sha(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def _certificate(value: Any) -> tuple[str, str, str] | None:
    if not isinstance(value, dict) or any(not isinstance(value.get(key), str) or not value[key] for key in _CERT):
        return None
    return tuple(value[key] for key in _CERT)


def _definition(value: Any) -> tuple | None:
    """The producer's MethodDef key. The 24-bit row number cannot be zero."""
    cert = _certificate(value)
    if cert is None:
        return None
    token = value.get("metadataToken")
    if not _method_definition_token(token):
        return None
    return (*cert, token)


def _token_matches(graph: dict[str, Any], record: dict[str, Any]) -> bool:
    # Existing captures keep their old contract. A newly supplied definition
    # token must bind exactly; never infer a missing token from a source row.
    if "metadataToken" not in graph:
        return True
    definition = _definition(graph)
    return definition is not None and definition == _definition(record)


def _records(reference: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    envelope = reference.get("nativeCSharpSource")
    if (not isinstance(envelope, dict) or set(envelope) != {"source", "version", "records", "unresolved", "scope"}
            or envelope["source"] != "verified_decompiled_native_csharp" or type(envelope["version"]) is not int
            or envelope["version"] != 1 or not isinstance(envelope["records"], list)
            or not isinstance(envelope["unresolved"], list) or not isinstance(envelope["scope"], str)):
        return None
    if any(not isinstance(row, dict) or set(row) != {"method", "unresolved"}
           or not all(isinstance(value, str) for value in row.values()) for row in envelope["unresolved"]):
        return None
    result, certificates, overloaded = {}, {}, set()
    identity = reference.get("identityPredicates")
    for record in envelope["records"]:
        if (not isinstance(record, dict) or not _RECORD_FIELDS <= set(record) <= _RECORD_FIELDS | {"identitySpecialized"}
                or not isinstance(record.get("id"), str) or not record["id"] or record["id"] in result
                or _certificate(record) is None
                or not _sha(record["sourceMethodSha256"]) or not _sha(record["assemblySha256"]) or not _sha(record["codeSha256"])
                or not _integer(record["metadataToken"]) or not isinstance(record["code"], str)
                or not record["code"].strip() or not isinstance(record["coverage"], str)
                or record["coverage"] not in {"whole_method", "conditional_ast_regions"}
                or not isinstance(record["unresolved"], list) or any(not isinstance(value, str) for value in record["unresolved"])
                or not isinstance(record["graphPaths"], list)
                or not record["graphPaths"] or not isinstance(record["locations"], list)):
            return None
        if hashlib.sha256(record["code"].encode("utf-8")).hexdigest() != record["codeSha256"]:
            return None
        engine = record["decompiler"]
        if (not isinstance(engine, dict) or set(engine) != {"name", "version", "assemblySha256", "settings"}
                or engine["name"] != "ICSharpCode.Decompiler" or not isinstance(engine["version"], str)
                or engine["version"] != "8.2.0.7535" or not _sha(engine["assemblySha256"])
                or engine["settings"] != "csharp_default_no_indentation_v1"):
            return None
        if any(not isinstance(path, list) or not path or any(
                not (isinstance(part, str) and part or _integer(part)) for part in path) for path in record["graphPaths"]):
            return None
        lines = record["code"].count("\n") + 1
        offsets = set()
        for location in record["locations"]:
            if (not isinstance(location, dict) or not _integer(location.get("ilOffset"))
                    or location["ilOffset"] in offsets):
                return None
            offsets.add(location["ilOffset"])
            if set(location) == {"ilOffset", "unresolved"}:
                if location["unresolved"] != "decompiler_source_location_unavailable":
                    return None
            elif (set(location) != {"ilOffset", "startLine", "endLine"}
                    or not _integer(location["startLine"]) or not _integer(location["endLine"])
                    or not 1 <= location["startLine"] <= location["endLine"] <= lines):
                return None
        guards = record.get("entryGuards", [])
        if not isinstance(guards, list):
            return None
        for guard in guards:
            if (not isinstance(guard, dict) or set(guard) != {"field", "operator", "literal", "ilOffset", "scope"}
                    or not isinstance(guard["field"], str) or guard["field"] not in {"Terraria.Projectile.aiStyle", "Terraria.Projectile.type"}
                    or guard["operator"] != "==" or type(guard["literal"]) is not int or not _integer(guard["ilOffset"])
                    or guard["scope"] != "only_if_original_guard_is_reached; enclosing_dispatch_unknown"):
                return None
        if not isinstance(record["coveredWindows"], list) or any(not isinstance(window, dict)
                or set(window) != {"field", "literal", "guardOffset"} or not isinstance(window["field"], str)
                or window["field"] not in {"aiStyle", "type"}
                or type(window["literal"]) is not int or not _integer(window["guardOffset"])
                for window in record["coveredWindows"]):
            return None
        if record["coverage"] == "conditional_ast_regions":
            if (not _guards_match_identity(guards, identity) or not record["coveredWindows"]
                    or any(window["literal"] != identity["Projectile." + window["field"]] for window in record["coveredWindows"])):
                return None
        elif guards or record["coveredWindows"]:
            return None
        # Identical IL and method names need not mean identical definitions.
        # Old captures lacking graph tokens remain readable only if unique.
        cert = _certificate(record)
        tokens = certificates.setdefault(cert, set())
        if record["metadataToken"] in tokens:
            return None
        if tokens:
            overloaded.add(cert)
        tokens.add(record["metadataToken"])
        result[record["id"]] = record
    if overloaded:
        for record in result.values():
            if _certificate(record) in overloaded:
                definition = _definition(record)
                if definition is None or any((found := _at_path(reference, path)) is None
                        or _definition(found[2]) != definition for path in record["graphPaths"]):
                    return None
    return result


def _known_row(row: Any) -> bool:
    if not isinstance(row, dict) or not set(row) <= _ROW_FIELDS:
        return False
    if any(key in row and not isinstance(row[key], str)
           for key in ("kind", "expression", "call", "receiver", "scope", "id", "op")):
        return False
    if any(key in row and not _integer(row[key]) for key in ("at", "block")):
        return False
    if any(key in row and (not isinstance(row[key], list) or any(not isinstance(value, str) for value in row[key]))
           for key in ("requiredPredicates", "inputs")):
        return False
    if "successors" in row and (not isinstance(row["successors"], list) or any(not _integer(value) for value in row["successors"])):
        return False
    if "arguments" in row and (not isinstance(row["arguments"], dict)
            or any(not isinstance(key, str) or not isinstance(value, str) for key, value in row["arguments"].items())):
        return False
    return "orderedSourceUses" not in row or isinstance(row["orderedSourceUses"], list) and all(
        _known_row(use) for use in row["orderedSourceUses"])


def _known_graph(program: Any) -> bool:
    if not isinstance(program, dict) or not set(program) <= _CAPTURE_FIELDS or _certificate(program) is None:
        return False
    if "coverage" in program and not isinstance(program["coverage"], str):
        return False
    if "unresolved" in program:
        gaps = program["unresolved"]
        if not isinstance(gaps, str) and not (isinstance(gaps, list) and all(isinstance(gap, str) for gap in gaps)):
            return False
    if "identitySelectionUnavailable" in program and (
            not isinstance(program["identitySelectionUnavailable"], str) or not program["identitySelectionUnavailable"]):
        return False
    if "identityWindows" in program:
        windows = program["identityWindows"]
        if not isinstance(windows, list) or any(not isinstance(window, dict)
                or set(window) != {"field", "literal", "guardOffset"} or not isinstance(window["field"], str)
                or window["field"] not in {"aiStyle", "type"} or type(window["literal"]) is not int
                or not _integer(window["guardOffset"]) for window in windows):
            return False
    graph_keys = {"observations", "dependencies", "predicates", "symbols"}
    if graph_keys.intersection(program):
        if (not graph_keys <= set(program) or not isinstance(program["observations"], list)
                or not isinstance(program["dependencies"], dict) or not isinstance(program["predicates"], list)
                or not isinstance(program["symbols"], dict)
                or any(not isinstance(key, str) or not isinstance(value, str) for key, value in program["symbols"].items())):
            return False
        rows = [*program["observations"], *program["dependencies"].values(), *program["predicates"]]
        if any(not _known_row(row) for row in rows):
            return False
    elif "coverage" not in program:
        return False  # A certificate alone isn't a producer graph.
    if program.get("predicateSources"):
        return False  # A separate callee graph requires its own explicit replacement.
    selected = program.get("identitySelected")
    return "identitySelected" not in program or (
        _known_graph(selected) and _certificate(selected) == _certificate(program)
        and _same_graph_token(selected, program))


def _at_path(reference: dict[str, Any], path: list[str | int]) -> tuple[Any, str | int, Any] | None:
    owner: Any = reference
    for part in path[:-1]:
        if isinstance(owner, dict) and isinstance(part, str) and part in owner:
            owner = owner[part]
        elif isinstance(owner, list) and _integer(part) and part < len(owner):
            owner = owner[part]
        else:
            return None
    leaf = path[-1]
    if isinstance(owner, dict) and isinstance(leaf, str) and leaf in owner:
        return owner, leaf, owner[leaf]
    if isinstance(owner, list) and _integer(leaf) and leaf < len(owner):
        return owner, leaf, owner[leaf]
    return None


def _windows(program: dict[str, Any]) -> list[dict[str, Any]]:
    selected = program.get("identitySelected")
    return [*program.get("identityWindows", []), *(_windows(selected) if isinstance(selected, dict) else [])]


def _identity_failure_capture(capture: dict[str, Any], *, selected_key: str = "selectedCapture") -> dict[str, Any]:
    """Keep source-analysis failures at the graph that reported them.

    This is capture diagnostics, not an identity proof or a callee-effect fact.
    """
    result = {}
    if capture.get("coverage") == "unknown":
        result["coverage"] = "unknown"
        unresolved = capture.get("unresolved")
        if isinstance(unresolved, str) or isinstance(unresolved, list) and all(isinstance(value, str) for value in unresolved):
            result["unresolved"] = copy.deepcopy(unresolved)
    failure = capture.get("identitySelectionUnavailable")
    if isinstance(failure, str) and failure:
        result["identitySelectionUnavailable"] = failure
    if isinstance(capture.get(selected_key), dict):
        selected = _identity_failure_capture(capture[selected_key], selected_key=selected_key)
        if selected:
            result["selectedCapture"] = selected
    return result


def known_native_csharp_program(program: Any) -> bool:
    if not isinstance(program, dict) or not isinstance(program.get("nativeCSharpSourceRef"), str):
        return False
    return set(program) == {"nativeCSharpSourceRef"} or (
        set(program) == {"nativeCSharpSourceRef", "graphCapture"} and isinstance(program["graphCapture"], dict)
        and bool(program["graphCapture"]) and _identity_failure_capture(program["graphCapture"]) == program["graphCapture"]
    ) or (
        set(program) == {*_CERT, "nativeCSharpSourceRef", "graphCapture"} and _certificate(program) is not None
        and isinstance(program["graphCapture"], dict))


def known_native_csharp_context(reference: dict[str, Any]) -> bool:
    if "nativeCSharpSource" not in reference:
        return reference.get("nativeCSharpSourceReading") == SOURCE_READING and not has_native_csharp_reference(reference)
    if isinstance(reference.get("nativeCSharpSource"), dict) and reference["nativeCSharpSource"].get("source") == _MODEL_SOURCE:
        records = _model_records(reference)
        if records is None or reference.get("nativeCSharpSourceReading") != SOURCE_READING:
            return False
        used = set()

        def bound(value: Any) -> bool:
            if isinstance(value, dict):
                if "nativeCSharpSourceRef" in value:
                    identity = value["nativeCSharpSourceRef"]
                    if (not set(value) <= {"nativeCSharpSourceRef", "graphCapture"}
                            or not known_native_csharp_program(value) or identity not in records):
                        return False
                    used.add(identity)
                return all(bound(child) for key, child in value.items() if key != "nativeCSharpSource")
            return not isinstance(value, list) or all(bound(child) for child in value)

        return bound(reference) and used == set(records)
    records = _records(reference)
    if records is None:
        return False
    if not records:
        return "nativeCSharpSourceReading" not in reference
    if reference.get("nativeCSharpSourceReading") != SOURCE_READING:
        return False
    declared = set()
    for record in records.values():
        for path in record["graphPaths"]:
            target = _at_path(reference, path)
            if (target is None or not known_native_csharp_program(target[2])
                    or target[2]["nativeCSharpSourceRef"] != record["id"]
                    or _certificate(target[2]) != _certificate(record) or not _token_matches(target[2], record)):
                return False
            declared.add(tuple(path))

    def linked(value: Any, path: tuple[str | int, ...] = ()) -> bool:
        if isinstance(value, dict):
            if "nativeCSharpSourceRef" in value and path not in declared:
                return False
            return all(linked(child, (*path, key)) for key, child in value.items() if key != "nativeCSharpSource")
        return not isinstance(value, list) or all(linked(child, (*path, index)) for index, child in enumerate(value))

    return linked(reference)


def has_native_csharp_reference(value: Any) -> bool:
    if not isinstance(value, (dict, list)):
        return False
    pending = [value]
    seen: set[int] = set()
    while pending:
        node = pending.pop()
        identity = id(node)
        if identity in seen:
            continue
        seen.add(identity)
        if isinstance(node, dict):
            if "nativeCSharpSourceRef" in node and known_native_csharp_program(node):
                return True
            children = node.values()
        else:
            children = node
        pending.extend(child for child in children if isinstance(child, (dict, list)))
    return False


def prune_native_csharp_records(reference: dict[str, Any]) -> dict[str, Any]:
    """Remove source records made unused by an already-admitted stage omission."""
    out = copy.deepcopy(reference)
    model = _model_records(out)
    if model is not None and out.get("nativeCSharpSourceReading") == SOURCE_READING:
        used = set()

        def collect(value: Any) -> None:
            if isinstance(value, dict):
                if set(value) <= {"nativeCSharpSourceRef", "graphCapture"} and known_native_csharp_program(value):
                    used.add(value["nativeCSharpSourceRef"])
                for key, child in value.items():
                    if key != "nativeCSharpSource": collect(child)
            elif isinstance(value, list):
                for child in value: collect(child)

        collect(out)
        if not used <= set(model):
            return out
        out["nativeCSharpSource"]["records"] = [record for identity, record in model.items() if identity in used]
        if not used:
            out.pop("nativeCSharpSource")
            out.pop("nativeCSharpSourceReading")
        return out
    records = _records(out)
    if records is None or out.get("nativeCSharpSourceReading") != SOURCE_READING:
        return out
    retained = []
    for record in records.values():
        paths = []
        for path in record["graphPaths"]:
            found = _at_path(out, path)
            if found is None:
                continue
            if (not known_native_csharp_program(found[2]) or found[2]["nativeCSharpSourceRef"] != record["id"]
                    or _certificate(found[2]) != _certificate(record)):
                return copy.deepcopy(reference)
            paths.append(path)
        if paths:
            retained.append({**record, "graphPaths": paths})
    if retained:
        out["nativeCSharpSource"]["records"] = retained
    else:
        out.pop("nativeCSharpSource")
        out.pop("nativeCSharpSourceReading")
    return out


def _linked_calls(calls: list[dict[str, Any]] | None, records: dict[str, dict[str, Any]],
                  ids: dict[str, str], bindings: dict[int, str], predicates: dict) -> list[dict[str, Any]] | None:
    out = copy.deepcopy(calls)
    if not out:
        return out
    # Build once per selected definition, not per statement or predicate.
    lines = {identity: {row["ilOffset"]: row for row in records[identity]["locations"] if "startLine" in row}
             for identity in records.keys() & bindings.values()}
    for index, call in enumerate(out):
        call.pop("metadataToken", None)
        identity = bindings.get(index)
        if identity not in records:
            continue

        def location(offset: int) -> dict[str, Any]:
            row = lines[identity].get(offset)
            return {"mapping": "source_lines" if row else "unavailable", "ilOffset": offset,
                    **({"locations": [copy.deepcopy(row)]} if row else {})}

        call["sourceLocation"] = {"sourceRecord": ids[identity], "statement": location(call["at"]),
            "predicates": [{"id": guard, "sourceSites": [location(offset) for offset in
                dict.fromkeys(predicates.get((identity, guard), []))],
                "mapping": "raw_predicate_sites" if predicates.get((identity, guard)) else "unavailable"}
                for guard in call["requiredPredicates"]]}
    return out


_IDENTITY_SCOPE = "Source-only identity specialization; unknown runtime conditions retain all paths. Direct target identity writes/address escapes and uncertified target-passing calls before a read prevent selection. Native detours and hidden global effects remain outside capture coverage."
# The producer kept the v1 proof schema when clarifying this limitation. Both
# emitted wordings are recognized literally; unfamiliar scopes still refuse.
_IDENTITY_SCOPES = (_IDENTITY_SCOPE,
    "Source-only identity specialization; unknown runtime conditions retain all paths. Direct target identity writes/address escapes and uncertified target-passing calls before a read prevent selection. Native detours/global aliases remain outside capture coverage.")



def _same_source_locations(candidate: Any, verified: list) -> bool:
    # Source maps mirror validated flat location rows. Python equality alone
    # would also accept True or 1.0 for an integer line or IL offset.
    return (isinstance(candidate, list) and len(candidate) == len(verified)
            and all(isinstance(row, dict) and row.keys() == original.keys()
                    and all(type(row[key]) is type(value) and row[key] == value for key, value in original.items())
                    for row, original in zip(candidate, verified)))


def _specialized_record(reference: dict[str, Any], record: dict[str, Any]) -> dict[str, Any] | None:
    """Admit only the producer's versioned proof bound to the original capture."""
    view = record.get("identitySpecialized")
    if not isinstance(view, dict) or set(view) != {"id", "code", "codeSha256", "coverage", "locations", "proof", "sourceMap"}:
        return None
    proof = view["proof"]
    if (not isinstance(proof, dict) or set(proof) != {"version", "source", "originalCodeSha256", "identityPredicates", "scope", "selectedEdges", "removedGuards"}
            or type(proof["version"]) is not int or proof["version"] != 1 or proof["source"] != "certified_receiver_identity_ast"
            or proof["originalCodeSha256"] != record["codeSha256"]
            or not _same_projectile_identity(proof["identityPredicates"], reference.get("identityPredicates"))
            or proof["scope"] not in _IDENTITY_SCOPES
            or view["coverage"] != "identity_specialized_method" or record["coverage"] != "whole_method"
            or not isinstance(view["code"], str) or not view["code"].strip()
            or hashlib.sha256(view["code"].encode()).hexdigest() != view["codeSha256"]):
        return None
    identity = proof["identityPredicates"]
    if view["id"] != f'csharp-specialized:{record["id"]}:{view["codeSha256"]}:{identity["Projectile.type"]}:{identity["Projectile.aiStyle"]}':
        return None
    edges = _identity_edge_index(proof["selectedEdges"])
    removed = proof["removedGuards"]
    if (not edges or not isinstance(removed, list) or not removed
            or any(not _integer(at) or at not in edges for at in removed)):
        return None
    witnessed = set()
    for path in record["graphPaths"]:
        found = _at_path(reference, path)
        graph = found[2] if found else {}
        if _certificate(graph) != _certificate(record) or not _token_matches(graph, record):
            return None
        selected = graph.get("identitySelected", graph)
        if ("identitySelectionUnavailable" in graph or not isinstance(selected, dict)
                or "identitySelectionUnavailable" in selected
                or _certificate(selected) != _certificate(record)
                or not _same_graph_token(selected, graph)):
            return None
        if "identitySelection" not in selected:
            continue  # Companion effect slices may share the root's proof.
        receipt = selected["identitySelection"]
        if (not _known_identity_receipt_fields(receipt) or receipt["source"] != "certified_receiver_identity_cfg"
                or type(receipt["version"]) is not int or receipt["version"] != 1
                or not _same_projectile_identity(receipt["identityPredicates"], identity)
                or receipt["scope"] != proof["scope"]):
            return None
        selected_edges = _identity_edge_index(receipt["selectedEdges"])
        if selected_edges is None or any(edges.get(at) != edge for at, edge in selected_edges.items()):
            return None
        witnessed.update(selected_edges)
    # A graph can be a slice; the union must nevertheless witness every
    # removed guard. An empty or unrelated receipt cannot authorize pruning.
    if not witnessed.issuperset(removed):
        return None
    locations = view["locations"]
    if not isinstance(locations, list) or len(locations) != len(record["locations"]):
        return None
    lines = view["code"].count("\n") + 1
    removed_offsets = set(removed)
    for old, row in zip(record["locations"], locations):
        if not isinstance(row, dict) or not _integer(row.get("ilOffset")) or row["ilOffset"] != old["ilOffset"]:
            return None
        if row["ilOffset"] in removed_offsets and row.get("unresolved") != "excluded_by_identity_proof":
            return None
        if set(row) == {"ilOffset", "unresolved"}:
            if row["unresolved"] not in ("decompiler_source_location_unavailable", "excluded_by_identity_proof"):
                return None
        elif (set(row) != {"ilOffset", "startLine", "endLine"} or not _integer(row["startLine"])
              or not _integer(row["endLine"]) or not 1 <= row["startLine"] <= row["endLine"] <= lines):
            return None
    source_map = view["sourceMap"]
    if (not isinstance(source_map, dict) or set(source_map) != {"kind", "original", "specialized"}
            or source_map["kind"] != "il_source_locations_v1"
            or not _same_source_locations(source_map["original"], record["locations"])
            or not _same_source_locations(source_map["specialized"], locations)):
        return None
    return {**record, **{k: copy.deepcopy(view[k]) for k in ("code", "codeSha256", "coverage", "locations")},
            "identitySpecialization": {k: copy.deepcopy(proof[k]) for k in ("identityPredicates", "scope")}}
