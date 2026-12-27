"""Behavior facts survive model projection; dump-only proof data does not travel."""
from suite_paths import TEST_ROOT
import copy

import pytest

from infini_local.pipelines.context.attack_behavior import project_attack_behavior
from infini_local.pipelines.context.attack_tables import unpack_attack_tables
from infini_local.pipelines.context.parents import compact_projectile_profile


def native_reference():
    certificate = {"method": "Terraria.Projectile.NativeAI()", "sourceModuleVersionId": "module", "sourceMethodSha256": "sha"}
    program = {**certificate,
        "observations": [
            {"kind": "state_write", "at": 42, "block": 20, "requiredPredicates": ["b8"],
             "expression": "stfld(Entity.velocity,this,mul(l1@12,-0.0))"},
            {"kind": "clock_or_ai_write", "at": 44, "block": 20, "requiredPredicates": ["b8"],
             "expression": 'opaque["l1@12",l1@12]'},
            {"kind": "collision_call", "at": 50, "block": 21, "requiredPredicates": ["b8"],
             "call": "Utils.Intersects", "receiver": "this", "arguments": {"target": "l1@12", "radius": "-1E-05"}},
        ],
        "dependencies": {
            "l1@12": {"at": 12, "block": 10, "requiredPredicates": ["b8"],
                       "expression": 'alternatives(0,source_block(20,requires=["b8"],value=mul(2,3)))'},
            "addressed_l2": {"scope": "address_alias_unknown", "orderedSourceUses": [
                {"at": 30, "block": 20, "requiredPredicates": ["b8"], "expression": "l1@12"},
                {"at": 31, "block": 20, "requiredPredicates": ["b8"], "expression": "l1@12"}]},
        },
        "predicates": [{"id": "b8", "at": 8, "op": "bge.un.s", "inputs": ["l1@12", "0"], "successors": [20, 21]}],
        "symbols": {"Entity.velocity": "Terraria.Entity.velocity", "Utils.Intersects": "Terraria.Utils.Intersects(System.Single)"},
        "coverage": "connected_source_slice; opaque_fields_calls_and_address_aliases_are_symbolic",
        "unresolved": ["native_hook"],
    }
    return {"source": "read_only_native_attack_source", "version": 1,
            "identityPredicates": {"Projectile.type": 42, "Projectile.aiStyle": 1},
            "sourceMethods": [certificate], "motion": {"programs": [program]},
            "coverage": {"unresolved": ["damage_can_stop_before_visual_lifetime"]},
            "admission": {"ownerHitCheck": False, "ownerHitCheckDistance": 0},
            "future": {"at": 7, "expression": "l1@12", "sourceMethodSha256": "unknown-field"}}


def test_behavior_projection_preserves_connected_branch_and_target_semantics():
    source = native_reference()
    before = copy.deepcopy(source)
    result = unpack_attack_tables(compact_projectile_profile({"attackReference": source})["attackReference"])
    program = result["motion"]["programs"][0]
    assert program == {
        "method": "T.Projectile.NativeAI()",
        "observations": [
            {"kind": "state_write", "step": 4, "block": 20, "requiredPredicates": ["b8"], "expression": "set((this).Entity.velocity,(d0*-0.0))"},
            {"kind": "clock_or_ai_write", "step": 5, "block": 20, "requiredPredicates": ["b8"], "expression": 'opaque["l1@12",d0]'},
            {"kind": "collision_call", "step": 6, "block": 21, "requiredPredicates": ["b8"], "call": "Utils.Intersects", "receiver": "this",
             "arguments": {"target": "d0", "radius": "-1E-05"}},
        ],
        "dependencies": {
            "d0": {"step": 1, "block": 10, "requiredPredicates": ["b8"], "expression": 'alternatives(0,source_block(20,requires=["b8"],value=(2*3)))'},
            "d1": {"scope": "address_alias_unknown", "orderedSourceUses": [
                {"step": 2, "block": 20, "requiredPredicates": ["b8"], "expression": "d0"},
                {"step": 3, "block": 20, "requiredPredicates": ["b8"], "expression": "d0"}]},
        },
        "predicates": [{"id": "b8", "step": 0, "op": "bge.un.s", "inputs": ["d0", "0"], "successors": [20, 21]}],
        "symbols": {"Utils.Intersects": "T.Utils.Intersects(float)"},
        "unresolved": ["native_hook"],
    }
    assert "sourceMethods" not in result
    for key in ("identityPredicates", "coverage", "admission", "future"):
        assert result[key] == source[key]
    assert source == before
    assert project_attack_behavior(result) == result
    result["admission"]["ownerHitCheck"] = True
    assert source == before


