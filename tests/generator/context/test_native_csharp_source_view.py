"""Source-defined handoff fixtures; native PE/decompiler proof has its own CPU checks."""
from __future__ import annotations

import copy
import hashlib
import json

import pytest

from infini_local.pipelines.author.request import build_initial_author_request
from infini_local.pipelines.context.attack_tables import unpack_attack_tables
from infini_local.pipelines.context.cards import raw_parent_card_for_llm
from infini_local.pipelines.context.csharp_source_view import SOURCE_READING, known_native_csharp_context, prune_native_csharp_records
from infini_local.pipelines.context.native_csharp_source import native_csharp_source_for_llm
from infini_local.pipelines.context.presentation import presentation_parent_card_for_llm
from prompt_packet_helpers import expand_native_source_references, request_dossier


def _parent():
    cert = {"method": "Fixture.NativeAI", "sourceModuleVersionId": "fixture-module", "sourceMethodSha256": "a" * 64}
    graph = {**cert, "observations": [{"kind": "call", "call": "Fixture.Emit", "expression": f"Fixture.Emit[{index}]",
        "at": 10 + index, "block": 4, "requiredPredicates": ["b3"]} for index in range(160)],
        "dependencies": {}, "predicates": [{"id": "b3", "at": 3, "block": 0, "op": "brfalse",
            "inputs": ["@Fixture.active"], "successors": [200, 4]}], "symbols": {"Fixture.Emit": "Fixture.Emit(int)"},
        "coverage": "source_only", "unresolved": ["runtime hooks and execution not evaluated"]}
    code = "void NativeAI() {\nif (active) {\n" + "\n".join(f"Emit({index});" for index in range(160)) + "\n}\n}\n"
    record = {**cert, "id": "fixture-source", "metadataToken": 100, "assemblySha256": "b" * 64,
        "decompiler": {"name": "ICSharpCode.Decompiler", "version": "8.2.0.7535", "assemblySha256": "c" * 64,
            "settings": "csharp_default_no_indentation_v1"}, "coverage": "whole_method", "graphPaths": [["motion", "programs", 0]],
        "code": code, "codeSha256": hashlib.sha256(code.encode()).hexdigest(), "entryGuards": [], "coveredWindows": [],
        "locations": [{"ilOffset": 10, "startLine": 3, "endLine": 3}, {"ilOffset": 3, "startLine": 2, "endLine": 2}],
        "unresolved": []}
    reference = {"source": "read_only_native_attack_source", "version": 1, "identityPredicates": {
        "Projectile.type": 1, "Projectile.aiStyle": 1}, "motion": {"programs": [graph]},
        "coverage": {"proved": [], "unresolved": ["runtime execution unknown"], "boundaries": []},
        "nativeCSharpSource": {"source": "verified_decompiled_native_csharp", "version": 1, "records": [record],
            "unresolved": [], "scope": "source-defined fixture, not native PE verification evidence"}}
    call = {**cert, "at": 10, "requiredPredicates": ["b3"], "projectileTypes": [2],
            "unresolved": "spawn_type_requires_runtime_expression_or_unresolved_definition"}
    return {"name": "Source-defined parent", "directProjectileRaw": {"type": 1, "attackReference": reference,
        "referencedProjectiles": {"source": "native_single_hop_projectile_references", "version": 1, "sourceCalls": [call],
            "references": [{"type": 2, "sourceCallIndices": [0], "profile": {"type": 2, "friendly": True}}]}}}


def _parts(parent):
    profile = parent["directProjectileRaw"]
    return profile["attackReference"], profile["referencedProjectiles"]["sourceCalls"]


def test_actual_author_prefers_certified_source_and_keeps_child_predicate_links_bound():
    parent = _parent()
    before = copy.deepcopy(parent)
    reference, calls = _parts(parent)
    request, _, _ = build_initial_author_request(parent, {}, "readable-source", model_name="offline")
    dossier = expand_native_source_references(request_dossier(json.loads(json.dumps(request))))
    profile = dossier["parents"]["A"]["packet"]["raw"]["directProjectile"]
    source = unpack_attack_tables(profile["attackReference"])
    program = source["motion"]["programs"][0]
    assert program == {"nativeCSharpSourceRef": "s0"}
    assert not {"observations", "dependencies", "predicates", "symbols"}.intersection(program)
    assert source["coverage"] == reference["coverage"]
    assert set(source["nativeCSharpSource"]["records"][0]) == {"id", "method", "code", "coverage", "entryGuards", "unresolved"}
    assert "raw diagnostic capture" in source["nativeCSharpSource"]["scope"]
    assert source["nativeCSharpSource"]["records"][0]["code"] == reference["nativeCSharpSource"]["records"][0]["code"]
    assert known_native_csharp_context(source)
    linked = profile["referencedProjectiles"]
    assert linked["references"] == parent["directProjectileRaw"]["referencedProjectiles"]["references"]
    call = linked["sourceCalls"][0]
    assert {key: value for key, value in call.items() if key != "sourceLocation"} == calls[0]
    assert call["sourceLocation"]["sourceRecord"] == program["nativeCSharpSourceRef"]
    assert call["sourceLocation"]["statement"]["locations"] == [{"ilOffset": 10, "startLine": 3, "endLine": 3}]
    predicate = call["sourceLocation"]["predicates"][0]
    assert predicate["id"] == call["requiredPredicates"][0]
    assert predicate["sourceSites"][0]["locations"] == [{"ilOffset": 3, "startLine": 2, "endLine": 2}]
    assert parent == before


