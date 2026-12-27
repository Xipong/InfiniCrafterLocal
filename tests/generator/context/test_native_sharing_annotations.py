"""Repetitive diagnostics on distinct native records, not blanket interning."""
from __future__ import annotations

import copy
import json

import pytest

from infini_local.pipelines.context.parent_stage import parent_context_for_stage, share_exact_native_parent_facts
from tests.generator.context.native_sharing_oracle import expanded_native_parents


def _wire(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def test_repeated_scope_warnings_and_digest_are_written_once_but_keep_their_owners():
    scope = "sourceDefinition describes direct stores only; aliases may change the value at this read"
    gap = "source_slice_entry_and_external_CFG_targets_unresolved"
    digest = "f5" * 32
    records = [{
        "id": i, "scope": scope, "unresolved": [gap], "sha256": digest,
        "requiredPredicates": [f"b{i}", "b0"], "code": f"if (state == {i}) Run();",
    } for i in range(12)]
    records.extend([{"id": 13, "scope": scope + "!", "unresolved": [gap, gap]},
                    {"id": 14, "unresolved": ["future", gap], "sha256": digest[:-1] + "0"}])
    parents = {"A": {"packet": {"raw": {"records": records}}}}
    before = copy.deepcopy(parents)
    result = share_exact_native_parent_facts(parents)
    encoded = _wire(result)
    assert len(encoded) < len(_wire({"parents": parents}))
    assert encoded.count(_wire(scope)) == encoded.count(_wire(digest)) == 1
    assert encoded.count(_wire(gap)) == 4  # shared singleton, double and ordered future pair
    assert expanded_native_parents(json.loads(encoded)) == before == parents
    assert _wire(share_exact_native_parent_facts(parents)) == encoded


@pytest.mark.parametrize("field", ["code", "method", "coverage", "sourcePath", "entryCondition", "futureField"])
def test_short_source_values_remain_inline_even_when_the_same_text_is_a_shared_diagnostic(field):
    text = "symbolic_entry_value; reaching_definitions_and_current_value_not_captured"
    rows = [{"id": n, field: text} for n in range(4)]
    rows += [{"id": n, "scope": text} for n in range(4, 8)]
    parents = {"A": {"packet": {"raw": {"rows": rows}}}}
    result = share_exact_native_parent_facts(parents)
    assert result["parents"]["A"]["packet"]["raw"]["rows"][:4] == rows[:4]
    assert expanded_native_parents(result) == parents


@pytest.mark.parametrize("stage", ["author", "visual", "vfx"])
def test_reused_input_packet_is_projected_once_per_owner_without_mutating_siblings(stage):
    raw = {"item": {"lifeRegen": 2}, "openWorld": {"unknowns": ["keep"]}}
    parent = {"packet": {"raw": raw, "metadata": {"source": raw}}, "notes": ["keep"]}
    before = copy.deepcopy(parent)
    context = parent_context_for_stage([parent, parent], stage=stage)
    a, b = context["parents"]
    assert a == b
    assert a["packet"]["raw"]["item"]["lifeRegen"] == {"value": 1, "units": "HP/s"}
    a["notes"].clear()
    a["packet"]["metadata"]["source"]["openWorld"]["unknowns"].clear()
    assert b["notes"] == ["keep"]
    assert b["packet"]["metadata"]["source"] == before["packet"]["raw"]
    assert parent == before