@pytest.mark.parametrize("expression", ["unsupported source syntax", "opaque[d0,l1@12]"])
def test_unsupported_syntax_or_local_alias_collision_never_partially_renames(expression):
    source = native_reference()
    source["motion"]["programs"][0]["observations"][0]["expression"] = expression
    program = project_attack_behavior(source)["motion"]["programs"][0]
    assert list(program["dependencies"]) == ["l1@12", "addressed_l2"]
    assert program["observations"][0]["expression"] == expression
    assert program["observations"][2]["arguments"]["target"] == "l1@12"
    assert program["predicates"][0]["inputs"] == ["l1@12", "0"]


def test_late_opaque_operand_keeps_earlier_reads_and_addressed_locals_in_original_namespace():
    source = native_reference()
    predicates = source["motion"]["programs"][0]["predicates"]
    predicates[0]["inputs"].append("future syntax using l1@12")
    before = copy.deepcopy(source)
    profile = compact_projectile_profile({"attackReference": source})
    program = unpack_attack_tables(profile["attackReference"])["motion"]["programs"][0]
    assert program["observations"][0]["expression"] == "set((this).Entity.velocity,(l1@12*-0.0))"
    assert program["observations"][2]["arguments"]["target"] == "l1@12"
    assert [use["expression"] for use in program["dependencies"]["addressed_l2"]["orderedSourceUses"]] == ["l1@12", "l1@12"]
    assert program["predicates"][0]["inputs"] == ["l1@12", "0", "future syntax using l1@12"]
    assert list(program["dependencies"]) == ["l1@12", "addressed_l2"]
    assert source == before


@pytest.mark.parametrize("text, collision", [
    ("d0", True), ("[d1]", True), ("d0.5", True), ("éd0λ", True),
    ("d01", False), ("d2", False), ("d999999", False),
    ("ad0 d0a _d0 d0_", False), ("d١ d０", False), ("d01 d1", True),
])
def test_reserved_dependency_scan_preserves_exact_ascii_boundaries(text, collision):
    source = native_reference()
    source["motion"]["programs"][0]["unresolved"] = [text]
    before = copy.deepcopy(source)
    result = project_attack_behavior(source)["motion"]["programs"][0]
    assert list(result["dependencies"]) == (["l1@12", "addressed_l2"] if collision else ["d0", "d1"])
    assert source == before


def test_empty_dependency_set_does_not_scan_program_text(monkeypatch):
    from infini_local.pipelines.context import attack_behavior
    source = {"method": "M", "observations": [], "dependencies": {}, "predicates": [], "symbols": {}}
    before = copy.deepcopy(source)

    def no_scan(*args, **kwargs):
        raise AssertionError("No reserved names require a text scan")

    monkeypatch.setattr(attack_behavior.re, "finditer", no_scan)
    result = attack_behavior._program(source)
    assert result == before and source == before


@pytest.mark.parametrize("extra", [{"source": "future_source"}, {"version": True}, {"version": 2}, {"behaviorView": {"future": True}}])
def test_unknown_contract_is_literal_detached(extra):
    source = native_reference() | extra
    result = project_attack_behavior(source)
    assert result == source
    assert result is not source