@pytest.mark.parametrize("failure", ["exception_regions", ["exception_regions", "handler_stack_unresolved"]])
def test_actual_author_keeps_failed_graph_diagnostics_beside_whole_exception_source(failure):
    parent = _parent()
    reference, _ = _parts(parent)
    graph = reference["motion"]["programs"][0]
    certificate = {key: graph[key] for key in ("method", "sourceModuleVersionId", "sourceMethodSha256")}
    graph.clear()
    graph.update(certificate, coverage="unknown", unresolved=copy.deepcopy(failure))
    record = reference["nativeCSharpSource"]["records"][0]
    code = "void NativeAI() { try { Emit(1); } catch (Exception) when (active) { Emit(2); } finally { Emit(3); } }\n"
    record.update(code=code, codeSha256=hashlib.sha256(code.encode()).hexdigest(), locations=[],
                  unresolved=["exception_regions_preserved_in_source; control_flow_and_exceptional_execution_not_evaluated"])
    parent["directProjectileRaw"].pop("referencedProjectiles")
    before = copy.deepcopy(parent)
    request, _, _ = build_initial_author_request(parent, {}, "exception-source", model_name="offline")
    dossier = expand_native_source_references(request_dossier(json.loads(json.dumps(request))))
    source = unpack_attack_tables(dossier["parents"]["A"]["packet"]["raw"]["directProjectile"]["attackReference"])
    assert source["motion"]["programs"] == [{"nativeCSharpSourceRef": "s0",
        "graphCapture": {"coverage": "unknown", "unresolved": failure}}]
    delivered = source["nativeCSharpSource"]["records"][0]
    assert delivered["coverage"] == "whole_method" and delivered["code"] == code
    assert delivered["unresolved"] == record["unresolved"]
    assert "identitySpecialization" not in delivered
    assert known_native_csharp_context(source)
    assert parent == before


def test_presentation_uses_original_graph_projection_without_author_source_or_location_bloat():
    parent = _parent()
    for stage in ("visual", "vfx"):
        card = presentation_parent_card_for_llm(parent, stage=stage)
        profile = card["raw"]["directProjectile"]
        source = unpack_attack_tables(profile["attackReference"])
        assert "nativeCSharpSource" not in source and "nativeCSharpSourceReading" not in source
        assert not {"motion", "motionDispatch", "collision", "positionIntegration"}.intersection(source)
        assert profile["referencedProjectiles"]["sourceCalls"] == _parts(parent)[1]


def test_source_record_does_not_replace_another_graph_path_with_the_same_method_certificate():
    parent = _parent()
    reference, calls = _parts(parent)
    uncovered = copy.deepcopy(reference["motion"]["programs"][0])
    uncovered["unresolved"].append("separate uncovered graph path")
    for index, row in enumerate(uncovered["observations"]):
        row.update(expression=f"Fixture.Other[{index}]", call="Fixture.Other", at=1000 + index)
    uncovered["symbols"] = {"Fixture.Other": "Fixture.Other(int)"}
    reference["motion"]["programs"].append(uncovered)
    projected, _ = native_csharp_source_for_llm(reference, calls)
    assert projected["motion"]["programs"][0]["nativeCSharpSourceRef"] == "s0"
    assert projected["motion"]["programs"][1] == uncovered


def test_large_whole_method_source_takes_priority_over_a_small_bounded_graph():
    reference, calls = _parts(_parent())
    reference["motion"]["programs"][0]["observations"] = reference["motion"]["programs"][0]["observations"][:1]
    before = copy.deepcopy((reference, calls))
    projected, linked = native_csharp_source_for_llm(reference, calls)
    assert projected["motion"]["programs"] == [{"nativeCSharpSourceRef": "s0"}]
    assert projected["nativeCSharpSource"]["records"][0]["code"] == reference["nativeCSharpSource"]["records"][0]["code"]
    assert linked[0]["sourceLocation"]["sourceRecord"] == "s0"
    assert known_native_csharp_context(projected)
    assert (reference, calls) == before


@pytest.mark.parametrize("mutation", ["module", "method", "method_hash", "code_hash", "record_future", "envelope_future",
    "bool_version", "engine_version", "coverage_shape", "location_range",
    "symbol_shape", "argument_shape", "row_future", "windows_shape", "call_future", "bool_path"])
def test_unmatched_or_unfamiliar_source_preserves_the_complete_original_namespace(mutation):
    reference, calls = _parts(_parent())
    envelope = reference["nativeCSharpSource"]
    record, graph = envelope["records"][0], reference["motion"]["programs"][0]
    if mutation == "module": record["sourceModuleVersionId"] = "another-module"
    elif mutation == "method": record["method"] = "Fixture.AnotherMethod"
    elif mutation == "method_hash": record["sourceMethodSha256"] = "d" * 64
    elif mutation == "code_hash": record["codeSha256"] = "d" * 64
    elif mutation == "record_future": record["futureBinding"] = {"graphNode": "b3"}
    elif mutation == "envelope_future": envelope["futureBinding"] = {"graphNode": "b3"}
    elif mutation == "bool_version": envelope["version"] = True
    elif mutation == "engine_version": record["decompiler"]["version"] = "8.3.0"
    elif mutation == "coverage_shape": record["coverage"] = {"future": True}
    elif mutation == "location_range": record["locations"][0]["endLine"] = 1_000_000
    elif mutation == "symbol_shape": graph["symbols"]["Fixture.Emit"] = {"signature": "Fixture.Emit(int)", "future": True}
    elif mutation == "argument_shape": graph["observations"][0]["arguments"] = {"value": {"futureReference": "b3"}}
    elif mutation == "row_future": graph["observations"][0]["futureReference"] = "b3"
    elif mutation == "windows_shape": graph["identityWindows"] = None
    elif mutation == "call_future": calls[0]["futureReference"] = "b3"
    else: record["graphPaths"] = [["motion", "programs", False]]
    before = copy.deepcopy((reference, calls))
    actual, linked = native_csharp_source_for_llm(reference, calls)
    assert json.dumps((actual, linked)) == json.dumps(before)
    assert (reference, calls) == before


def test_every_repeated_identity_window_must_be_covered_before_replacing_an_inline_graph():
    reference, calls = _parts(_parent())
    record = reference["nativeCSharpSource"]["records"][0]
    windows = [{"field": "type", "literal": 1, "guardOffset": 3}, {"field": "type", "literal": 1, "guardOffset": 9}]
    reference["motion"]["programs"][0]["identityWindows"] = windows
    record["coverage"] = "conditional_ast_regions"
    record["entryGuards"] = [{"field": "Terraria.Projectile.type", "operator": "==", "literal": 1, "ilOffset": 3,
                             "scope": "only_if_original_guard_is_reached; enclosing_dispatch_unknown"}]
    record["coveredWindows"] = windows[:1]
    unchanged, linked = native_csharp_source_for_llm(reference, calls)
    assert unchanged == reference and linked == calls
    record["coveredWindows"] = copy.deepcopy(windows)
    projected, _ = native_csharp_source_for_llm(reference, calls)
    assert projected["motion"]["programs"][0]["nativeCSharpSourceRef"] == "s0"
    assert projected["nativeCSharpSource"]["records"][0]["entryGuards"] == [
        {key: value for key, value in guard.items() if key != "ilOffset"} for guard in record["entryGuards"]]
    assert known_native_csharp_context(projected)
    for wrong_type in (2, True):
        stale = copy.deepcopy(projected)
        stale["identityPredicates"]["Projectile.type"] = wrong_type
        assert not known_native_csharp_context(stale)
    projected["nativeCSharpSource"]["records"][0]["entryGuards"].clear()
    assert not known_native_csharp_context(projected)


