"""Visual gets the physical connections between accepted entities, including on scoped art repairs."""

from copy import deepcopy

import pytest

from infini_local.core import llm_config
from infini_local.core.runtime_authoring.compiler import compile_runtime_program
from infini_local.core.runtime_authoring.wire_validator import validate_runtime_wire
from infini_local.pipelines.visual import contract, stage
from infini_local.qa.capability_witnesses import build_capability_witness
from prompt_packet_helpers import request_dossier
from tests.generator.authoring.test_low_level_three_stage_pipeline import _visual_kit, wire_transport


def _source():
    doc = build_capability_witness("target_and_fire")
    calls = doc["runtimeProgram"]["calls"]
    shot = next(c for c in calls if c["id"] == "shot_spawn")
    shot["params"]["aim"] = "velocity"
    control = next(c for c in calls if c["fn"] == "target_and_fire")
    control["params"].update(count=4, spreadRadians=.6, intervalSeconds=2, targetPolicy="boss_first", maxLeadSeconds=.375)
    for fn in ("spawn_on_event", "spawn_at_hit", "emit_to_targets_on_event", "damage_nearby_on_event"):
        other = build_capability_witness(fn)
        row = next(c for c in other["runtimeProgram"]["calls"] if c["fn"] == fn)
        row.update(id="other_" + fn, target=control["target"])
        if "entity" in row["params"]:
            row["params"]["entity"] = control["params"]["shotEntity"]
        if fn == "spawn_on_event":
            row["params"].update(count=3, spreadRadians=.4, delay=.5, when={"everySeconds": 1})
            calls.append(dict(row, id="item_uses_shot", target="item",
                              params=dict(row["params"], when={"on": "on_use", "useInput": "primary_use"})))
        calls.append(row)
    return doc


def _packets(wire_transport, data, field):
    responses, sent = wire_transport
    kit = _visual_kit(data)
    broken = deepcopy(kit)
    broken["item"].pop(field)
    responses.extend([broken, {"schema": contract.VISUAL_REPAIR_PATCH_SCHEMA,
                              "itemPatch": {field: kit["item"][field]}, "note": "one missing leaf"}])
    frozen = deepcopy(data)
    result = stage.apply_visual_director(data, {}, {})
    assert result["visualKit"] == kit
    assert data["runtimeProgram"] == frozen["runtimeProgram"]
    assert result["runtimeContract"] == frozen["runtimeContract"]
    assert len(sent) == 2 and not responses
    director, repair = map(request_dossier, sent)
    assert repair["repairScope"]["fieldPermissions"]["itemPaths"] == [field]
    return director, repair


@pytest.mark.parametrize("mode", ["json_object", "json_schema"])
def test_visual_director_and_design_repair_see_exact_launch_sources(wire_transport, monkeypatch, mode):
    monkeypatch.setattr(llm_config, "LLM_RESPONSE_FORMAT_MODE", mode)
    data = compile_runtime_program(_source())
    assert validate_runtime_wire(data)["ok"]
    runtime = data["runtimeProgram"]
    director, repair = _packets(wire_transport, data, "prompt")
    rows = director["runtimeEntities"]
    assert rows == repair["runtimeEntitiesReadOnly"]
    item, source, child = rows
    # The same projectile can be fired by the item, a turret and several ordered
    # actions. Its own spawn defaults describe none of those batches.
    accepted = runtime["entities"][1]
    assert source["targeting"] == {k: v for k, v in accepted["targeting"].items()
                                   if k not in {"damageMultiplier", "damageBasis", "knockbackBasis"}}
    assert child["spawn"]["count"] == 1
    assert "spawnEventsReadOnly" not in child and "targeting" not in child
    assert "targeting" not in item
    assert item["spawnEventsReadOnly"] == [{
        "id": "item_uses_shot", "event": "on_use", "useInput": "primary_use", "action": "spawn_entity_on_event",
        "entityId": child["id"], "count": 3, "delayTicks": 30, "spreadRadians": .4,
    }]
    links = source["spawnEventsReadOnly"]
    filtered = [event for event in accepted["events"] if "entityId" in event]
    assert links == [{k: v for k, v in event.items()
                      if k not in {"actionCode", "damageMultiplier", "damageBasis", "knockbackBasis"}}
                     for event in filtered]
    assert all(link["event"] in source["events"] for link in links)
    assert links[0]["stepCount"] == 2
    assert links[1]["hitTargetSpawn"]["clearancePx"] == 10
    assert links[2]["periodTicks"] == 60
    assert director["acceptedPresentationMechanicsReadOnly"]["bindings"] == runtime["bindings"]
    assert "acceptedPresentationMechanicsReadOnly" not in repair
    assert repair["itemLaunchBindingsReadOnly"] == [{
        "id": "witness_binding", "input": "primary_use",
        "usePolicy": {"action": {"kind": "spawn_entity", "targetId": source["id"]}},
    }]