def test_real_native_capture_keeps_attack_geometry_timing_targets_and_draw():
    import json
    from pathlib import Path
    from infini_local.pipelines.context.attack_expressions import compact_attack_expressions
    from infini_local.pipelines.context.attack_tables import pack_attack_tables
    parent = json.loads((TEST_ROOT / "fixtures" / "native_excalibur_parent_capture.json").read_text())
    snapshot = copy.deepcopy(parent)
    raw = parent["directProjectileRaw"]
    compact = compact_projectile_profile(raw)
    view = unpack_attack_tables(compact["attackReference"])
    motion = view["motion"]["programs"][0]
    raw_motion = raw["attackReference"]["motion"]["programs"][0]
    assert len(raw_motion["observations"]) == 9
    assert len(motion["observations"]) == 6
    assert len(motion["dependencies"]) == 5
    assert motion["identitySelection"]["forCapturedIdentity"] is True
    assert view["identityPredicates"] == {"Projectile.type": 982, "Projectile.aiStyle": 190}
    assert motion["observations"][3]["expression"] == "set((this).Projectile.scale,(1+(d2*0.6)))"
    assert "d5" not in motion["dependencies"] and "d6" not in motion["dependencies"]
    assert motion["observations"][0]["expression"] == "writeFloat((this).Projectile.localAI,0,(readFloat((this).Projectile.localAI,0)+1))"
    assert [predicate["id"] for predicate in motion["predicates"]] == ["b2504"]
    assert motion["dependencies"]["d2"]["expression"] == "(f32_at((this).Projectile.localAI,0)/f32_at((this).Projectile.ai,1))"
    assert motion["observations"][-2]["expression"] == "set((this).Projectile.scale,((this).Projectile.scale*f32_at((this).Projectile.ai,2)))"
    assert motion["observations"][-1]["call"] == "Projectile.Kill"
    assert motion["observations"][-1]["requiredPredicates"] == ["b2504"]
    assert motion["predicates"][-1]["inputs"] == ["f32_at((this).Projectile.localAI,0)", "f32_at((this).Projectile.ai,1)"]
    collision = view["collision"]
    assert collision["dependencies"]["d0"]["expression"] == "(94*(this).Projectile.scale)"
    assert collision["dependencies"]["d3"]["expression"] == "0.7853982"
    cone_calls = [row for row in collision["observations"] if row.get("call") == "Utils.IntersectsConeSlowMoreAccurate"]
    assert [row["arguments"]["targetRect"] for row in cone_calls] == ["targetRect", "targetRect"]
    assert [row["arguments"]["coneRotation"] for row in cone_calls] == ["d1", "d5"]
    assert [row["requiredPredicates"] for row in cone_calls] == [["b407"], ["b407", "b478", "b543"]]
    assert len(collision["predicateSources"]) == 2
    assert len([row for row in view["draw"]["programs"][0]["layers"] if row["kind"] == "sprite"]) == 7
    for field in ("penetrate", "maxPenetrate", "usesLocalNPCImmunity", "localNPCHitCooldown", "usesIDStaticNPCImmunity", "idStaticNPCHitCooldown", "stopsDealingDamageAfterPenetrateHits"):
        assert compact[field] == raw[field]
    # This is a real captured regression, not an asserted universal size budget.
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    previous = pack_attack_tables(compact_attack_expressions(raw["attackReference"]))
    assert len(dump(compact["attackReference"])) < len(dump(previous))
    assert "sourceMethodSha256" not in dump(view)
    assert "sourceModuleVersionId" not in dump(view)
    assert "PublicKeyToken=" not in dump(view)
    assert parent == snapshot


def test_future_program_fields_cannot_acquire_dangling_renamed_local_references():
    source = native_reference()
    source["motion"]["programs"][0]["futureConsumer"] = {"expression": "l1@12"}
    program = project_attack_behavior(source)["motion"]["programs"][0]
    assert program["futureConsumer"] == {"expression": "l1@12"}
    assert "l1@12" in program["dependencies"]
    assert program["observations"][2]["arguments"]["target"] == "l1@12"


