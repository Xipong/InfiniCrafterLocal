"""Exact volley/target choices, omission provenance, strict wire and frozen Repair."""

from copy import deepcopy

import pytest
from infini_local.core.runtime_authoring.capability_registry import CAPABILITY_REGISTRY
from infini_local.core.runtime_authoring.compiler import compile_runtime_program
from infini_local.core.runtime_authoring.program_schema import apply_repair_patch
from infini_local.core.runtime_authoring.repair.filter import filter_repair_patch_scope
from infini_local.core.runtime_authoring.repair.scope import build_runtime_repair_scope
from infini_local.core.runtime_authoring.validator import validate_runtime_program
from infini_local.core.runtime_authoring.wire_validator import validate_runtime_wire
from infini_local.pipelines.author.item_contract import project_provider_author_item_to_local
from infini_local.pipelines.author.request import build_initial_author_request
from infini_local.qa.capability_witnesses import build_capability_witness

OPTIONS = {"count": 4, "spreadRadians": 0.6, "targetPolicy": "player_assigned_first",
           "requireLineOfSight": True, "hardRange": True}


def _fixture(**options):
    doc = build_capability_witness("target_and_fire")
    call = next(c for c in doc["runtimeProgram"]["calls"] if c["fn"] == "target_and_fire")
    call["params"].update(options)
    return doc, call


def _targeting(wire):
    return next(e["targeting"] for e in wire["runtimeProgram"]["entities"] if e.get("targeting"))


# All pairs of choices, plus simultaneous non-defaults; each wire field is still
# checked independently against its authored value and exact receipt.
@pytest.mark.parametrize("count,spread,policy,los,hard", [
    (1, 0.0, "distance_score", False, False),
    (1, 0.0, "player_assigned_first", True, True),
    (1, 0.75, "distance_score", True, True),
    (1, 0.75, "player_assigned_first", False, False),
    (4, 0.0, "distance_score", False, True),
    (4, 0.0, "player_assigned_first", True, False),
    (4, 0.75, "distance_score", True, False),
    (4, 0.75, "player_assigned_first", False, True),
    (4, 0.75, "player_assigned_first", True, True),
])
def test_pairwise_targeting_choices_deliver_exact_fields_and_receipts(count, spread, policy, los, hard):
    values = dict(zip(OPTIONS, (count, spread, policy, los, hard)))
    doc, call = _fixture(**values)
    before = deepcopy(doc)
    wire = compile_runtime_program(doc)
    assert doc == before
    assert validate_runtime_program(doc)["ok"]
    assert validate_runtime_wire(wire)["ok"]
    assert {k: _targeting(wire)[k] for k in OPTIONS} == values
    assert wire["runtimeContract"]["technicalLoweringAudit"]["ok"]
    receipts = [r for r in wire["runtimeContract"]["finalWireReceipts"] if r.get("callId") == call["id"]]
    for key, value in values.items():
        rows = [r for r in receipts if r["authoredPath"].endswith(".params." + key)]
        assert len(rows) == 1 and rows[0]["value"] == value
        assert rows[0]["status"] == "delivered"
        assert rows[0]["finalPath"].endswith(".targeting." + key)


@pytest.mark.parametrize("key,value", [
    ("count", None),
    ("count", True),
    ("count", 1.0),
    ("count", 0),
    ("count", 5),
    ("spreadRadians", -0.1),
    ("spreadRadians", 0.7501),
    ("spreadRadians", 1e-50),
    ("targetPolicy", None),
    ("targetPolicy", "nearest"),
    ("requireLineOfSight", None),
    ("hardRange", None),
])
def test_invalid_present_choices_stay_red_in_author_and_wire_without_provenance(key, value):
    doc, call = _fixture(**OPTIONS)
    wire = compile_runtime_program(doc)
    wire.pop("runtimeContract")
    call["params"][key] = value
    _targeting(wire)[key] = value
    for obj, validator, suffix in ((doc, validate_runtime_program, ".params."), (wire, validate_runtime_wire, ".targeting.")):
        before = deepcopy(obj)
        report = validator(obj)
        assert not report["ok"]
        assert any(r["path"].endswith(suffix + key) for r in report["errors"])
        assert obj == before


def test_retained_wire_absence_is_accepted_without_inventing_choices():
    doc, _ = _fixture()
    wire = compile_runtime_program(doc)
    wire.pop("runtimeContract")
    for key in OPTIONS:
        _targeting(wire).pop(key)
    before = deepcopy(wire)
    assert validate_runtime_wire(wire)["ok"]
    assert wire == before