@pytest.mark.parametrize("when,secondary", [
    ("on_use", True), ({"on": "on_use", "useInput": "both"}, True),
    ({"on": "on_use", "useInput": "primary_use"}, False),
    ("on_hit", True), ("on_crit", True), (None, False),
])
def test_design_repair_preserves_item_event_inputs_without_unrelated_bindings(wire_transport, when, secondary):
    doc = _source()
    runtime = doc["runtimeProgram"]
    action = next(c for c in runtime["calls"] if c["id"] == "item_uses_shot")
    if when is None:
        runtime["calls"].remove(action)
    else:
        action["params"]["when"] = when
    next(c for c in runtime["calls"] if c["fn"] == "item_use")["params"]["disableMeleeHitbox"] = False
    runtime["bindings"].append({"id": "secondary", "input": "alternate_use",
                                "action": {"kind": "use_item_body"}, "stackCost": 0, "contactDamage": True})
    data = compile_runtime_program(doc)
    assert validate_runtime_wire(data)["ok"]
    director, repair = _packets(wire_transport, data, "prompt")
    assert "acceptedPresentationMechanicsReadOnly" not in repair
    assert "itemLaunchBindingsReadOnly" not in director
    direct = {"id": "witness_binding", "input": "primary_use",
              "usePolicy": {"action": {"kind": "spawn_entity", "targetId": "witness_entity"}}}
    indirect = {"id": "secondary", "input": "alternate_use",
                "usePolicy": {"action": {"kind": "use_item_body", "targetId": "item"}}}
    if when in ("on_hit", "on_crit"):
        direct["usePolicy"]["contactDamage"] = False
        indirect["usePolicy"]["contactDamage"] = True
    assert repair["itemLaunchBindingsReadOnly"] == ([indirect, direct] if secondary else [direct])


def test_design_repair_keeps_cast_trigger_without_copying_fishing_payload(wire_transport):
    doc = _source()
    runtime = doc["runtimeProgram"]
    next(c for c in runtime["calls"] if c["id"] == "item_uses_shot")["params"]["when"] = "on_use"
    runtime["bindings"].append({"id": "cast", "input": "alternate_use",
                                "action": {"kind": "native_fishing", "fishing": {"power": 30, "castSpeed": 60}}})
    data = compile_runtime_program(doc)
    assert validate_runtime_wire(data)["ok"]
    director, repair = _packets(wire_transport, data, "silhouette")
    cast, direct = director["acceptedPresentationMechanicsReadOnly"]["bindings"]
    assert cast["usePolicy"]["action"]["fishing"] == {"power": 30, "castSpeedPxPerTick": 16}
    assert repair["itemLaunchBindingsReadOnly"] == [
        {"id": "cast", "input": "alternate_use", "usePolicy": {"action": {"kind": "native_fishing", "targetId": "item"}}},
        {"id": direct["id"], "input": direct["input"], "usePolicy": {"action": direct["usePolicy"]["action"]}},
    ]


def test_no_extra_launch_context_for_unrelated_events_or_technical_repair(wire_transport):
    data = compile_runtime_program(_source())
    director, repair = _packets(wire_transport, data, "inventoryScale")
    assert "itemLaunchBindingsReadOnly" not in repair
    assert all("targeting" not in row and "spawnEventsReadOnly" not in row
               for row in repair["runtimeEntitiesReadOnly"])
    stripped = [{k: v for k, v in row.items() if k not in {"targeting", "spawnEventsReadOnly"}}
                for row in director["runtimeEntities"]]
    assert repair["runtimeEntitiesReadOnly"] == stripped
    assert repair["acceptedPresentationMechanicsReadOnly"] == director["acceptedPresentationMechanicsReadOnly"]