def test_unavailable_source_mappings_bind_each_predicate_id_to_an_explicit_unknown():
    reference, calls = _parts(_parent())
    calls[0]["requiredPredicates"] = ["b3", "b404", "b3"]
    record = reference["nativeCSharpSource"]["records"][0]
    record["locations"] = [{"ilOffset": offset, "unresolved": "decompiler_source_location_unavailable"}
                           for offset in (3, 10, 404)]
    projected, linked = native_csharp_source_for_llm(reference, calls)
    assert linked[0]["sourceLocation"]["statement"]["mapping"] == "unavailable"
    predicates = linked[0]["sourceLocation"]["predicates"]
    assert [row["id"] for row in predicates] == ["b3", "b404", "b3"]
    assert predicates[0]["sourceSites"] == [{"mapping": "unavailable", "ilOffset": 3}]
    assert predicates[1] == {"id": "b404", "sourceSites": [], "mapping": "unavailable"}
    assert "locations" not in projected["nativeCSharpSource"]["records"][0]


def test_unused_source_records_are_pruned_after_an_explicit_stage_omission():
    parent = _parent()
    reference, _ = _parts(parent)
    draw = copy.deepcopy(reference["motion"]["programs"][0])
    draw["method"], draw["sourceMethodSha256"] = "Fixture.NativeDraw", "d" * 64
    reference["draw"] = {"dispatch": copy.deepcopy(reference["motion"]["programs"][0]), "programs": [draw]}
    record = copy.deepcopy(reference["nativeCSharpSource"]["records"][0])
    record.update(id="fixture-draw", method=draw["method"], sourceMethodSha256=draw["sourceMethodSha256"],
                  graphPaths=[["draw", "programs", 0]])
    record["code"] = record["code"].replace("NativeAI", "NativeDraw")
    record["codeSha256"] = hashlib.sha256(record["code"].encode()).hexdigest()
    reference["nativeCSharpSource"]["records"].append(record)
    # Prune only after a separately admitted omission. A method named NativeDraw
    # is not proof that its complete C# body has only presentation effects.
    source = copy.deepcopy(reference)
    for row in source["nativeCSharpSource"]["records"]:
        path = row["graphPaths"][0]
        target = source[path[0]][path[1]][path[2]]
        source[path[0]][path[1]][path[2]] = {**{key: target[key] for key in (
            "method", "sourceModuleVersionId", "sourceMethodSha256")}, "nativeCSharpSourceRef": row["id"], "graphCapture": {}}
    source["nativeCSharpSourceReading"] = SOURCE_READING
    source.pop("draw")
    before = copy.deepcopy(source)
    pruned = prune_native_csharp_records(source)
    assert [record["id"] for record in pruned["nativeCSharpSource"]["records"]] == ["fixture-source"]
    assert known_native_csharp_context(pruned)
    assert source == before


def test_conditional_source_choice_accounts_for_exact_sharing_of_duplicate_graphs():
    reference, calls = _parts(_parent())
    window = {"field": "type", "literal": 1, "guardOffset": 3}
    reference["motion"]["programs"][0]["identityWindows"] = [window]
    reference["motion"]["programs"].append(copy.deepcopy(reference["motion"]["programs"][0]))
    record = reference["nativeCSharpSource"]["records"][0]
    record.update(coverage="conditional_ast_regions", coveredWindows=[window], entryGuards=[{
        "field": "Terraria.Projectile.type", "operator": "==", "literal": 1, "ilOffset": 3,
        "scope": "only_if_original_guard_is_reached; enclosing_dispatch_unknown"}])
    record["graphPaths"].append(["motion", "programs", 1])
    record["code"] += "/*" + "read-only padding " * 1000 + "*/"
    record["codeSha256"] = hashlib.sha256(record["code"].encode()).hexdigest()
    projected, linked = native_csharp_source_for_llm(reference, calls)
    assert projected["motion"] == reference["motion"]
    assert "nativeCSharpSource" not in projected
    assert linked == calls


def test_matching_pe_refusal_preserves_the_graph_and_its_explicit_source_refusal():
    parent = _parent()
    reference, _ = _parts(parent)
    reference["nativeCSharpSource"]["records"] = []
    refusal = {"method": "Fixture.NativeAI", "unresolved": "csharp_matching_pe_bytes_unavailable"}
    reference["nativeCSharpSource"]["unresolved"] = [refusal]
    before = copy.deepcopy(parent)
    request, _, _ = build_initial_author_request(parent, {}, "source-pe-refusal", model_name="offline")
    dossier = expand_native_source_references(request_dossier(request))
    source = unpack_attack_tables(dossier["parents"]["A"]["packet"]["raw"]["directProjectile"]["attackReference"])
    assert source["nativeCSharpSource"]["unresolved"] == [refusal]
    assert len(source["motion"]["programs"][0]["operations"]) == 161
    assert "nativeCSharpSourceRef" not in source["motion"]["programs"][0]
    assert parent == before