@pytest.mark.parametrize("mode", ("json_object", "json_schema"))
def test_real_author_packet_and_nullable_inverse_preserve_every_explicit_choice(monkeypatch, mode):
    monkeypatch.setattr('infini_local.core.llm_config.LLM_RESPONSE_FORMAT_MODE', mode)
    request, user, _ = build_initial_author_request({}, {}, "targeting", model_name="test-model")
    doc, call = _fixture(**OPTIONS)
    assert project_provider_author_item_to_local(doc, response_format=request["response_format"]) == doc
    # Only schema-owned optional nulls are removed; json_object null stays RED.
    call["params"]["hardRange"] = None
    local = project_provider_author_item_to_local(doc, response_format=request["response_format"])
    params = next(c["params"] for c in local["runtimeProgram"]["calls"] if c["fn"] == "target_and_fire")
    assert ("hardRange" not in params) == (mode == "json_schema")


def test_frozen_repair_repairs_one_invalid_choice_and_preserves_absent_and_valid_neighbors():
    good, good_call = _fixture(count=4)
    for key in OPTIONS.keys() - {"count"}:
        good_call["params"].pop(key, None)
    broken = deepcopy(good)
    bad_call = next(c for c in broken["runtimeProgram"]["calls"] if c["fn"] == "target_and_fire")
    bad_call["params"]["count"] = 5
    scope = build_runtime_repair_scope(broken, validate_runtime_program(broken)["errors"])
    assert scope["fieldPermissions"]["calls"] == [{"id": bad_call["id"], "paths": ["params.count"]}]
    hostile = deepcopy(good_call)
    hostile["params"].update(OPTIONS)
    hostile["params"]["sameTargetBias"] = 0.9
    filtered, audit = filter_repair_patch_scope(broken, {"callsUpsert": [hostile], "note": "count"}, scope)
    assert audit["ok"] and audit["ignoredChanges"]
    assert apply_repair_patch(broken, filtered) == good


@pytest.mark.parametrize("with_provenance", [False, True])
@pytest.mark.parametrize("kind", ["item_body", "noncontroller_projectile"])
def test_targeting_extensions_require_the_executable_owner(kind, with_provenance):
    doc, _ = _fixture(**OPTIONS)
    wire = compile_runtime_program(doc)
    target = next(row for row in wire["runtimeProgram"]["entities"]
                  if row["kind"] == "item_body" if kind == "item_body") if kind == "item_body" else next(
                      row for row in wire["runtimeProgram"]["entities"]
                      if row["kind"] != "item_body" and not row.get("controller", {}).get("code"))
    target["targeting"] = dict(OPTIONS)
    if not with_provenance:
        wire.pop("runtimeContract")
    before = deepcopy(wire)
    report = validate_runtime_wire(wire)
    assert not report["ok"]
    assert any(row.get("code") == "targeting_extension_owner" for row in report["errors"])
    assert wire == before


def test_targeting_extension_requires_a_receipt_when_contract_is_present():
    doc, _ = _fixture(**OPTIONS)
    wire = compile_runtime_program(doc)
    rows = wire["runtimeContract"]["finalWireReceipts"]
    wire["runtimeContract"]["finalWireReceipts"] = [row for row in rows if not row["finalPath"].endswith(".targeting.count")]
    report = validate_runtime_wire(wire)
    assert not report["ok"]
    assert any(row.get("code") == "targeting_extension_provenance" for row in report["errors"])


@pytest.mark.parametrize('kind,movement', [
    ("temporary_helper", None),
    ("temporary_helper", "move_straight"),
    ("temporary_helper", "orbit"),
    ("stationary_projectile", None),
    ("stationary_projectile", "orbit"),
])
def test_firing_controller_preserves_explicit_same_entity_movement_and_stationary_omission(kind, movement):
    doc, controller = _fixture()
    next(e for e in doc["runtimeProgram"]["entities"] if e["id"] == controller["target"])["kind"] = kind
    if movement is not None:
        motion = deepcopy(next(c for c in build_capability_witness(movement)["runtimeProgram"]["calls"] if c["fn"] == movement))
        motion.update(id="controller_motion", target=controller["target"])
        doc["runtimeProgram"]["calls"].append(motion)
    before = deepcopy(doc)
    report = validate_runtime_program(doc)
    assert report["ok"], report
    wire = compile_runtime_program(doc)
    assert doc == before  # No inferred movement or rewritten stationary substitute.
    target = next(e for e in wire["runtimeProgram"]["entities"] if e["id"] == controller["target"])
    assert target["controller"]["name"] == "target_and_fire"
    if movement is None:
        assert "movement" not in target
    else:
        if movement == "orbit":
            assert target["orbit"] == {"anchor": "owner_center", "radiusPx": .1, "radiansPerUpdate": .1,
                "phaseRadians": .1, "identityPhaseRadians": .1}
            assert "movement" not in target
        else:
            assert target["movement"]["name"] == movement
    shot = next(e for e in wire["runtimeProgram"]["entities"] if e["id"] == controller["params"]["shotEntity"])
    assert shot["movement"]["name"] == "move_straight"
    assert validate_runtime_wire(wire)["ok"]
    wire.pop("runtimeContract")
    assert validate_runtime_wire(wire)["ok"]


