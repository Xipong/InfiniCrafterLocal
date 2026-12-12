"""Gameplay gets source evidence, not graph-build counters or identity digests."""
from __future__ import annotations

import copy
import json

import pytest

from infini_local.core import llm_config
from infini_local.pipelines.author.request import build_initial_author_request
from infini_local.pipelines.context.parent_stage import parent_context_for_stage
from prompt_packet_helpers import expand_native_source_references, request_dossier


def _graph():
    return {
        "source": "parent_reachable_compiled_source_graph", "version": 1,
        "scope": "Conditional source; hooks were not executed.",
        "roots": [{"node": 0, "event": "OnHitNPC", "owner": "attached_GlobalItem"}],
        "members": [{"module": 0, "name": "Mod.Hit()", "returns": "System.Void"}],
        "modules": [{"assembly": "Mod", "mvid": "11223344-00aa-22bb-cc44-112233445566"}],
        "nodes": [{"id": 0, "method": 0, "sha256": "a" * 64, "coverage": "source_slice",
                   "sourceSelection": "mechanical_core", "unresolved": ["opaque_target"],
                   "nativeIdentity": {"selection": "certified_receiver_identity_cfg", "selectedEdgeCount": 8,
                                      "blockedIdentityReadCount": 4, "blockedIdentityReadsOmitted": 1},
                   "values": {"7": ["ldarg", 1, [], 0], "9": ["brfalse", 15, ["7"], 0]},
                   "blocks": [[0, [10, 15], 9, []]], "statements": ["9"], "omittedStatementCount": 4}],
        "edges": [{"from": 0, "at": 9, "kind": "helper_source", "unresolved": "unbound_target"}],
        "limits": {"nodes": 48, "edges": 192, "helperDepth": 6, "characters": 40000,
                   "allocatedCharacters": 30000, "reservedCatalogCoverageCharacters": 320,
                   "discoveryNodes": 256, "discoveryEdges": 1024},
        "omittedNodeCount": 3, "omittedEdgeCount": 0, "omittedBodyCount": 1, "omittedRootCount": 0,
        "nativeCatalogCoverage": {"shoot": "no_supported_catalog_record; absence_not_proved"},
        "unresolved": ["source_character_bound", "attached_GlobalItem_roster_unavailable"],
        "completeness": "partial_source_graph",
    }


def _delivered(parent, other=None):
    request, _, _ = build_initial_author_request(parent, other or {}, "graph", model_name="offline")
    return expand_native_source_references(request_dossier(json.loads(json.dumps(request))))["parents"]


@pytest.mark.parametrize("mode", ["json_schema", "json_object"])
@pytest.mark.parametrize("with_mechanics", [True, False])
def test_graph_evidence_keeps_gates_and_omissions_but_not_export_costs(monkeypatch, mode, with_mechanics):
    monkeypatch.setattr(llm_config, "LLM_RESPONSE_FORMAT_MODE", mode)
    parent = {"name": "Item", "parentSourceGraph": _graph()}
    if with_mechanics:
        parent["directProjectileRaw"] = {"type": 3, "mechanicsSource": {
            "source": "native_mechanics_source", "version": 1, "identity": {"type": 3},
            "records": [], "unresolved": []}}
    before = copy.deepcopy(parent)
    raw = _delivered(parent)["A"]["packet"]["raw"]
    expected = copy.deepcopy(before["parentSourceGraph"])
    del expected["limits"], expected["modules"][0]["mvid"]
    node = expected["nodes"][0]
    del node["sha256"], node["sourceSelection"], node["nativeIdentity"]["selectedEdgeCount"]
    assert raw["item"]["parentSourceGraph"] == expected
    assert parent == before
    for stage in ("visual", "vfx"):
        packet = {"packet": {"raw": {"item": parent}}}
        projected = parent_context_for_stage({"A": packet}, stage=stage)
        assert projected["parents"]["A"]["packet"]["raw"]["item"]["parentSourceGraph"] == before["parentSourceGraph"]


@pytest.mark.parametrize("change", ["module", "hash", "bad-count", "old-schema", "unknown", "bad-method"])
def test_conflicting_or_unfamiliar_captures_never_lose_identity(change):
    original = _graph()
    other = copy.deepcopy(original)
    if change == "module":
        other["modules"][0]["mvid"] = "21223344-00aa-22bb-cc44-112233445566"
    elif change == "hash":
        other["nodes"][0]["sha256"] = "b" * 64
    elif change == "bad-count":
        other["limits"]["nodes"] = False
    elif change == "old-schema":
        del other["limits"]["discoveryEdges"]
    elif change == "unknown":
        other["limits"]["future"] = 1
    else:
        other["nodes"][0]["method"] = 4
    parents = _delivered({"name": "A", "parentSourceGraph": original}, {"name": "B", "parentSourceGraph": other})
    for label, expected in zip(("A", "B"), (original, other)):
        sent = parents[label]["packet"]["raw"]["item"]["parentSourceGraph"]
        assert sent["nodes"] == expected["nodes"] and sent["modules"] == expected["modules"]
        if label == "B" and change == "unknown":
            assert sent["transportOmissions"]["unknownFieldCount"] == 1