def _specialized_fixture():
    reference, calls = _parts(_parent())
    record = reference["nativeCSharpSource"]["records"][0]
    from infini_local.pipelines.context.csharp_source_view import _IDENTITY_SCOPE
    edges = [{"at": 3, "block": 0, "op": "brfalse", "successor": 4}]
    receipt = {"version": 1, "source": "certified_receiver_identity_cfg", "identityPredicates": reference["identityPredicates"],
               "scope": _IDENTITY_SCOPE, "selectedEdges": edges}
    graph = reference["motion"]["programs"][0]
    graph["identitySelected"] = {**copy.deepcopy(graph), "identitySelection": receipt}
    code = "void NativeAI() { Emit(0); }"
    digest = hashlib.sha256(code.encode()).hexdigest()
    locations = [{"ilOffset": 10, "startLine": 1, "endLine": 1}, {"ilOffset": 3, "unresolved": "excluded_by_identity_proof"}]
    record["identitySpecialized"] = {"id": f'csharp-specialized:{record["id"]}:{digest}:1:1', "code": code,
        "codeSha256": digest, "coverage": "identity_specialized_method", "locations": locations,
        "proof": {**receipt, "version": 1, "source": "certified_receiver_identity_ast", "originalCodeSha256": record["codeSha256"], "removedGuards": [3]},
        "sourceMap": {"kind": "il_source_locations_v1", "original": copy.deepcopy(record["locations"]), "specialized": copy.deepcopy(locations)}}
    return reference, calls, record


def test_identity_refusal_diagnostics_do_not_change_certified_csharp_selection():
    from tests.generator.context.test_native_attack_behavior_view import identity_refusal_diagnostics
    reference, calls, record = _specialized_fixture()
    expected = native_csharp_source_for_llm(reference, calls)
    receipt = reference["motion"]["programs"][0]["identitySelected"]["identitySelection"]
    receipt.update(identity_refusal_diagnostics())
    before = copy.deepcopy(reference)
    projected, linked = native_csharp_source_for_llm(reference, calls)
    assert (projected, linked) == expected
    assert known_native_csharp_context(projected)
    assert projected["nativeCSharpSource"]["records"][0]["code"] == record["identitySpecialized"]["code"]
    assert reference == before


def test_specialized_source_remaps_locations_and_preserves_identity():
    reference, calls, record = _specialized_fixture()
    before = copy.deepcopy(reference)
    projected, linked = native_csharp_source_for_llm(reference, calls)
    selected = projected["nativeCSharpSource"]["records"][0]
    assert selected["code"] == record["identitySpecialized"]["code"]
    assert selected["identitySpecialization"]["identityPredicates"] == reference["identityPredicates"]
    assert linked[0]["sourceLocation"]["statement"]["locations"][0]["startLine"] == 1
    assert linked[0]["sourceLocation"]["predicates"][0]["sourceSites"][0]["mapping"] == "unavailable"
    assert known_native_csharp_context(projected)
    assert reference == before


@pytest.mark.parametrize("mutation", ["hash", "identity", "original", "future", "map", "method",
    "reference_bool", "receipt_float", "edge_bool", "offset_float", "map_bool", "unresolved_list", "future_receipt"])
def test_invalid_specialization_preserves_full_source(mutation):
    reference, calls, record = _specialized_fixture()
    view = record["identitySpecialized"]
    receipt = reference["motion"]["programs"][0]["identitySelected"]["identitySelection"]
    if mutation == "reference_bool": reference["identityPredicates"] = {**reference["identityPredicates"], "Projectile.type": True}
    if mutation == "receipt_float": receipt["identityPredicates"] = {**receipt["identityPredicates"], "Projectile.aiStyle": 1.0}
    if mutation == "edge_bool": receipt["selectedEdges"] = [{**receipt["selectedEdges"][0], "block": False}]
    if mutation == "future_receipt": receipt["futureSelectionRule"] = 1
    if mutation == "offset_float":
        view["locations"][0]["ilOffset"] = float(view["locations"][0]["ilOffset"])
        view["sourceMap"]["specialized"] = copy.deepcopy(view["locations"])
    if mutation == "map_bool": view["sourceMap"]["specialized"][0]["startLine"] = True
    if mutation == "unresolved_list": view["locations"][1]["unresolved"] = []
    if mutation == "hash": view["codeSha256"] = "f" * 64
    if mutation == "identity": view["proof"]["identityPredicates"] = {"Projectile.type": 2, "Projectile.aiStyle": 1}
    if mutation == "original": view["proof"]["originalCodeSha256"] = "f" * 64
    if mutation == "future": view["proof"]["version"] = 2
    if mutation == "map": view["locations"][0]["startLine"] = 999
    if mutation == "method": reference["motion"]["programs"][0]["method"] = "Other.Method"
    projected, linked = native_csharp_source_for_llm(reference, calls)
    if mutation == "method":
        assert projected == reference and linked == calls
    else:
        assert projected["nativeCSharpSource"]["records"][0]["code"] == record["code"]


def test_compact_specialization_is_bound_to_parent_identity():
    reference, calls, _ = _specialized_fixture()
    projected, _ = native_csharp_source_for_llm(reference, calls)
    projected["identityPredicates"] = {**reference["identityPredicates"], "Projectile.aiStyle": 2}
    assert not known_native_csharp_context(projected)


@pytest.mark.parametrize("variant", ["valid", "conflict", "absent", "certificate"])
def test_specialization_multiple_same_method_graph_paths(variant):
    from infini_local.pipelines.context.csharp_source_view import _specialized_record
    reference, calls, record = _specialized_fixture()
    graphs = reference["motion"]["programs"]
    for index in range(1, 25):
        graph = copy.deepcopy(graphs[0])
        graph.pop("identitySelected")
        graphs.append(graph)
        record["graphPaths"].append(["motion", "programs", index])
    if variant == "conflict":
        graphs[-1]["identitySelection"] = copy.deepcopy(graphs[0]["identitySelected"]["identitySelection"])
        graphs[-1]["identitySelection"]["identityPredicates"] = {"Projectile.type": 99, "Projectile.aiStyle": 1}
    if variant == "absent": graphs[0].pop("identitySelected")
    if variant == "certificate": graphs[-1]["method"] = "Other.Method"
    candidate = _specialized_record(reference, record)
    assert (candidate is not None) == (variant == "valid")
    projected, _ = native_csharp_source_for_llm(reference, calls)
    if variant == "valid":
        assert projected["nativeCSharpSource"]["records"][0]["coverage"] == "identity_specialized_method"
    elif variant == "certificate":
        assert projected == reference
    else:
        assert projected["nativeCSharpSource"]["records"][0]["code"] == record["code"]