def test_firing_controller_does_not_infer_a_movement_from_unknown_wire_driver():
    doc, call = _fixture()
    wire = compile_runtime_program(doc)
    wire.pop("runtimeContract")
    controller = next(e for e in wire["runtimeProgram"]["entities"] if e["id"] == call["target"])
    controller["movement"] = {"name": "invented_orbit", "code": 999, "params": {}}
    assert not validate_runtime_wire(wire)["ok"]


def test_moving_firing_helper_velocity_modifier_obeys_declared_kinds_and_position_exclusion():
    doc, controller = _fixture()
    next(e for e in doc["runtimeProgram"]["entities"] if e["id"] == controller["target"])["kind"] = "temporary_helper"
    motion = deepcopy(next(c for c in build_capability_witness("move_straight")["runtimeProgram"]["calls"] if c["fn"] == "move_straight"))
    motion.update(id="controller_motion", target=controller["target"])
    doc["runtimeProgram"]["calls"].append(motion)
    modifier_fn = next(name for name, cap in CAPABILITY_REGISTRY.items() if cap.category == "motion_modifier")
    modifier = deepcopy(next(c for c in build_capability_witness(modifier_fn)["runtimeProgram"]["calls"] if c["fn"] == modifier_fn))
    modifier.update(id="wrong_kind_modifier", target=controller["target"])
    doc["runtimeProgram"]["calls"].append(modifier)
    assert "temporary_helper" in CAPABILITY_REGISTRY[modifier_fn].target_kinds
    assert validate_runtime_wire(compile_runtime_program(doc))["ok"]
    modifier["target"] = next(e["id"] for e in doc["runtimeProgram"]["entities"] if e["kind"] == "item_body")
    report = validate_runtime_program(doc)
    assert not report["ok"]
    assert any(e["code"] == "wrong_target_kind" for e in report["errors"])
    modifier["target"] = controller["target"]
    orbit = deepcopy(next(c for c in build_capability_witness("orbit")["runtimeProgram"]["calls"] if c["fn"] == "orbit"))
    orbit.update(id="absolute_orbit", target=controller["target"])
    doc["runtimeProgram"]["calls"].append(orbit)
    assert any(e["code"] == "exclusive_component_conflict" for e in validate_runtime_program(doc)["errors"])


def _shot(doc):
    return next(row for row in doc["runtimeProgram"]["calls"]
                if row["fn"] == "spawn" and row["target"] == "witness_shot")


def _aim_case(fn):
    doc = build_capability_witness(fn)
    call = next(row for row in doc["runtimeProgram"]["calls"] if row["fn"] == fn)
    if fn == "target_and_fire":
        _shot(doc)["params"]["aim"] = "velocity"
    if fn == "seek":
        call["params"].update(target="nearest_npc", searchRange=20, requireLineOfSight=True)
    else:
        call["params"]["targetPolicy"] = "boss_first"
    call["params"]["maxLeadSeconds"] = 0.375
    return doc, call


def _aim_component(wire, fn):
    member = {"target_and_fire": "targeting", "homing": "homingModifier", "seek": "seek"}[fn]
    component = next(e[member] for e in wire["runtimeProgram"]["entities"] if e.get(member))
    return component[0] if fn == "seek" else component