def test_step_ordinals_preserve_cross_list_order_same_offset_and_future_collision():
    source = native_reference()
    program = source["motion"]["programs"][0]
    program["dependencies"]["l1@12"]["at"] = 42
    view = project_attack_behavior(source)["motion"]["programs"][0]
    assert view["dependencies"]["d0"]["step"] == view["observations"][0]["step"]
    assert view["predicates"][0]["step"] < view["dependencies"]["d1"]["orderedSourceUses"][0]["step"] < view["observations"][0]["step"]
    program["observations"][0]["step"] = "future-owned"
    view = project_attack_behavior(source)["motion"]["programs"][0]
    assert view["observations"][0]["step"] == "future-owned"
    assert view["observations"][0]["at"] == 42
    assert view["predicates"][0]["at"] == 8


@pytest.mark.parametrize("uses", [None, 7, "future-format", [None], [{"nextOffset": 42}]])
def test_malformed_or_future_addressed_use_schema_is_literal_not_a_projection_crash(uses):
    source = native_reference()
    original = source["motion"]["programs"][0]
    original["dependencies"]["addressed_l2"]["orderedSourceUses"] = uses
    before = copy.deepcopy(source)
    result = unpack_attack_tables(compact_projectile_profile({"attackReference": source})["attackReference"])
    program = result["motion"]["programs"][0]
    assert program["dependencies"]["addressed_l2"]["orderedSourceUses"] == uses
    assert program["observations"][0]["at"] == 42
    assert program["predicates"][0]["at"] == 8
    assert list(program["dependencies"]) == ["l1@12", "addressed_l2"]
    assert "step" not in program["observations"][0]
    assert source == before


def test_future_offset_reference_preserves_all_original_offset_targets():
    source = native_reference()
    source["motion"]["programs"][0]["futureConsumer"] = {"nextOffset": 42}
    program = project_attack_behavior(source)["motion"]["programs"][0]
    assert program["futureConsumer"] == {"nextOffset": 42}
    assert program["observations"][0]["at"] == 42
    assert program["predicates"][0]["at"] == 8
    assert "step" not in program["observations"][0]


def identity_selection_reference():
    source = native_reference()
    program = source["motion"]["programs"][0]
    selected = copy.deepcopy(program)
    selected["observations"] = selected["observations"][1:]
    selected["identitySelection"] = {
        "source": "certified_receiver_identity_cfg", "version": 1,
        "identityPredicates": copy.deepcopy(source["identityPredicates"]),
        "scope": "Only certified receiver identity branches selected; live state remains symbolic.",
        "selectedEdges": [{"at": 8, "block": 0, "op": "beq.s", "successor": 20}],
    }
    program["identitySelected"] = selected
    return source


@pytest.mark.parametrize("original, selected", [
    (0x06000001, float(0x06000001)), (None, None), (True, True),
    (0x106000001, 0x106000001), (0x06000000, 0x06000000),
])
def test_invalid_method_tokens_preserve_full_behavior_graph(original, selected):
    reference = identity_selection_reference()
    graph = reference["motion"]["programs"][0]
    graph["metadataToken"] = original
    graph["identitySelected"]["metadataToken"] = selected
    assert project_attack_behavior(reference) == reference


def identity_refusal_diagnostics():
    return {"blockedIdentityReads": [{"branchAt": 36, "readAt": 29, "field": "Projectile.type",
        "hazardAt": 25, "hazardOp": "call", "hazardMember": "Terraria.Projectile.Kill()",
        "hazardReason": "actor_passing_call_uncertified"}], "blockedIdentityReadsOmitted": 0}


def test_identity_refusal_diagnostics_preserve_selected_model_graph_and_remain_raw_only():
    source = identity_selection_reference()
    expected = project_attack_behavior(source)
    receipt = source["motion"]["programs"][0]["identitySelected"]["identitySelection"]
    receipt.update(identity_refusal_diagnostics())
    before = copy.deepcopy(source)
    assert project_attack_behavior(source) == expected
    assert source == before