@pytest.mark.parametrize("section", ["playerInventoryProjectileRaw", "fallbackProjectileRaw"])
@pytest.mark.parametrize("envelope", ["root", "fingerprint"])
def test_main_ammo_observations_keep_readable_source_and_profile_links(section, envelope):
    source_parent = _parent()
    profile = source_parent["directProjectileRaw"]
    reference = copy.deepcopy(profile["attackReference"])
    ammo = {"mode": "weapon_uses_ammo", "ammoId": 1,
            "playerInventoryObservation": {"available": True, "observedSlots": [0]},
            section: [profile]}
    parent = {"name": "Main ammo source", "ammoRaw": ammo}
    if envelope == "fingerprint":
        parent = {"name": "Main ammo source", "fingerprint": parent}
    before = copy.deepcopy(parent)
    request, _, _ = build_initial_author_request(parent, {}, "main-ammo-source", model_name="offline")
    dossier = expand_native_source_references(request_dossier(json.loads(json.dumps(request))))
    result = dossier["parents"]["A"]["packet"]["raw"]["ammo"]
    assert result["playerInventoryObservation"] == ammo["playerInventoryObservation"]
    assert len(result[section]) == 1
    delivered = result[section][0]
    attack = unpack_attack_tables(delivered["attackReference"])
    assert attack["coverage"] == reference["coverage"]
    assert attack["nativeCSharpSource"]["records"][0]["code"] == reference["nativeCSharpSource"]["records"][0]["code"]
    assert delivered["referencedProjectiles"]["references"] == profile["referencedProjectiles"]["references"]
    assert "ammo." + section + "[0]" in dossier["parentBriefs"]["A"]["behavior"]
    assert parent == before


@pytest.mark.parametrize('mode,route', [
    ("json_object", "direct"),
    ("json_object", "child"),
    ("json_object", "ammo"),
    ("json_schema", "child"),
])
def test_actual_author_keeps_fuller_source_before_size_with_opaque_runtime_unknowns(monkeypatch, mode, route):
    from infini_local.core import llm_config
    monkeypatch.setattr(llm_config, "LLM_RESPONSE_FORMAT_MODE", mode)
    parent = _parent()
    reference, _ = _parts(parent)
    record = reference["nativeCSharpSource"]["records"][0]
    graph = reference["motion"]["programs"][0]
    for key in ("observations", "dependencies", "predicates", "symbols"):
        graph.pop(key)
    graph.update(coverage="unknown", unresolved="connected_source_dependency_count_bound:197>192")
    # The larger method is more complete source, not proof of opaque callees.
    record["code"] += "\nvoid StillOpaque() { External.UncapturedHelper(); }\n"
    record["codeSha256"] = hashlib.sha256(record["code"].encode()).hexdigest()
    record["unresolved"] = ["External.UncapturedHelper body unavailable"]
    reference["coverage"]["unresolved"].append("external helper effects unknown")
    profile = parent["directProjectileRaw"]
    if route == "child":
        parent = _parent()
        # A captured child profile is single-hop, not another reference tree.
        parent["directProjectileRaw"]["referencedProjectiles"]["references"][0]["profile"] = {
            "type": 2, "attackReference": reference}
    elif route == "ammo":
        parent = {"name": "Ammo source", "ammoRaw": {"mode": "weapon_uses_ammo", "ammoId": 981,
            "playerInventoryObservation": {"available": True, "observedSlots": [3]},
            "nativeReplacementProjectileRaw": [profile]}}
    before = copy.deepcopy(parent)
    request, _, _ = build_initial_author_request(parent, {}, "coverage-first", model_name="offline-test-model")
    assert request["response_format"]["type"] == mode
    dossier = expand_native_source_references(request_dossier(json.loads(json.dumps(request))))
    raw = dossier["parents"]["A"]["packet"]["raw"]
    delivered = (raw["ammo"]["nativeReplacementProjectileRaw"][0] if route == "ammo"
        else raw["directProjectile"]["referencedProjectiles"]["references"][0]["profile"] if route == "child"
        else raw["directProjectile"])
    source = unpack_attack_tables(delivered["attackReference"])
    selected = source["nativeCSharpSource"]["records"][0]
    assert (selected["coverage"], selected["code"], selected["unresolved"]) == ("whole_method", record["code"], record["unresolved"])
    assert source["coverage"] == reference["coverage"]
    assert source["motion"]["programs"] == [{"nativeCSharpSourceRef": selected["id"],
        "graphCapture": {"coverage": "unknown", "unresolved": graph["unresolved"]}}]
    assert known_native_csharp_context(source)
    assert parent == before


@pytest.mark.parametrize("valid_specialization", [True, False])
def test_full_method_coverage_precedes_size_and_only_proved_specialization_can_shrink_it(monkeypatch, valid_specialization):
    reference, calls, record = _specialized_fixture()
    graph = reference["motion"]["programs"][0]
    graph["observations"] = graph["observations"][:1]
    graph["identitySelected"]["observations"] = graph["identitySelected"]["observations"][:1]
    record["code"] += "/*" + "full source padding " * 1500 + "*/"
    record["codeSha256"] = hashlib.sha256(record["code"].encode()).hexdigest()
    specialized = record["identitySpecialized"]
    specialized["proof"]["originalCodeSha256"] = record["codeSha256"]
    specialized["code"] += "/*" + "specialized source padding " * 500 + "*/"
    specialized["codeSha256"] = hashlib.sha256(specialized["code"].encode()).hexdigest()
    specialized["id"] = f'csharp-specialized:{record["id"]}:{specialized["codeSha256"]}:1:1'
    if not valid_specialization:
        specialized["proof"]["identityPredicates"] = {"Projectile.type": 817, "Projectile.aiStyle": 29}
    before = copy.deepcopy((reference, calls))
    from infini_local.pipelines.context import native_csharp_source as source_module
    prepared_lengths = []
    actual = source_module.parent_context_for_stage

    def track(parents, **kwargs):
        packed = parents["A"]["packet"]["raw"]["directProjectile"]["attackReference"]
        prepared_lengths.append(len(json.dumps(packed)))
        return actual(parents, **kwargs)

    monkeypatch.setattr(source_module, "parent_context_for_stage", track)
    projected, _ = native_csharp_source_for_llm(reference, calls)
    selected = projected["nativeCSharpSource"]["records"][0]
    expected = specialized if valid_specialization else record
    assert (selected["coverage"], selected["code"]) == (expected["coverage"], expected["code"])
    assert len(prepared_lengths) == int(valid_specialization)
    if prepared_lengths:
        assert prepared_lengths[0] < len(record["code"])
    assert (reference, calls) == before