@pytest.mark.parametrize("mode", ["json_object", "json_schema"])
def test_predicted_turret_and_guided_child_survive_real_author_and_exact_receipts(monkeypatch, mode):
    from repair_test_helpers import provider_roundtrip

    monkeypatch.setattr("infini_local.core.llm_config.LLM_RESPONSE_FORMAT_MODE", mode)
    request, _, _ = build_initial_author_request({}, {}, "intercept", model_name="test-model")
    doc, controller = _aim_case("target_and_fire")
    child = controller["params"]["shotEntity"]
    for fn in ("seek", "homing"):
        _, call = _aim_case(fn)
        call.update(id="child_" + fn, target=child)
        doc["runtimeProgram"]["calls"].append(call)
    for call in doc["runtimeProgram"]["calls"]:
        if call["fn"] == "projectile_collision" and call["target"] == child:
            call["params"]["updatesPerTick"] = 4
    source = {key: doc[key] for key in ("name", "category", "runtimeProgram")}
    restored = provider_roundtrip(source, request["response_format"])
    wire = compile_runtime_program(restored)
    assert validate_runtime_wire(wire)["ok"]
    assert wire["runtimeContract"]["technicalLoweringAudit"]["ok"]
    for fn in ("seek", "homing", "target_and_fire"):
        component = _aim_component(wire, fn)
        assert component["maxLeadTicks"] == 23  # World ticks, never AI updates.
        if fn != "seek":
            assert component["targetPolicy"] == "boss_first"
        receipts = wire["runtimeContract"]["finalWireReceipts"]
        for field in ("maxLeadTicks", "targetPolicy") if fn != "seek" else ("maxLeadTicks",):
            receipt, = [r for r in receipts if r.get("fn") == fn and r.get("finalPath", "").endswith("." + field)]
            assert receipt["value"] == component[field]
            assert receipt["authoredPath"].endswith(".params." + ("maxLeadSeconds" if field == "maxLeadTicks" else field))
            missing = deepcopy(wire)
            missing["runtimeContract"]["finalWireReceipts"].remove(receipt)
            assert not validate_runtime_wire(missing)["ok"]


@pytest.mark.parametrize("fn", ["target_and_fire", "homing", "seek"])
def test_prediction_requires_bounded_nonzero_integer_horizon_on_wire(fn):
    doc, call = _aim_case(fn)
    for seconds, ticks in ((1 / 60, 1), (3, 180)):
        call["params"]["maxLeadSeconds"] = seconds
        wire = compile_runtime_program(doc)
        wire.pop("runtimeContract")
        assert _aim_component(wire, fn)["maxLeadTicks"] == ticks
        assert validate_runtime_wire(wire)["ok"]
    for invalid in [True, None, "1", 0, 0.001, 3.001]:
        call["params"]["maxLeadSeconds"] = invalid
        assert not validate_runtime_program(doc)["ok"]
    for invalid in [True, None, "1", 0, 1.0, 181]:
        _aim_component(wire, fn)["maxLeadTicks"] = invalid
        assert not validate_runtime_wire(wire)["ok"]
    old = compile_runtime_program(build_capability_witness(fn))
    assert "maxLeadTicks" not in _aim_component(old, fn)


@pytest.mark.parametrize("fn", ["target_and_fire", "homing"])
def test_npc_policy_enum_is_closed_after_delivery(fn):
    doc, call = _aim_case(fn)
    for token in ("distance_score", "player_assigned_first", "player_assigned_only", "boss_first", "lowest_life", "highest_life"):
        call["params"]["targetPolicy"] = token
        wire = compile_runtime_program(doc)
        assert _aim_component(wire, fn)["targetPolicy"] == token
    wire.pop("runtimeContract")
    for value in (None, "BOSS_FIRST", "lowest_life ", True):
        call["params"]["targetPolicy"] = _aim_component(wire, fn)["targetPolicy"] = value
        assert not validate_runtime_program(doc)["ok"]
        assert not validate_runtime_wire(wire)["ok"]