@pytest.mark.parametrize("mutation", [
    "missing_count",
    "missing_reads",
    "bool_count",
    "negative_count",
    "too_many",
    "unknown_field",
    "bad_offset",
    "bad_field",
    "unhashable_field",
    "bad_reason",
    "empty_member",
])
def test_unrecognized_identity_refusal_diagnostics_preserve_complete_raw_source(mutation):
    source = identity_selection_reference()
    receipt = source["motion"]["programs"][0]["identitySelected"]["identitySelection"]
    receipt.update(identity_refusal_diagnostics())
    row = receipt["blockedIdentityReads"][0]
    if mutation == "missing_count":
        receipt.pop("blockedIdentityReadsOmitted")
    elif mutation == "missing_reads":
        receipt.pop("blockedIdentityReads")
    elif mutation == "bool_count":
        receipt["blockedIdentityReadsOmitted"] = True
    elif mutation == "negative_count":
        receipt["blockedIdentityReadsOmitted"] = -1
    elif mutation == "too_many":
        receipt["blockedIdentityReads"] *= 33
    elif mutation == "unknown_field":
        row["future"] = "unknown"
    elif mutation == "bad_offset":
        row["hazardAt"] = True
    elif mutation == "bad_field":
        row["field"] = "Projectile.damage"
    elif mutation == "unhashable_field":
        row["field"] = []
    elif mutation == "bad_reason":
        row["hazardReason"] = "future_reason"
    elif mutation == "unhashable_reason":
        row["hazardReason"] = {}
    else:
        row["hazardMember"] = ""
    assert project_attack_behavior(source) == source


def test_certified_same_identity_selection_supplies_behavior_not_the_full_other_identity_graph():
    source = identity_selection_reference()
    before = copy.deepcopy(source)
    result = project_attack_behavior(source)
    program = result["motion"]["programs"][0]
    assert len(program["observations"]) == 2
    assert [row["kind"] for row in program["observations"]] == ["clock_or_ai_write", "collision_call"]
    assert program["observations"][1]["arguments"]["target"] == "d0"
    assert program["predicates"][0]["successors"] == [20, 21]
    assert set(program["identitySelection"]) == {"forCapturedIdentity", "scope"}
    assert program["identitySelection"]["forCapturedIdentity"] is True
    assert result["identityPredicates"] == source["identityPredicates"]
    assert "identitySelected" not in program
    assert source == before
    assert len(source["motion"]["programs"][0]["observations"]) == 3


@pytest.mark.parametrize("mutation", ["method", "certificate", "identity", "bool_identity", "empty_op", "conflicting_successors",
                                     "version", "future_receipt", "future_program", "future_row", "original_future_row", "bad_uses"])
def test_unrecognized_or_mismatched_identity_selection_preserves_the_complete_raw_source(mutation):
    source = identity_selection_reference()
    selected = source["motion"]["programs"][0]["identitySelected"]
    receipt = selected["identitySelection"]
    if mutation == "method":
        selected["method"] = "Terraria.OtherMethod"
    elif mutation == "certificate":
        selected["sourceMethodSha256"] = "other-binary"
    elif mutation == "identity":
        receipt["identityPredicates"]["Projectile.type"] = 43
    elif mutation == "bool_identity":
        receipt["identityPredicates"]["Projectile.aiStyle"] = True
    elif mutation == "empty_op":
        receipt["selectedEdges"][0]["op"] = ""
    elif mutation == "conflicting_successors":
        edges = receipt["selectedEdges"]
        edges.append({**edges[0], "successor": 21})
    elif mutation == "version":
        receipt["version"] = True
    elif mutation == "future_receipt":
        receipt["future"] = "unknown"
    elif mutation == "future_program":
        selected["future"] = "unknown"
    elif mutation == "future_row":
        selected["observations"][0]["nextOffset"] = 42
    elif mutation == "original_future_row":
        source["motion"]["programs"][0]["observations"][0]["futureMechanic"] = "literal"
    else:
        selected["dependencies"]["addressed_l2"]["orderedSourceUses"] = None
    before = copy.deepcopy(source)
    assert project_attack_behavior(source) == before
    assert source == before


