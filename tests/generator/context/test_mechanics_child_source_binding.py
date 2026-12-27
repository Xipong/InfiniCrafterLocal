"""One spawn call must not lose another method's child in Author or Repair."""
from __future__ import annotations

import copy
import hashlib

import pytest

from tests.generator.context.test_author_mechanics_policy import fixture
from tests.generator.context.test_mechanics_context import _profile, _request_parent_views

_CHILD_CODE = "void ChildAI() { if (wet) damage *= 2; }"


def _capture():
    profile = fixture()
    record = profile["mechanicsSource"]["records"][0]
    record["excludedCallOffsets"] = [10]
    links = profile["referencedProjectiles"]
    child = _profile(2)
    child["mechanicsSource"]["records"][0]["code"] = _CHILD_CODE
    links["references"][0]["profile"] = child
    return {"name": "Spawn source", "directProjectileRaw": profile}, record, links


@pytest.mark.parametrize("case", [
    "wrong-call-token", "wrong-record-token", "missing-call-token", "missing-record-token",
    "duplicate", "changed-body", "unproved", "not-a-bool", "different-style", "partial-proof",
    "same-il-other-overload", "two-sites", "wrong-attack-identity", "invalid-methoddef", "wrong-child", "bool-child",
])
def test_unproved_pruning_keeps_child_source_in_both_requests(monkeypatch, case):
    parent, record, links = _capture()
    profile = parent["directProjectileRaw"]
    call = links["sourceCalls"][0]
    if case == "wrong-call-token":
        call["metadataToken"] += 1
    elif case == "wrong-record-token":
        record["metadataToken"] += 1
    elif case == "missing-call-token":
        call.pop("metadataToken")
    elif case == "missing-record-token":
        record.pop("metadataToken")
    elif case == "duplicate":
        profile["mechanicsSource"]["records"].append(dict(record, excludedCallOffsets=[]))
    elif case == "changed-body":
        record["code"] += " // stale"
    elif case == "unproved":
        record["receiverBinding"] = "unproved"
    elif case == "not-a-bool":
        record["identityPruning"]["allowed"] = 1
    elif case == "different-style":
        profile["aiStyle"] = 2
    elif case == "partial-proof":
        record.pop("identityPruning")
    elif case == "same-il-other-overload":
        record["excludedCallOffsets"] = []
        profile["mechanicsSource"]["records"].append(dict(record, metadataToken=0x06000002,
            spawnTypeCandidates=[{"at": 10, "projectileTypes": [3],
                "scope": "reaching_literal_local_stores; conservative_control_flow_union_not_execution"}]))
    elif case == "wrong-attack-identity":
        profile["attackReference"]["identityPredicates"]["Projectile.aiStyle"] += 1
    elif case == "wrong-child":
        call["projectileTypes"] = [5]
    elif case == "bool-child":
        call["projectileTypes"] = [True, 2]
    elif case == "invalid-methoddef":
        call["metadataToken"] = record["metadataToken"] = 0x106000001
    elif case == "two-sites":
        links["sourceCalls"].append(dict(call, metadataToken=0x06000002))
        links["references"][0]["sourceCallIndices"].append(1)
    for raw in _request_parent_views(monkeypatch, parent, "json_object"):
        if case == "different-style":
            # A conflicting identity keeps the full raw capture instead.
            assert raw["directProjectile"]["aiStyle"] == 2
            child = raw["directProjectile"]["referencedProjectiles"]["references"][0]["profile"]
            assert child["mechanicsSource"]["records"][0]["code"] == _CHILD_CODE
            continue
        model = raw["mechanics"]
        assert model["uncertainty"]["excludedChildProfiles"] == []
        assert [row["code"] for row in model["source"] if 2 in row["projectiles"]] == [_CHILD_CODE]
        if case == "not-a-bool":
            strict = profile["attackReference"]["nativeCSharpSource"]["records"][0]
            assert strict["code"] in [row["code"] for row in model["source"]]


@pytest.mark.parametrize("via_candidates", [False, True])
def test_exact_producer_can_exclude_child_after_source_projection(monkeypatch, via_candidates):
    parent, record, _ = _capture()
    if via_candidates:
        record.update(excludedCallOffsets=[], spawnTypeCandidates=[{"at": 10, "projectileTypes": [3],
            "scope": "reaching_literal_local_stores; conservative_control_flow_union_not_execution"}])
    other = copy.deepcopy(record)
    other.update(metadataToken=0x06000002, excludedCallOffsets=[], spawnTypeCandidates=[])
    parent["directProjectileRaw"]["mechanicsSource"]["records"].insert(0, other)
    for raw in _request_parent_views(monkeypatch, parent, "json_schema"):
        model = raw["mechanics"]
        assert all(_CHILD_CODE != row["code"] for row in model["source"])
        assert [row["child"] for row in model["uncertainty"]["excludedChildProfiles"]] == [2]
        envelope = next(row["value"] for row in model["uncertainty"]["sourceFacts"]
                        if row["sourcePath"] == "directProjectile.referencedProjectiles")
        assert "metadataToken" not in envelope["sourceCalls"][0]


def test_same_projected_source_uses_its_own_method_and_call_not_text_order(monkeypatch):
    # The two verified bodies have identical model-visible code. Tokens and
    # graph paths are the only evidence for binding their readable projections.
    profile = fixture()
    reference = profile["attackReference"]
    programs = reference["motion"]["programs"]
    strict = reference["nativeCSharpSource"]["records"]
    readable = profile["mechanicsSource"]["records"]
    links = profile["referencedProjectiles"]
    calls = links["sourceCalls"]
    second = 0x06000002
    programs.append(dict(copy.deepcopy(programs[0]), metadataToken=second))
    path = [["motion", "programs", 1]]
    strict.insert(0, dict(copy.deepcopy(strict[0]), metadataToken=second, id="other", graphPaths=path))
    body = "void NativeAI() { if (wet) EmitBeam(1.5f); }"
    readable.append(dict(copy.deepcopy(readable[0]), metadataToken=second, graphPaths=path, code=body,
                         codeSha256=hashlib.sha256(body.encode()).hexdigest()))
    calls.append(dict(copy.deepcopy(calls[0]), metadataToken=second))
    links["references"][0]["sourceCallIndices"].append(1)
    parent = {"name": "Two definitions", "directProjectileRaw": profile}
    for raw in _request_parent_views(monkeypatch, parent, "json_object"):
        model = raw["mechanics"]
        envelope = next(row["value"] for row in model["uncertainty"]["sourceFacts"]
                        if row["sourcePath"] == "directProjectile.referencedProjectiles")
        bound = [row["sourceLocation"]["mechanicsSourceIndex"] for row in envelope["sourceCalls"]]
        assert [model["source"][index]["code"] for index in bound] == [row["code"] for row in readable]
        assert len(model["source"]) == 2


def test_stale_verified_supplement_needs_its_original_attack_capture(monkeypatch):
    parent, _, _ = _capture()
    profile = parent["directProjectileRaw"]
    source = profile["mechanicsSource"]
    attack = profile.pop("attackReference")
    stale = attack["nativeCSharpSource"]["records"][0]
    source["verifiedSourceRecords"] = [stale]
    source["authorSelection"] = {"aliases": {"s0": 0}}
    for raw in _request_parent_views(monkeypatch, parent, "json_object"):
        bodies = [row["code"] for row in raw["mechanics"]["source"] if 1 in row["projectiles"]]
        assert bodies == [source["records"][0]["code"]]