@pytest.mark.parametrize("mode", ["json_object", "json_schema"])
def test_graph_selection_failures_keep_their_owner_when_full_source_replaces_slices(monkeypatch, mode):
    from infini_local.core import llm_config
    monkeypatch.setattr(llm_config, "LLM_RESPONSE_FORMAT_MODE", mode)
    parent = _parent()
    reference, _ = _parts(parent)
    graph = reference["motion"]["programs"][0]
    graph["identitySelectionUnavailable"] = 'source work bound: 257 > 192; "unknown" Ω'
    graph["identitySelected"] = copy.deepcopy(graph)
    graph["identitySelected"]["identitySelectionUnavailable"] = "nested selection remains unknown"
    reference["motion"]["programs"].append(copy.deepcopy(graph))
    reference["nativeCSharpSource"]["records"][0]["graphPaths"].append(["motion", "programs", 1])
    before = copy.deepcopy(parent)
    request, _, _ = build_initial_author_request(parent, {}, "selection-diagnostic", model_name="offline-test-model")
    dossier = expand_native_source_references(request_dossier(json.loads(json.dumps(request))))
    source = unpack_attack_tables(dossier["parents"]["A"]["packet"]["raw"]["directProjectile"]["attackReference"])
    record = source["nativeCSharpSource"]["records"][0]
    expected = {"nativeCSharpSourceRef": record["id"], "graphCapture": {
        "identitySelectionUnavailable": graph["identitySelectionUnavailable"],
        "selectedCapture": {"identitySelectionUnavailable": graph["identitySelected"]["identitySelectionUnavailable"]}}}
    assert source["motion"]["programs"] == [expected, expected]
    assert prune_native_csharp_records(source) == source
    assert record["coverage"] == "whole_method"
    assert record["code"] == reference["nativeCSharpSource"]["records"][0]["code"]
    assert known_native_csharp_context(source)
    assert parent == before


@pytest.mark.parametrize("diagnostic", [None, False, {}, ""])
def test_unfamiliar_graph_selection_failure_shape_keeps_original_namespace(diagnostic):
    reference, calls = _parts(_parent())
    reference["motion"]["programs"][0]["identitySelectionUnavailable"] = diagnostic
    before = copy.deepcopy((reference, calls))
    assert native_csharp_source_for_llm(reference, calls) == before


def test_graph_selection_failure_does_not_authorize_invalid_identity_specialization():
    reference, calls, record = _specialized_fixture()
    reference["motion"]["programs"][0]["identitySelectionUnavailable"] = "identity selection work bound"
    record["identitySpecialized"]["proof"]["version"] = 999
    projected, _ = native_csharp_source_for_llm(reference, calls)
    assert projected["nativeCSharpSource"]["records"][0]["code"] == record["code"]
    assert projected["motion"]["programs"][0]["graphCapture"] == {
        "identitySelectionUnavailable": "identity selection work bound"}
    assert known_native_csharp_context(projected)


@pytest.mark.parametrize("capture", [{"identitySelectionUnavailable": None}, {"identitySelectionUnavailable": ""},
    {"identitySelectionUnavailable": "unknown", "futureProof": True}, {"selectedCapture": {"futureProof": True}}])
def test_compact_selection_diagnostics_do_not_admit_unknown_shapes(capture):
    reference, calls = _parts(_parent())
    projected, _ = native_csharp_source_for_llm(reference, calls)
    projected["motion"]["programs"][0]["graphCapture"] = capture
    assert not known_native_csharp_context(projected)


def test_request_source_memo_keeps_calls_modes_and_mechanics_supplements_separate():
    from infini_local.pipelines.context.parents import compact_projectile_profile

    memo = {}
    profile = _parent()["directProjectileRaw"]
    before = copy.deepcopy(profile)
    variants = [copy.deepcopy(profile) for _ in range(5)]
    variants[1]["referencedProjectiles"]["sourceCalls"][0]["at"] = 999
    variants[2]["attackReference"]["nativeCSharpSource"]["records"][0]["codeSha256"] = "d" * 64
    variants[3]["referencedProjectiles"]["version"] = 999
    variants[4]["mechanicsSource"] = {"source": "native_mechanics_source", "version": 1, "records": []}
    for value in variants:
        for readable in (True, False, True):
            expected = compact_projectile_profile(value, prefer_readable_source=readable)
            actual = compact_projectile_profile(value, prefer_readable_source=readable, attack_source_memo=memo)
            assert json.dumps(actual) == json.dumps(expected)
            actual["attackReference"].clear()
            again = compact_projectile_profile(value, prefer_readable_source=readable, attack_source_memo=memo)
            assert json.dumps(again) == json.dumps(expected)
    assert profile == before
    assert variants[4]["mechanicsSource"]["records"] == []


def test_finite_spawn_candidates_keep_source_admission_and_unknown_siblings():
    parent = _parent()
    reference, calls = _parts(parent)
    calls[0]["projectileTypes"] = [1009, 1010]
    calls[0]["unresolved"] += "; finite_integer_cycle"
    before = copy.deepcopy((reference, calls))
    projected, linked = native_csharp_source_for_llm(reference, calls)
    assert projected["motion"]["programs"][0] == {"nativeCSharpSourceRef": "s0"}
    assert linked[0]["projectileTypes"] == [1009, 1010]
    assert linked[0]["unresolved"] == calls[0]["unresolved"]
    assert linked[0]["requiredPredicates"] == calls[0]["requiredPredicates"]
    assert linked[0]["sourceLocation"]["predicates"][0]["id"] == "b3"
    assert (reference, calls) == before