@pytest.mark.parametrize("certified", [True, False])
def test_native_color_display_preserves_typed_rgba_operation_and_grouping(certified):
    source = native_reference()
    program = source["motion"]["programs"][0]
    program["observations"][0]["expression"] = "Color.op_Multiply[Color.op_Multiply[Color.get_White[],0.4],l1@12]"
    owner = "Microsoft.Xna.Framework.Color" if certified else "Other.Color"
    program["symbols"].update({"Color.op_Multiply": f"{owner}.op_Multiply({owner},System.Single)",
                               "Color.get_White": f"{owner}.get_White()"})
    result = project_attack_behavior(source)["motion"]["programs"][0]
    expected = "((rgba.white*0.4)*d0)" if certified else "Color.mul[Color.mul[Color.get_White[],0.4],d0]"
    assert result["observations"][0]["expression"] == expected
    assert result["dependencies"]["d0"]["expression"] == 'alternatives(0,source_block(20,requires=["b8"],value=(2*3)))'
    assert result["observations"][0]["block"] == 20
    assert result["observations"][0]["requiredPredicates"] == ["b8"]
    assert program["observations"][0]["expression"] == "Color.op_Multiply[Color.op_Multiply[Color.get_White[],0.4],l1@12]"


def test_color_display_does_not_rewrite_quoted_literals_or_unknown_metadata():
    source = native_reference()
    program = source["motion"]["programs"][0]
    program["symbols"]["Color.get_White"] = "Microsoft.Xna.Framework.Color.get_White()"
    program["observations"][0]["expression"] = 'opaque["Color.get_White[]",Color.get_White[]]'
    result = project_attack_behavior(source)["motion"]["programs"][0]
    assert result["observations"][0]["expression"] == 'opaque["Color.get_White[]",rgba.white]'
    program["futureColor"] = {"expression": "Color.get_White[]"}
    result = project_attack_behavior(source)["motion"]["programs"][0]
    assert result["futureColor"] == {"expression": "Color.get_White[]"}
    assert result["observations"][0]["expression"] == 'opaque["Color.get_White[]",Color.get_White[]]'


def full_method_failure_with_selected_source():
    source = identity_selection_reference()
    original = source["motion"]["programs"][0]
    source["motion"]["programs"][0] = {
        **{key: copy.deepcopy(original[key]) for key in ("method", "sourceModuleVersionId", "sourceMethodSha256", "identitySelected")},
        "coverage": "unknown", "unresolved": "connected_source_expression_bound",
    }
    return source


def test_verified_identity_slice_survives_explicit_unavailable_full_method_without_fabricating_raw():
    source = full_method_failure_with_selected_source()
    before = copy.deepcopy(source)
    program = project_attack_behavior(source)["motion"]["programs"][0]
    assert len(program["observations"]) == 2
    assert program["observations"][1]["arguments"]["target"] == "d0"
    assert program["identitySelection"]["fullMethodCapture"] == {
        "coverage": "unknown", "unresolved": "connected_source_expression_bound"}
    assert "observations" not in source["motion"]["programs"][0]
    assert source == before


@pytest.mark.parametrize("mutation", ["module", "method", "identity", "unknown_field", "bad_reason", "wrong_coverage"])
def test_unavailable_full_method_never_weakens_selected_source_admission(mutation):
    source = full_method_failure_with_selected_source()
    original = source["motion"]["programs"][0]
    if mutation == "module":
        original["identitySelected"]["sourceModuleVersionId"] = "other-module"
    elif mutation == "method":
        original["identitySelected"]["method"] = "Other.Method"
    elif mutation == "identity":
        original["identitySelected"]["identitySelection"]["identityPredicates"]["Projectile.type"] = 43
    elif mutation == "unknown_field":
        original["futureSourceFact"] = "must not disappear"
    elif mutation == "bad_reason":
        original["unresolved"] = ["future-format"]
    else:
        original["coverage"] = "future-partial"
    before = copy.deepcopy(source)
    assert project_attack_behavior(source) == before
    assert source == before