@pytest.mark.parametrize("case", ["cursor", "shift", "zero", "cone", "above", "wrong_kind", "seek_owner"])
def test_prediction_owns_only_the_incompatible_optional_leaf(case):
    fn = "seek" if case == "seek_owner" else "target_and_fire"
    doc, call = _aim_case(fn)
    if fn == "seek":
        call["params"].update(target="owner_center")
        del call["params"]["searchRange"], call["params"]["requireLineOfSight"]
    else:
        shot = _shot(doc)["params"]
        if case == "wrong_kind":
            next(e for e in doc["runtimeProgram"]["entities"] if e["id"] == "witness_shot")["kind"] = "temporary_helper"
        else:
            shot.update({
                "cursor": {"aim": "cursor"}, "shift": {"offsetBlocks": 1}, "zero": {"velocity": {"speed": 0}},
                "cone": {"velocity": {"cone": {"minSpeed": 1, "maxSpeed": 20, "halfAngleRadians": 0.1}}},
                "above": {"position": {"above": "activation_origin", "heightTiles": 2, "activationDelay": 0.2}},
            }[case])
    report = validate_runtime_program(doc)
    scope = build_runtime_repair_scope(doc, report["errors"])
    assert scope["fieldPermissions"]["calls"] == [{"id": call["id"], "paths": ["params.maxLeadSeconds"]}]
    assert scope["deletable"]["callParamKeys"] == [{"callId": call["id"], "key": "maxLeadSeconds"}]
    expected = deepcopy(doc)
    next(c for c in expected["runtimeProgram"]["calls"] if c["id"] == call["id"])["params"].pop("maxLeadSeconds")
    candidate = deepcopy(call)
    candidate["params"].pop("maxLeadSeconds")
    candidate["params"].update({"count": 4} if fn != "seek" else {"target": "cursor"})
    patch, audit = filter_repair_patch_scope(doc, {"callsUpsert": [candidate], "note": "remove inactive lead"}, scope)
    assert audit["ignoredChanges"] and apply_repair_patch(doc, patch) == expected
    wire = compile_runtime_program(expected)
    wire.pop("runtimeContract")
    assert validate_runtime_wire(wire)["ok"]
    _aim_component(wire, fn)["maxLeadTicks"] = 5
    assert not validate_runtime_wire(wire)["ok"]


@pytest.mark.parametrize("conflict", ["disk", "radial", "pool", "live"])
def test_impossible_volley_is_refused_before_paid_art_and_only_bad_controller_leaf_can_change(conflict):
    doc, call = _fixture(count=4, spreadRadians=0.4)
    if conflict in ("pool", "live"):
        owner = call["target"] if conflict == "pool" else call["params"]["shotEntity"]
        doc["runtimeProgram"]["calls"].append({"id": "limit", "target": owner,
            "fn": "descendant_limit" if conflict == "pool" else "projectile_limit", "params": {"maxActive": 3}})
        field, value = "count", 3
    else:
        velocity = {"maxSpeed": 22.5}
        if conflict == "radial":
            velocity["minSpeed"] = 15
        _shot(doc)["params"].update(velocity={conflict: velocity}, aim="velocity")
        field, value = "spreadRadians", 0
    before = deepcopy(doc)
    report = validate_runtime_program(doc)
    assert not report["ok"] and doc == before
    scope = build_runtime_repair_scope(doc, report["errors"])
    assert scope["fieldPermissions"]["calls"] == [{"id": call["id"], "paths": ["params." + field]}]
    bad = call["params"][field]
    call["params"][field] = value
    wire = compile_runtime_program(doc)
    wire.pop("runtimeContract")
    assert validate_runtime_wire(wire)["ok"]
    _targeting(wire)[field] = bad
    assert not validate_runtime_wire(wire)["ok"]


@pytest.mark.parametrize("mode", ["json_object", "json_schema"])
@pytest.mark.parametrize("issue", ["spread", "count", "lead"])
def test_one_gameplay_repair_preserves_a_shared_shot_and_frozen_stats(monkeypatch, mode, issue):
    from repair_test_helpers import frozen_gameplay_repair

    doc, call = _fixture(count=4, spreadRadians=0.4, targetPolicy="highest_life")
    shot = _shot(doc)
    if issue == "spread":
        shot["params"].update(velocity={"disk": {"maxSpeed": 22.5}}, aim="velocity")
        key, value = "spreadRadians", 0
    elif issue == "count":
        doc["runtimeProgram"]["calls"].append({"id": "pool", "fn": "descendant_limit",
            "target": call["target"], "params": {"maxActive": 2}})
        key, value = "count", 2
    else:
        call["params"]["maxLeadSeconds"] = 0.5
        key, value = "maxLeadSeconds", None  # The existing child aims at the cursor.
    expected = deepcopy(doc)
    replacement = next(row for row in expected["runtimeProgram"]["calls"] if row["id"] == call["id"])
    if value is None:
        del replacement["params"][key]
    else:
        replacement["params"][key] = value
    candidate, foreign = deepcopy(replacement), deepcopy(shot)
    candidate["params"].update(targetPolicy="distance_score", damageMultiplier=4)
    foreign["params"].update(aim="facing", velocity={"speed": 3})
    patch = {"note": "correct only the firing option", "callsUpsert": [candidate, foreign],
             "realizationReplacement": doc["realization"]}
    _, _, final = frozen_gameplay_repair(monkeypatch, doc, patch, mode,
        {"calls": [{"id": call["id"], "paths": ["params." + key]}]}, expected, out_of_scope_response=True)
    assert _targeting(final)["targetPolicy"] == "highest_life"
    assert _targeting(final)["damageMultiplier"] == 1
