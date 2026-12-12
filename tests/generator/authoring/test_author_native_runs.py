"""Lossless local grouping in the actual one-shot Author request."""
from __future__ import annotations

import copy
import json

import pytest

from infini_local.core import llm_config
from infini_local.pipelines.author.request import build_initial_author_request
from infini_local.pipelines.context.author_source_notation import compact_author_parent_context
from prompt_packet_helpers import expand_native_source_references, request_dossier


def _wire(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _graph():
    values = {str(i): ["call", {"member": i}, [str(i - 1), "local_entry:3"], 120 if i % 40 < 30 else 3]
              for i in range(120, 360)}
    values["local_entry:3"] = ["unresolved_local_entry", {"member": 0}, [], 0]
    return {"source": "parent_reachable_compiled_source_graph", "version": 1,
            "nodes": [{"values": values, "id": 0, "statements": ["120", "121"], "unresolved": ["opaque"]}]}


def _dispatch():
    conditions = [{"requiredArm": "true" if 10 <= i < 15 else "false",
                   "condition": f"state == {i % 19}"} for i in range(60)]
    return {"source": "conditional_native_item_dispatch_csharp", "version": 1,
            "roots": [{"records": [{"method": "M", "code": "if (active) Run();", "entryCondition": "active",
                                    "coverage": "conditional_source_region_with_unresolved_inputs",
                                    "enclosingConditions": conditions}]}]}


def _site(index, offset):
    return {"sourcePath": f"directProjectile.attackReference.motion.programs[{index}].graphCapture",
            "value": {"coverage": "unknown", "unresolved": f"effect_source_site@{offset}:effect_source_site_count_bound"}}


def _context():
    facts = [_site(i, i % 4) for i in range(20)] + [_site(19, 3)]
    raw = {"item": {"parentSourceGraph": _graph()},
           "mechanics": {"itemRules": {"nativeItemDispatchReference": _dispatch()},
                         "uncertainty": {"sourceFacts": facts}}}
    return {"parents": {"A": {"packet": {"raw": raw}}}}


@pytest.mark.parametrize("mode", ["json_schema", "json_object"])
def test_author_request_groups_local_repetitions_but_retains_all_guards_and_il(monkeypatch, mode):
    monkeypatch.setattr(llm_config, "LLM_RESPONSE_FORMAT_MODE", mode)
    parent = {"name": "source", "parentSourceGraph": _graph(), "nativeItemDispatchReference": _dispatch(),
              "directProjectileRaw": {"type": 42, "mechanicsSource": {
                  "source": "native_mechanics_source", "version": 1, "identity": {"type": 42},
                  "records": [{"method": "Test", "code": "if (enabled) Run();"}], "unresolved": ["unknown"]}}}
    before = copy.deepcopy(parent)
    request, body, _ = build_initial_author_request(parent, {}, "grouped-native", model_name="offline")
    assert parent == before
    assert request["response_format"]["type"] == mode
    delivered = request_dossier(json.loads(json.dumps(request)))
    assert {"byILBlock", "conditionRuns"} <= set(delivered["parentContextNotation"])
    assert body == build_initial_author_request(parent, {}, "grouped-native", model_name="offline")[1]
    raw = expand_native_source_references(delivered)["parents"]["A"]["packet"]["raw"]
    assert _wire(raw["item"]["parentSourceGraph"]) == _wire(before["parentSourceGraph"])
    assert raw["mechanics"]["itemRules"]["nativeItemDispatchReference"] == before["nativeItemDispatchReference"]
    assert raw["mechanics"]["source"][0]["code"] == "if (enabled) Run();"


def test_repeated_block_ids_offsets_and_mixed_arms_roundtrip_without_foreign_rewrites():
    context = _context()
    raw = context["parents"]["A"]["packet"]["raw"]
    facts = raw["mechanics"]["uncertainty"]["sourceFacts"]
    facts.insert(8, _site("008", 12))
    facts.insert(10, _site(5, 2147483648))
    facts.insert(11, {**_site(9, 3), "futureScope": True})
    facts.insert(14, _site(12, "0" * 5000))
    raw["item"]["tooltipSource"] = {"facts": facts, "graph": raw["item"]["parentSourceGraph"]}
    context["parents"]["B"] = {"packet": {"raw": {**raw, "generatedParent": {"literal": True}}}}
    before = copy.deepcopy(context)
    result = compact_author_parent_context(context)
    assert context == before and result["parents"]["B"] == before["parents"]["B"]
    assert len(_wire(result)) < len(_wire(context))
    assert "unknownMotionSites" in result["parentContextNotation"]
    decoded = expand_native_source_references(json.loads(_wire(result)))["parents"]
    assert decoded == before["parents"]
    assert compact_author_parent_context(result) == result
    assert result["parents"]["A"]["packet"]["raw"]["item"]["tooltipSource"] == raw["item"]["tooltipSource"]


@pytest.mark.parametrize("marker", ["byILBlock", "conditionRuns", "unknownMotionSites"])
def test_existing_notation_key_remains_literal(marker):
    context = _context()
    context["future"] = {marker: [False, 0, 0.0]}
    assert compact_author_parent_context(context) == context


def test_future_fields_bad_shapes_and_tiny_batches_never_acquire_a_guide():
    context = _context()
    raw = context["parents"]["A"]["packet"]["raw"]
    raw["item"]["parentSourceGraph"]["nodes"][0]["values"]["120"][-1] = True
    dispatch = raw["mechanics"]["itemRules"]["nativeItemDispatchReference"]
    dispatch["roots"][0]["records"][0]["enclosingConditions"][1]["future"] = None
    raw["mechanics"]["uncertainty"]["sourceFacts"] = [_site(1, 200), _site(2, 200)]
    assert compact_author_parent_context(context) == context
