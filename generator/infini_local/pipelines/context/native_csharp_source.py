"""Choose a verified, read-only native source representation for the Author."""
from __future__ import annotations

import copy
import json
from typing import Any

from infini_local.pipelines.context.attack_behavior import project_attack_behavior
from infini_local.pipelines.context.attack_tables import pack_attack_tables
from infini_local.pipelines.context.csharp_source_view import (
    _CERT, _REFERENCE_FIELDS, _at_path, _certificate, _compact_model_view, _definition, _integer,
    _known_graph, _records, _specialized_record, _token_matches, _windows, has_native_csharp_reference, project_lifecycle_source,
)
from infini_local.pipelines.context.native_interaction_source import project_interaction_source
from infini_local.pipelines.context.parent_stage import parent_context_for_stage


def _call_bindings(calls: list[dict[str, Any]] | None, records: dict[str, dict[str, Any]]) -> dict[int, str] | None:
    """Resolve calls against all definitions before any size-based omissions."""
    if calls is None:
        return {}
    if not isinstance(calls, list):
        return None
    by_certificate = {}
    for record in records.values():
        by_certificate.setdefault(_certificate(record), {})[record["metadataToken"]] = record["id"]
    fields = {*_CERT, "at", "requiredPredicates", "projectileTypes"}
    bindings = {}
    for index, call in enumerate(calls):
        cert = _certificate(call)
        if (cert is None or not fields <= set(call) <= fields | {"unresolved", "metadataToken"}
                or not _integer(call["at"]) or not isinstance(call["requiredPredicates"], list)
                or any(not isinstance(guard, str) for guard in call["requiredPredicates"])
                or not isinstance(call["projectileTypes"], list)
                or any(not _integer(value) for value in call["projectileTypes"])
                or "unresolved" in call and not isinstance(call["unresolved"], str)
                or "metadataToken" in call and _definition(call) is None):
            return None
        candidates = by_certificate.get(cert)
        if not candidates:
            continue
        if "metadataToken" in call:
            if call["metadataToken"] not in candidates:
                return None
            bindings[index] = candidates[call["metadataToken"]]
        elif len(candidates) == 1:
            bindings[index] = next(iter(candidates.values()))
        else:
            return None  # A legacy call cannot distinguish equal-IL overloads.
    return bindings


def native_csharp_source_for_llm(reference: dict[str, Any], source_calls: list[dict[str, Any]] | None = None, *,
                                preferred_source_records: list[str] | None = None,
                                prepared: list[dict[str, Any]] | None = None,
                                verified_records: dict[str, dict[str, Any]] | None = None
                                ) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """Prefer only explicit matching source records; all refusals preserve input facts.

    verified_records is an optional result of _records(reference) from this
    request. Path binding and selected-receiver proofs still run here.
    """
    # The independent source readers detach their own inputs. Give them only
    # their payload and envelope, not every unrelated graph twice. Keep unknown
    # envelope keys visible so a future version still fails closed.
    if "lifecycle" in reference or "interactionSources" in reference:
        metadata = {k: v for k, v in reference.items()
                    if k in {"source", "version", "identityPredicates"} or k not in _REFERENCE_FIELDS}
        for key, project in (("lifecycle", project_lifecycle_source), ("interactionSources", project_interaction_source)):
            if key in reference:
                section = project({**metadata, key: reference[key]})
                reference = {**reference, key: section[key]}

    def refused():
        return copy.deepcopy(reference), copy.deepcopy(source_calls)

    records = _records(reference) if verified_records is None else verified_records
    if (not records or not set(reference) <= _REFERENCE_FIELDS
            or reference.get("source") != "read_only_native_attack_source"
            or type(reference.get("version")) is not int or reference["version"] != 1
            or has_native_csharp_reference(reference)):
        return refused()
    bindings = _call_bindings(source_calls, records)
    if bindings is None:
        return refused()
    paths, ancestors, predicates = set(), set(), {}
    for record in records.values():
        windows = set()
        for path in record["graphPaths"]:
            key = tuple(path)
            prefixes = [key[:end] for end in range(1, len(key))]
            if (path[0] in {"draw", "lifecycle", "interactionSources"}
                    or {"sourceMethods", "nativeCSharpSource", "identitySelected"}.intersection(path)
                    or key in paths or key in ancestors or not paths.isdisjoint(prefixes)):
                return refused()
            found = _at_path(reference, path)
            if (found is None or not _known_graph(found[2]) or _certificate(found[2]) != _certificate(record)
                    or not _token_matches(found[2], record)):
                return refused()
            paths.add(key)
            ancestors.update(prefixes)
            if record["coverage"] == "conditional_ast_regions":
                windows.update((row["field"], row["literal"], row["guardOffset"]) for row in _windows(found[2]))
            for graph in (found[2], found[2].get("identitySelected", {})):
                for predicate in graph.get("predicates", []):
                    if isinstance(predicate.get("id"), str) and _integer(predicate.get("at")):
                        predicates.setdefault((record["id"], predicate["id"]), []).append(predicate["at"])
        if record["coverage"] == "conditional_ast_regions" and windows != {
                (window["field"], window["literal"], window["guardOffset"]) for window in record["coveredWindows"]}:
            return refused()

    def measured_view(selection: dict[str, dict[str, Any]]):
        # Use the real stage/exact-sharing owner, rather than summing duplicate
        # graph costs. This already-captured packet cannot re-enter compaction.
        compact, linked = _compact_model_view(reference, selection, source_calls, bindings, predicates)
        packed = pack_attack_tables(project_attack_behavior(compact), owned=True)
        profile = {"attackReference": packed}
        if source_calls is not None:
            profile["referencedProjectiles"] = {"source": "native_single_hop_projectile_references", "version": 1,
                "sourceCalls": linked, "references": []}
        context = parent_context_for_stage({"A": {"packet": {"raw": {"directProjectile": profile}}}}, stage="author")
        return len(json.dumps(context, ensure_ascii=False, separators=(",", ":"))), (compact, linked, packed)

    # Full methods outrank partial graphs. Collect these choices by ID without
    # copying every graph for every record; measure only genuine alternatives.
    preferred = set(preferred_source_records or ())
    chosen = {key: record for key, record in records.items()
              if record["coverage"] == "whole_method" or key in preferred}
    best_size, best_view = None, None
    for identity, record in records.items():
        if identity in chosen:
            alternative = _specialized_record(reference, record)
            if alternative is None:
                continue
        else:
            alternative = record
        selection = {key: (alternative if key == identity else chosen[key]) for key in records
                     if key == identity or key in chosen}
        size, view = measured_view(selection)
        if best_size is None:
            # The measurement stage only shares complete strings, and the
            # verifier above excludes draw/lifecycle paths from these records.
            # A whole candidate must carry the original code literal at least
            # once. If the entire specialized packet is smaller than just
            # that literal, preparing the losing full packet proves nothing.
            if (identity in chosen and alternative["coverage"] == "identity_specialized_method"
                    and size < len(json.dumps(record["code"], ensure_ascii=False))):
                chosen, best_size, best_view = selection, size, view
                continue
            best_size, best_view = measured_view(chosen)
        if size < best_size:
            chosen, best_size, best_view = selection, size, view
    if best_view is None:
        return _compact_model_view(reference, chosen, source_calls, bindings, predicates)
    compact, linked, packed = best_view
    if prepared is not None:
        # The size comparison already built the exact attack deliverable.
        # Its scratch Author context is detached from this value.
        prepared.append(packed)
    return compact, linked