def test_literal_bindings_inline_without_moving_live_or_guarded_reads():
    source = native_reference()
    program = source['motion']['programs'][0]
    program['dependencies'] = {
        'constant': {'expression': '-0.0', 'at': 1, 'block': 0, 'requiredPredicates': []},
        'guarded': {'expression': '2', 'at': 2, 'block': 0, 'requiredPredicates': ['b8']},
        'live': {'expression': 'ldfld(Projectile.scale,this)', 'at': 3, 'block': 0, 'requiredPredicates': []},
    }
    program['observations'] = [{'kind': 'state_write', 'at': 4, 'block': 0, 'requiredPredicates': [],
                                'expression': 'stfld(Projectile.scale,this,add(constant,mul(guarded,live)))'}]
    program['predicates'] = []
    result = project_attack_behavior(source)['motion']['programs'][0]
    assert list(result['dependencies']) == ['d1', 'd2']
    assert result['observations'][0]['expression'] == 'set((this).Projectile.scale,(-0.0+(d1*d2)))'
    assert result['observations'][0]['step'] == 3
    assert result['dependencies']['d1']['requiredPredicates'] == ['b8']
    assert result['dependencies']['d2']['expression'] == '(this).Projectile.scale'


@pytest.mark.parametrize('element_type', ['System.Double', 'System.Int32', 'unknown'])
def test_address_load_store_never_guesses_unknown_pointee(element_type):
    source = native_reference()
    program = source['motion']['programs'][0]
    expression = f'stind.r4(ldelema(ldfld(Projectile.ai,this),0;"{element_type}"),1)'
    program['observations'][0]['expression'] = expression
    result = project_attack_behavior(source)['motion']['programs'][0]
    assert 'stind.r4(ldelema(' in result['observations'][0]['expression']
    assert 'writeFloat' not in result['observations'][0]['expression']


def test_ordered_context_preserves_steps_guards_snapshots_and_unknown_programs():
    from infini_local.pipelines.context.attack_behavior import ordered_attack_context
    source = native_reference()
    program = source['motion']['programs'][0]
    del program['dependencies']['addressed_l2']
    projected = project_attack_behavior(source)
    original = copy.deepcopy(projected)
    ordered = ordered_attack_context(projected)['motion']['programs'][0]
    assert not {'observations', 'dependencies', 'predicates'} & ordered.keys()
    assert [row['step'] for row in ordered['operations']] == sorted(row['step'] for row in ordered['operations'])
    bound = next(row for row in ordered['operations'] if 'bind' in row)
    assert bound['expression'] == original['motion']['programs'][0]['dependencies']['d0']['expression']
    assert bound['requiredPredicates'] == ['b8']
    branch = next(row for row in ordered['operations'] if 'successors' in row)
    assert branch['successors'] == [20, 21] and branch['op'] == 'bge.un.s'
    assert branch['inputs'] == [bound['bind'], '0']
    assert projected == original
    # Addressed mutations cannot silently become immutable scalar snapshots.
    addressed = project_attack_behavior(native_reference())
    source = addressed['motion']['programs'][0]
    listed = ordered_attack_context(addressed)['motion']['programs'][0]
    alias = next(iter(listed['addressedLocals']))
    assert listed['addressedLocals'][alias] == {'scope': 'address_alias_unknown'}
    uses = [row for row in listed['operations'] if alias in row.get('localUses', [])]
    assert [row['step'] for row in uses] == [row['step'] for row in source['dependencies']['d1']['orderedSourceUses']]
    assert all('bind' not in row for row in uses)
    assert listed['blockGuards']['20'] == ['b8']