@pytest.mark.parametrize('token', [0x06000001, 0x06000002, True, 0, '100663297'])
def test_new_producer_token_binds_without_model_growth(token):
    parent = _parent()
    reference, _ = _parts(parent)
    reference['nativeCSharpSource']['records'][0]['metadataToken'] = 0x06000001
    baseline, _ = native_csharp_source_for_llm(copy.deepcopy(reference))
    reference['motion']['programs'][0]['metadataToken'] = token
    before = copy.deepcopy(reference)
    result, _ = native_csharp_source_for_llm(reference)
    assert reference == before
    if type(token) is int and token == 0x06000001:
        assert result == baseline
        assert 'metadataToken' not in json.dumps(result)
    else:
        assert result == reference


def test_new_source_call_token_cannot_link_an_overload():
    parent = _parent()
    reference, calls = _parts(parent)
    reference['nativeCSharpSource']['records'][0]['metadataToken'] = 0x06000001
    reference['motion']['programs'][0]['metadataToken'] = 0x06000001
    calls[0]['metadataToken'] = 0x06000002
    result, linked = native_csharp_source_for_llm(reference, calls)
    assert result == reference and linked == calls
    calls[0]['metadataToken'] = 0x06000001
    result, linked = native_csharp_source_for_llm(reference, calls)
    assert result['motion']['programs'][0] == {'nativeCSharpSourceRef': 's0'}
    assert 'metadataToken' not in json.dumps(linked)

@pytest.mark.parametrize('selected_token', [None, 0x06000002, float(0x06000001)])
def test_new_selection_cannot_claim_another_or_unbound_definition(selected_token):
    parent = _parent()
    reference, _ = _parts(parent)
    graph = reference['motion']['programs'][0]
    graph['metadataToken'] = 0x06000001
    reference['nativeCSharpSource']['records'][0]['metadataToken'] = 0x06000001
    selected = copy.deepcopy(graph)
    if selected_token is None:
        selected.pop('metadataToken')
    else:
        selected['metadataToken'] = selected_token
    graph['identitySelected'] = selected
    result, _ = native_csharp_source_for_llm(reference)
    assert result == reference


def _overloads():
    """Two MethodDefs, same name and IL, different signatures and IL/source maps."""
    parent = _parent()
    reference, calls = _parts(parent)
    programs = reference["motion"]["programs"]
    records = reference["nativeCSharpSource"]["records"]
    for rows in (programs, records, calls):
        rows[0]["metadataToken"] = 0x06000017
        rows.append({**copy.deepcopy(rows[0]), "metadataToken": 0x06000018})
    code = records[1]["code"].replace("NativeAI()", "NativeAI(int value)")
    records[1].update(id="second-overload", code=code, codeSha256=hashlib.sha256(code.encode()).hexdigest(),
                      graphPaths=[["motion", "programs", 1]])
    records[1]["locations"][0].update(startLine=5, endLine=5)
    records[1]["locations"][1].update(ilOffset=7, startLine=4, endLine=4)
    programs[1]["predicates"][0]["at"] = 7
    parent["directProjectileRaw"]["referencedProjectiles"]["references"][0]["sourceCallIndices"] = [0, 1]
    return parent


@pytest.mark.parametrize("reverse", [False, True])
def test_author_binds_identical_il_overloads_and_their_own_predicate_lines(reverse):
    parent = _overloads()
    reference, calls = _parts(parent)
    if reverse:
        reference["nativeCSharpSource"]["records"].reverse()
    before = copy.deepcopy(parent)
    request, _, _ = build_initial_author_request(parent, {}, "method-def-overloads", model_name="offline")
    profile = expand_native_source_references(request_dossier(json.loads(json.dumps(request))))[
        "parents"]["A"]["packet"]["raw"]["directProjectile"]
    source = unpack_attack_tables(profile["attackReference"])
    assert known_native_csharp_context(source)
    emitted = source["nativeCSharpSource"]["records"]
    assert len(emitted) == 2
    linked = profile["referencedProjectiles"]["sourceCalls"]
    assert len(linked) == len(calls)
    for index, call in enumerate(linked):
        location = call["sourceLocation"]
        program = source["motion"]["programs"][index]
        assert program == {"nativeCSharpSourceRef": location["sourceRecord"]}
        row, = [r for r in emitted if r["id"] == location["sourceRecord"]]
        original, = [r for r in reference["nativeCSharpSource"]["records"] if r["metadataToken"] == calls[index]["metadataToken"]]
        assert row["code"] == original["code"]
        assert location["statement"]["locations"] == [original["locations"][0]]
        predicate, = location["predicates"]
        site, = predicate["sourceSites"]
        assert site["locations"] == [original["locations"][1]]
    assert parent == before


@pytest.mark.parametrize("bad", ["call_token", "graph_token", "same_token", "oversize_token", "duplicate_location", "null_selection"])
def test_ambiguous_definition_or_bad_mapping_keeps_original_graphs_and_calls(bad):
    reference, calls = _parts(_overloads() if bad in {"call_token", "graph_token", "same_token"} else _parent())
    record = reference["nativeCSharpSource"]["records"][0]
    graph = reference["motion"]["programs"][0]
    if bad == "call_token":
        calls[0].pop("metadataToken")
    elif bad == "graph_token":
        graph.pop("metadataToken")
    elif bad == "same_token":
        record["metadataToken"] = reference["motion"]["programs"][1]["metadataToken"]
    elif bad == "oversize_token":
        record["metadataToken"] = graph["metadataToken"] = 0x106000001
    elif bad == "duplicate_location":
        record["locations"].append({"ilOffset": 10, "unresolved": "decompiler_source_location_unavailable"})
    else:
        graph["identitySelected"] = None
    original = copy.deepcopy((reference, calls))
    actual = native_csharp_source_for_llm(reference, calls)
    assert actual == original
    actual[0]["motion"]["programs"].clear()
    actual[1].clear()
    assert (reference, calls) == original