@pytest.mark.parametrize('literal', ['-2.5', '-1E-05', '3e+07'])
def test_inlined_numeric_lexemes_keep_subtraction_multiplication_grouping(literal):
    source = native_reference()
    program = source['motion']['programs'][0]
    program['dependencies'] = {'literal': {'expression': literal, 'at': 1, 'block': 0, 'requiredPredicates': []}}
    program['observations'] = [{'kind': 'state_write', 'at': 2, 'block': 0, 'requiredPredicates': [],
                                'expression': 'stfld(Projectile.scale,this,sub(3,mul(literal,4)))'}]
    program['predicates'] = []
    result = project_attack_behavior(source)['motion']['programs'][0]
    assert result['dependencies'] == {}
    assert result['observations'][0]['expression'] == f'set((this).Projectile.scale,(3-({literal}*4)))'


def test_ordered_context_future_consumer_and_semantic_name_collision_stay_literal():
    from infini_local.pipelines.context.attack_behavior import ordered_attack_context
    source = native_reference()
    del source['motion']['programs'][0]['dependencies']['addressed_l2']
    projected = project_attack_behavior(source)
    program = projected['motion']['programs'][0]
    program['futureConsumer'] = {'expression': 'd0'}
    assert ordered_attack_context(projected) == projected
    del program['futureConsumer']
    program['symbols']['v0'] = 'opaque.original.symbol'
    listed = ordered_attack_context(projected)['motion']['programs'][0]
    binding = next(row['bind'] for row in listed['operations'] if 'bind' in row)
    assert binding != 'v0'
    assert listed['symbols']['v0'] == 'opaque.original.symbol'


@pytest.mark.parametrize('op,successors', [('switch', [20, 20, 21, 22]), ('future_branch', [20, 21]), ('beq', [20])])
def test_ordered_context_does_not_reinterpret_switch_or_unknown_edge_shape(op, successors):
    from infini_local.pipelines.context.attack_behavior import ordered_attack_context
    source = native_reference()
    del source['motion']['programs'][0]['dependencies']['addressed_l2']
    projected = project_attack_behavior(source)
    predicate = projected['motion']['programs'][0]['predicates'][0]
    predicate['op'], predicate['successors'] = op, successors
    assert ordered_attack_context(projected) == projected


def prior_static_access_diagnostics():
    return {"priorStaticAccesses": [{"beforeCallAt": 25, "type": "Terraria.Main", "fieldReadOffsets": [12, 18],
        "omittedFieldReadCount": 0,
        "scope": "prior_static_access_on_every_entry_to_call_path; no_new_initializer_invocation; earlier_hidden_global_effects_not_modeled"}],
        "priorStaticAccessesOmitted": 0}


def test_prior_static_access_diagnostics_preserve_selected_behavior_and_raw_receipt():
    source = identity_selection_reference()
    expected = project_attack_behavior(source)
    receipt = source["motion"]["programs"][0]["identitySelected"]["identitySelection"]
    receipt.update(identity_refusal_diagnostics())
    receipt.update(prior_static_access_diagnostics())
    before = copy.deepcopy(source)
    assert project_attack_behavior(source) == expected
    assert source == before


@pytest.mark.parametrize("mutation", ["missing_count", "bool_count", "too_many", "empty", "bad_offset", "bad_reads", "bad_scope", "future"])
def test_unrecognized_prior_static_access_diagnostics_preserve_raw_source(mutation):
    source = identity_selection_reference()
    receipt = source["motion"]["programs"][0]["identitySelected"]["identitySelection"]
    receipt.update(identity_refusal_diagnostics())
    receipt.update(prior_static_access_diagnostics())
    row = receipt["priorStaticAccesses"][0]
    if mutation == "missing_count":
        receipt.pop("priorStaticAccessesOmitted")
    elif mutation == "bool_count":
        receipt["priorStaticAccessesOmitted"] = True
    elif mutation == "too_many":
        receipt["priorStaticAccesses"] *= 17
    elif mutation == "empty":
        row["fieldReadOffsets"] = []
    elif mutation == "bad_offset":
        row["beforeCallAt"] = True
    elif mutation == "bad_reads":
        row["fieldReadOffsets"] = [True]
    elif mutation == "bad_scope":
        row["scope"] = "initializer_completed"
    else:
        row["future"] = "unknown"
    assert project_attack_behavior(source) == source