@pytest.mark.parametrize("bad", ["empty", "wrong_edge", "bool_block", "bool_identity", "duplicate_at", "future_receipt"])
def test_unwitnessed_guard_removal_never_replaces_the_full_body(bad):
    reference, calls, record = _specialized_fixture()
    selected = reference["motion"]["programs"][0]["identitySelected"]
    receipt = copy.deepcopy(selected["identitySelection"])
    selected["identitySelection"] = receipt
    if bad == "empty":
        receipt["selectedEdges"].clear()
    elif bad == "wrong_edge":
        record["identitySpecialized"]["proof"]["selectedEdges"].append(
            {"at": 19, "block": 7, "op": "brtrue", "successor": 27})
        record["identitySpecialized"]["proof"]["removedGuards"] = [19]
    elif bad == "bool_block":
        receipt["selectedEdges"][0]["block"] = False
    elif bad == "bool_identity":
        receipt["identityPredicates"]["Projectile.type"] = True
    elif bad == "duplicate_at":
        record["identitySpecialized"]["proof"]["selectedEdges"].append(
            {**receipt["selectedEdges"][0], "successor": 27})
    else:
        receipt["futureCondition"] = "not established"
    projected, linked = native_csharp_source_for_llm(reference, calls)
    delivered, = projected["nativeCSharpSource"]["records"]
    assert (delivered["coverage"], delivered["code"]) == ("whole_method", record["code"])
    assert linked[0]["sourceLocation"]["statement"]["locations"] == [record["locations"][0]]


@pytest.mark.parametrize("bad", ["guard", "windows", "identity"])
def test_guarded_source_must_belong_to_the_captured_projectile_even_when_preferred(bad):
    reference, calls = _parts(_parent())
    record = reference["nativeCSharpSource"]["records"][0]
    window = {"field": "type", "literal": 2 if bad == "windows" else 1, "guardOffset": 3}
    reference["motion"]["programs"][0]["identityWindows"] = [window]
    record.update(coverage="conditional_ast_regions", coveredWindows=[copy.deepcopy(window)], entryGuards=[{
        "field": "Terraria.Projectile.type", "operator": "==", "literal": 2 if bad == "guard" else 1,
        "ilOffset": 3, "scope": "only_if_original_guard_is_reached; enclosing_dispatch_unknown"}])
    if bad == "identity":
        reference["identityPredicates"]["Projectile.type"] = True
    before = copy.deepcopy((reference, calls))
    assert native_csharp_source_for_llm(reference, calls, preferred_source_records=[record["id"]]) == before


def test_detached_projection_replaces_paths_not_shared_objects_or_other_namespaces():
    reference, calls = _parts(_parent())
    reference["draw"] = {"programs": reference["motion"]["programs"],
                         "nativeCSharpSource": {"unresolved": ["independent capture"]}}
    before = copy.deepcopy((reference, calls))
    projected, linked = native_csharp_source_for_llm(reference, calls)
    assert projected["motion"]["programs"] == [{"nativeCSharpSourceRef": "s0"}]
    assert projected["draw"] == reference["draw"]
    projected["draw"]["programs"][0]["observations"].clear()
    projected["draw"]["nativeCSharpSource"]["unresolved"].clear()
    linked[0]["sourceLocation"]["statement"]["locations"].clear()
    assert (reference, calls) == before


@pytest.mark.parametrize("bad", ["draw", "sourceMethods", "identitySelected", "stale_ref", "unknown_failure"])
def test_source_projection_cannot_take_over_another_capture_or_drop_a_failure(bad):
    reference, calls = _parts(_parent())
    record = reference["nativeCSharpSource"]["records"][0]
    graph = reference["motion"]["programs"][0]
    if bad == "stale_ref":
        reference["motion"]["programs"].append({"nativeCSharpSourceRef": "s0"})
    elif bad == "identitySelected":
        graph["identitySelected"] = copy.deepcopy(graph)
        record["graphPaths"][0].append("identitySelected")
    elif bad == "unknown_failure":
        graph.update(coverage="unknown", unresolved={"newFailure": "captured"})
    else:
        reference[bad] = {"programs": [copy.deepcopy(graph)]}
        record["graphPaths"] = [[bad, "programs", 0]]
    assert native_csharp_source_for_llm(reference, calls) == (reference, calls)


@pytest.mark.parametrize("bad", ["failed_graph", "removed_guard_mapped"])
def test_conflicting_graph_or_line_evidence_keeps_whole_method_and_original_locations(bad):
    reference, calls, record = _specialized_fixture()
    if bad == "failed_graph":
        reference["motion"]["programs"][0]["identitySelectionUnavailable"] = "bound_actor_unproven"
    else:
        variant = record["identitySpecialized"]
        variant["locations"][1] = {"ilOffset": 3, "startLine": 1, "endLine": 1}
        variant["sourceMap"]["specialized"] = copy.deepcopy(variant["locations"])
    source, linked = native_csharp_source_for_llm(reference, calls)
    assert source["nativeCSharpSource"]["records"][0]["code"] == record["code"]
    assert linked[0]["sourceLocation"]["statement"]["locations"] == [record["locations"][0]]


@pytest.mark.parametrize("record_limits,duplicate_gap", [(False, False), (True, False), (False, True)])
def test_verified_whole_method_resolves_only_its_il_projection_budget(record_limits, duplicate_gap):
    parent = _parent()
    reference, _ = _parts(parent)
    parent["directProjectileRaw"].pop("referencedProjectiles")
    graph = reference["motion"]["programs"][0]
    cert = {key: graph[key] for key in ("method", "sourceModuleVersionId", "sourceMethodSha256")}
    reason = "connected_source_dependency_count_bound:193>192"
    graph.clear()
    graph.update(cert, metadataToken=0x06000064, coverage="unknown", unresolved=reason)
    record = reference["nativeCSharpSource"]["records"][0]
    record["metadataToken"] = 0x06000064
    if record_limits:
        record["unresolved"] = ["exceptional execution not evaluated"]
    if duplicate_gap:
        reference["motion"]["programs"].append({**graph, "metadataToken": 0x06000065})
    echo = f"motion_source:{cert['method']}:{reason}"
    reference["coverage"]["unresolved"].append(echo)
    before = copy.deepcopy(parent)
    request, _, _ = build_initial_author_request(parent, {}, "budget-coverage", model_name="offline")
    dossier = expand_native_source_references(request_dossier(request))
    profile = dossier["parents"]["A"]["packet"]["raw"]["directProjectile"]
    source = unpack_attack_tables(profile["attackReference"])
    assert "runtime execution unknown" in source["coverage"]["unresolved"]
    assert (echo in source["coverage"]["unresolved"]) is (record_limits or duplicate_gap)
    assert ("graphCapture" in source["motion"]["programs"][0]) is record_limits
    assert source["nativeCSharpSource"]["records"][0]["code"] == record["code"]
    assert parent == before
