"""Offline image framing at real compile -> Visual -> image/retry boundaries.

Only the external image response is synthetic; builders, selection, Pillow
processing, validation, retry compaction and publication remain production code.
These tests establish prospective prompt transport, not semantic art acceptance.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from PIL import Image

from infini_local.core import llm_config
from infini_local.core.runtime_authoring.compiler import compile_runtime_program
from infini_local.core.images import config
from infini_local.pipelines.images import backends as backend
from infini_local.pipelines.images import postprocess as post
import infini_local.pipelines.images.retry as post_retry
import infini_local.pipelines.images.validation as post_validation
import infini_local.pipelines.visual.contract as visual_contract
import infini_local.pipelines.visual.stage as visual_stage
from infini_local.pipelines.images import stage as generation
from infini_local.pipelines.images.prompts import image_final_frame_prompt_clause, image_generation_prompt_suffix
from infini_local.qa.runtime_program_fixtures import build_runtime_fixture


def _accepted_visual_data(*, long_art: bool = False, curve_mirror: bool | None = None, visual_curve: bool = False) -> dict:
    author = build_runtime_fixture("workbench_blade")
    for call in author["runtimeProgram"]["calls"]:
        if call["fn"] == "item_stats":
            call["params"]["scale"] = 1.25
        if call["fn"] == "projectile_hitbox":
            call["params"]["drawScale"] = 1.75 if call["target"] == "nail" else 1.5
    if curve_mirror is not None:
        for target in ("workbench_blade", "nail"):
            author["runtimeProgram"]["calls"].append({"id": "curve_" + target, "fn": "hitbox_curve", "target": target,
                "params": {"startScale": .25, "endScale": 8, 'startDelay': (5) / 60, 'duration': (60) / 60, "curve": "exponential", "mirrorToSprite": curve_mirror}})
    if visual_curve:
        for target in ("workbench_blade", "nail"):
            author["runtimeProgram"]["calls"].append({"id": "visual_curve_" + target, "fn": "sprite_scale_curve", "target": target,
                "params": {"startScale": 8, "endScale": .25, 'startDelay': (7) / 60, 'duration': (30) / 60, "curve": "linear"}})
    data = compile_runtime_program(author)
    item_id = data["runtimeProgram"]["itemEntityId"]
    item_art = "Four short blades around a red glass vial, copper handle and oak brace."
    nail_art = "One wooden arrow, continuous shaft, one steel tip and two feather vanes."
    if long_art:
        item_art = (item_art + " copper engraving" * 130)[:1400]
        nail_art = (nail_art + " oak grain" * 180)[:1400]
    item = dict(prompt=item_art, negativePrompt="", silhouette="four-point body with four short blades",
                visualIdentity="red glass vial, copper handle, oak brace", palette=["red", "copper", "brown"],
                preferredCanvasSize=48, renderSizePx=32, forwardAngleDegrees=45,
                inventoryScale=0.9, worldScale=1.1,
                grip={"normalizedX": 0.3, "normalizedY": 0.72})
    rows = []
    for entity in data["runtimeProgram"]["entities"]:
        if entity["id"] == item_id:
            rows.append(dict(entityId=item_id, assetMode="baked_sprite", visualProjectRef="item",
                             scale=1.0))
        elif entity["id"] == "nail":
            rows.append(dict(entityId="nail", assetMode="baked_sprite", visualProjectRef="entity", prompt=nail_art,
                             silhouette="one continuous shaft, one tip, two vanes", visualIdentity="wood, steel, feathers",
                             preferredCanvasSize=32, renderSizePx=22, forwardAngleDegrees=0, scale=0.8))
        else:
            rows.append(dict(entityId=entity["id"], assetMode="reuse_item_icon", visualProjectRef="item", scale=0.75))
    kit, errors = visual_contract._validate_kit(dict(schema=visual_contract.VISUAL_KIT_SCHEMA, item=item, entities=rows,
                                         animationPlan="Follow accepted movement without changing gameplay."),
                                     [row["id"] for row in data["runtimeProgram"]["entities"]], item_id)
    assert kit is not None, errors
    return visual_stage._apply_kit(data, kit)


def _framing(text: str) -> dict:
    marker = "Read-only final-frame facts: "
    assert marker in text, "selected pixel budget must reach the actual backend prompt"
    return json.JSONDecoder().raw_decode(text.split(marker, 1)[1])[0]


def _capture_backend(monkeypatch, tmp_path: Path, *, retries: bool = False) -> list[dict]:
    monkeypatch.setattr(config, "BG_COLOR", "transparent")
    monkeypatch.setattr(generation, "IMAGE_BACKEND", "openai_codex")
    monkeypatch.setattr(generation, "IMAGE_BACKEND_CONFIG_ERROR", "")
    monkeypatch.setattr(generation, "SPRITE_RETRIES", 1 if retries else 0)
    monkeypatch.setattr(generation, "VISUAL_ASSET_MODE", "full")
    monkeypatch.setattr(generation, "SPRITE_DIR", tmp_path / "sprites")
    monkeypatch.setattr(post, "SAVE_SPRITE_STAGES", False)
    calls = []

    def offline_response(prompt, negative, asset_id, canvas, *, output_dir=None):
        assert output_dir is not None
        raw = output_dir / (asset_id + "_raw_openai_codex.png")
        image = Image.new("RGBA", (64, 64))
        if retries and output_dir.name == "attempt-0":
            # A tiny nonempty subject produces independent size/opacity failures
            # (an empty PNG short-circuits validation to only empty_alpha_bbox).
            image.paste((170, 90, 40, 255), (32, 32, 34, 34))
        else:
            # Grip-bearing images keep their full provider frame. This accepted
            # fixture meets the item fill contract without a corrective bbox fit.
            image.paste((170, 90, 40, 255), (18, 4, 46, 60))
        image.save(raw)
        calls.append(dict(prompt=prompt, negative=negative, canvas=canvas, raw=str(raw), bytes=raw.read_bytes(),
                          attempt=int(output_dir.name.removeprefix("attempt-"))))
        return str(raw)

    monkeypatch.setattr(generation, "generate_openai_codex", offline_response)
    return calls


@pytest.mark.parametrize("parts", [[], ["", "  "], ["masterpiece", "8k"]])
def test_empty_prompt_compaction_cannot_invent_a_generic_sprite(parts):
    from infini_local.services.visual_asset_pipeline import compact_zimage_asset_prompt

    with pytest.raises(ValueError):
        compact_zimage_asset_prompt(parts, "item")


def test_short_retry_budget_omits_incomplete_instructions():
    from infini_local.services.visual_asset_pipeline import compact_zimage_asset_prompt

    subject = "Blue and ivory shaft. An amber gem at the tail"
    extra = "Keep the original design and material"
    guard = "Correct the background only"
    full = f"{subject}. {extra}. {guard}."
    brief = f"{subject}. {guard}."
    for budget in range(len(brief), len(full) + 1):
        assert compact_zimage_asset_prompt([subject, extra, guard], "item", budget) == (
            full if budget == len(full) else brief
        )


def test_absent_presentation_stays_absent_and_special_assets_do_not_borrow_root_budget():
    from infini_local.pipelines.images.prompts import normalize_asset_prompt

    data = _accepted_visual_data()
    legacy = copy.deepcopy(data)
    for owner in [legacy["visual"], *[row["visual"] for row in legacy["runtimeProgram"]["entities"]]]:
        owner.pop("renderSizePx", None)
        owner.pop("forwardAngleDegrees", None)
    frozen = copy.deepcopy(legacy)
    for role, entity_id in (("item", ""), ("runtime:child_projectile", "nail")):
        with pytest.raises(ValueError, match="explicit renderSizePx and forwardAngleDegrees"):
            normalize_asset_prompt(legacy, role, "literal subject", 32, entity_id=entity_id)
        assert "Read-only final-frame facts:" not in normalize_asset_prompt({}, role, "literal doctor subject", 32)
    assert legacy == frozen
    for role in ("impact", "equip_overlay", "vfx_strip", "vfx_cutout"):
        prompt = normalize_asset_prompt(data, role, "literal subject", 32, entity_id="nail")
        assert "Read-only final-frame facts:" not in prompt
        assert '"renderSizePx"' not in prompt and '"grip"' not in prompt
    for mode in ("no_asset", "runtime_geometry"):
        inactive = copy.deepcopy(data)
        inactive["runtimeProgram"]["entities"][2]["visual"]["assetMode"] = mode
        assert not image_final_frame_prompt_clause(inactive, "runtime:child_projectile", 32, entity_id="nail")
    assert not image_final_frame_prompt_clause(data, "runtime:child_projectile", 32, entity_id="unknown")


@pytest.mark.parametrize("style", ["Default", "Terraria Like"])
@pytest.mark.parametrize("zimage", [False, True])
def test_real_retry_compactor_retains_selected_frame_with_long_art_and_png_diagnostics(monkeypatch, tmp_path, style, zimage):
    monkeypatch.setattr(llm_config, "PROMPT_STYLE", style)
    selected_guidance = image_generation_prompt_suffix()
    with monkeypatch.context() as other_style:
        other_style.setattr(llm_config, "PROMPT_STYLE", "Terraria Like" if style == "Default" else "Default")
        assert selected_guidance != image_generation_prompt_suffix()
    monkeypatch.setattr(post_retry, "image_backend_is_zimage", lambda: zimage)
    monkeypatch.setenv("INFINI_ZIMAGE_RETRY_PROMPT_LIMIT", "2200")
    data = _accepted_visual_data(long_art=True)
    frozen = copy.deepcopy(data)
    calls = _capture_backend(monkeypatch, tmp_path, retries=True)
    result = generation.maybe_generate_visual_assets(data)
    # Assert authored ownership/retry order, not cross-asset completion order.
    calls.sort(key=lambda call: (_framing(call["prompt"]).get("entityId", ""), call["attempt"]))
    assert len(calls) == 4
    for first, retry, role in ((calls[0], calls[1], "item"), (calls[2], calls[3], "runtime:child_projectile")):
        assert _framing(retry["prompt"]) == _framing(first["prompt"])
        assert _framing(first["prompt"])["itemPaletteReference"] == frozen["visualKit"]["item"]["palette"]
        owner = (frozen["visualKit"]["item"] if role == "item" else
                 next(row for row in frozen["visualKit"]["entities"] if row["entityId"] == "nail"))
        for field in ("silhouette", "visualIdentity"):
            assert _framing(retry["prompt"])[field] == owner[field]
        # The tiny PNG went through real postprocess/validation. No hand-written
        # reasons dictionary and no stubbed retry builder can satisfy this case.
        audit = "itemSpriteValidation" if role == "item" else role + "SpriteValidation"
        attempts = json.loads(result["debug"][audit])
        validation = attempts[0]["validation"]
        assert not validation["ok"] and any(reason.startswith("too_few_opaque_pixels") for reason in validation["reasons"])
        assert len(validation["reasons"]) >= 2
        notes = post_retry.validation_retry_notes(validation, role)
        assert notes and notes in retry["prompt"]
        from infini_local.services.sdcpp_backend import server_payload
        for call in (first, retry):
            payload = server_payload(backend._sdcpp_config(), call["prompt"], "authored negative", 512, 512, 42, "a1111", is_zimage=zimage, positive_only=True)
            wire = json.loads(json.dumps(payload, ensure_ascii=False))
            assert _framing(wire["prompt"]) == _framing(call["prompt"])
            assert wire["negative_prompt"] == ("" if zimage else "authored negative")
            assert wire["prompt"].endswith(selected_guidance)
        assert Path(first["raw"]).read_bytes() == first["bytes"]
        assert Path(retry["raw"]).read_bytes() == retry["bytes"]
    assert frozen["visual"]["imagePrompt"] in calls[0]["prompt"]
    assert result["visualKit"] == frozen["visualKit"]
    assert result["visual"]["spriteStatus"] == "generated"


@pytest.mark.parametrize("style", ["Default", "Terraria Like"])
def test_prompt_only_mode_preserves_the_same_exact_backend_framing(monkeypatch, tmp_path, style):
    monkeypatch.setattr(llm_config, "PROMPT_STYLE", style)
    data = _accepted_visual_data(long_art=True)
    calls = _capture_backend(monkeypatch, tmp_path)
    monkeypatch.setattr(generation, "IMAGE_BACKEND", "off")
    result = generation.maybe_generate_visual_assets(data)
    # Assert authored ownership/retry order, not cross-asset completion order.
    calls.sort(key=lambda call: (_framing(call["prompt"]).get("entityId", ""), call["attempt"]))
    assert calls == []
    assert _framing(result["visual"]["finalItemPrompt"])["renderSizePx"] == 32
    assert _framing(result["debug"]["runtime:child_projectileFinalPrompt"])["renderSizePx"] == 22
    for text in (result["visual"]["finalItemPrompt"], result["debug"]["runtime:child_projectileFinalPrompt"]):
        assert _framing(text)["itemPaletteReference"] == data["visualKit"]["item"]["palette"]
    assert result["visual"]["spriteStatus"] == "prompt_only"


@pytest.mark.parametrize("style", ["Default", "Terraria Like"])
def test_image_composition_preserves_prospective_grip_and_literal_topology(monkeypatch, tmp_path, style):
    monkeypatch.setattr(llm_config, "PROMPT_STYLE", style)
    data = _accepted_visual_data()
    calls = _capture_backend(monkeypatch, tmp_path)
    result = generation.maybe_generate_visual_assets(data)
    # Assert authored ownership/retry order, not cross-asset completion order.
    calls.sort(key=lambda call: (_framing(call["prompt"]).get("entityId", ""), call["attempt"]))
    root_prompt, arrow_prompt = (call["prompt"] for call in calls)
    item_facts, arrow_facts = _framing(root_prompt), _framing(arrow_prompt)
    assert item_facts["grip"] == data["visualKit"]["item"]["grip"]
    assert "Place the artwork handle point at the normalized final-canvas grip" in calls[0]["prompt"]
    # The selected project facts own the coordinates; avoid a second conflicting
    # coordinate instruction while preserving the independent entity's absence.
    assert root_prompt.count('"normalizedX"') == root_prompt.count('"normalizedY"') == 1
    assert item_facts["silhouette"] == data["visualKit"]["item"]["silhouette"]
    assert item_facts["visualIdentity"] == data["visualKit"]["item"]["visualIdentity"]
    assert item_facts["nativeHeldCanvas"]["nativeBodyBindsPngGrip"] is False
    assert "grip" not in arrow_facts
    arrow_design = next(row for row in data["visualKit"]["entities"] if row["entityId"] == "nail")
    assert arrow_facts["silhouette"] == arrow_design["silhouette"]
    assert "semanticReviewStatus" not in result["visual"]


@pytest.mark.parametrize("style", ["Default", "Terraria Like"])
def test_real_image_jobs_forward_exact_selected_frame_owner_and_multipliers(monkeypatch, tmp_path, style):
    monkeypatch.setattr(llm_config, "PROMPT_STYLE", style)
    data = _accepted_visual_data()
    frozen = copy.deepcopy(data)
    calls = _capture_backend(monkeypatch, tmp_path)
    result = generation.maybe_generate_visual_assets(data)
    # Assert authored ownership/retry order, not cross-asset completion order.
    calls.sort(key=lambda call: (_framing(call["prompt"]).get("entityId", ""), call["attempt"]))
    assert len(calls) == 2, "reuse_item_icon must not invent a third image job"
    root, arrow = (_framing(call["prompt"]) for call in calls)
    assert root["canvasSizePx"] == 48 and root["renderSizePx"] == 32
    assert root["forwardAngleDegrees"] == 45
    assert root["grip"] == {"normalizedX": 0.3, "normalizedY": 0.72}
    assert root["multipliers"] == {"gameplay.itemScale": 1.25, "visual.inventoryScale": 0.9, "visual.worldScale": 1.1}
    shared_body = frozen["runtimeProgram"]["entities"][1]
    assert root["sharedEntityMultipliers"] == [{
        "entityId": "workbench_blade", "hitbox.drawScale": 1.5, "visual.scale": 0.75,
        **{member: shared_body[member] for member in ("rotation", "aim", "attachment", "reach")},
    }]
    assert arrow["canvasSizePx"] == 32 and arrow["renderSizePx"] == 22
    assert arrow["entityId"] == "nail" and arrow["forwardAngleDegrees"] == 0
    assert arrow["multipliers"] == {"hitbox.drawScale": 1.75, "visual.scale": 0.8}
    assert "grip" not in arrow and "sharedEntityMultipliers" not in arrow
    assert root["silhouette"] == frozen["visual"]["silhouette"]
    assert arrow["silhouette"] == frozen["runtimeProgram"]["entities"][2]["visual"]["silhouette"]
    for call in calls:
        assert Path(call["raw"]).read_bytes() == call["bytes"]
    assert frozen["visual"]["imagePrompt"] in calls[0]["prompt"]
    assert frozen["runtimeProgram"]["entities"][2]["visual"]["prompt"] in calls[1]["prompt"]
    assert result["gameplay"] == frozen["gameplay"]
    assert result["visualKit"] == frozen["visualKit"]
    assert "semanticReviewStatus" not in result["visual"]
    for entity, before in zip(result["runtimeProgram"]["entities"], frozen["runtimeProgram"]["entities"]):
        assert {key: value for key, value in entity.items() if key != "visual"} == {key: value for key, value in before.items() if key != "visual"}
        for key in ("renderSizePx", "preferredCanvasSize", "forwardAngleDegrees", "scale", "prompt", "silhouette", "visualIdentity"):
            assert entity["visual"].get(key) == before["visual"].get(key)
    assert result["runtimeProgram"]["entities"][1]["visual"]["spritePath"] == result["visual"]["spritePath"]
    for owner, role in ((result["visual"], "item"), (result["runtimeProgram"]["entities"][2]["visual"], "runtime:child_projectile")):
        assert owner["spriteStatus"] == "generated"
        assert post_validation.validate_processed_sprite(owner["spritePath"], role)["ok"]


@pytest.mark.parametrize("curve_mirror", [None, False, True])
def test_actual_image_jobs_preserve_curve_facts_for_shared_root_and_distinct_body(monkeypatch, tmp_path, curve_mirror):
    data = _accepted_visual_data(curve_mirror=curve_mirror)
    frozen = copy.deepcopy(data)
    calls = _capture_backend(monkeypatch, tmp_path)
    result = generation.maybe_generate_visual_assets(data)
    # Assert authored ownership/retry order, not cross-asset completion order.
    calls.sort(key=lambda call: (_framing(call["prompt"]).get("entityId", ""), call["attempt"]))
    assert len(calls) == 2, "the read-only curve must not create another image job for reuse"
    root, distinct = (_framing(call["prompt"]) for call in calls)
    shared = root["sharedEntityMultipliers"][0]
    for actual, entity_id in ((shared, "workbench_blade"), (distinct, "nail")):
        accepted = next(row for row in frozen["runtimeProgram"]["entities"] if row["id"] == entity_id)
        assert ("hitboxCurve" in actual) == ("hitboxCurve" in accepted)
        if curve_mirror is not None:
            assert actual["hitboxCurve"] == accepted["hitboxCurve"]
    for entity, before in zip(result["runtimeProgram"]["entities"], frozen["runtimeProgram"]["entities"]):
        assert {key: value for key, value in entity.items() if key != "visual"} == {key: value for key, value in before.items() if key != "visual"}


@pytest.mark.parametrize("curve_mirror", [None, False])
def test_real_image_jobs_keep_independent_visual_curve_and_hitbox_ownership(monkeypatch, tmp_path, curve_mirror):
    data = _accepted_visual_data(curve_mirror=curve_mirror, visual_curve=True)
    frozen = copy.deepcopy(data)
    calls = _capture_backend(monkeypatch, tmp_path)
    result = generation.maybe_generate_visual_assets(data)
    # Assert authored ownership/retry order, not cross-asset completion order.
    calls.sort(key=lambda call: (_framing(call["prompt"]).get("entityId", ""), call["attempt"]))
    assert len(calls) == 2
    root, distinct = (_framing(call["prompt"]) for call in calls)
    for actual, entity_id in ((root["sharedEntityMultipliers"][0], "workbench_blade"), (distinct, "nail")):
        accepted = next(row for row in frozen["runtimeProgram"]["entities"] if row["id"] == entity_id)
        assert actual["visualScaleCurve"] == accepted["visualScaleCurve"]
        assert actual.get("hitboxCurve") == accepted.get("hitboxCurve")
    for entity, before in zip(result["runtimeProgram"]["entities"], frozen["runtimeProgram"]["entities"]):
        assert {key: value for key, value in entity.items() if key != "visual"} == {key: value for key, value in before.items() if key != "visual"}


@pytest.mark.parametrize("role", ["item", "vfx_strip", "runtime:projectile"])
def test_zimage_retry_preserves_long_diagnostics(monkeypatch, role):
    monkeypatch.setattr(post_retry, "image_backend_is_zimage", lambda: True)
    monkeypatch.setenv("INFINI_ZIMAGE_RETRY_PROMPT_LIMIT", "2200")
    reasons = [
        "core_silhouette_too_small", "core_silhouette_too_large", "effect_extent_too_large",
        "object_touches_edges", "magenta_key_background_left", "almost_no_transparency_after_bg_removal",
        "too_few_opaque_pixels", "very_dense_opaque_area", "empty_alpha_bbox",
    ]
    validation = {"reasons": reasons}
    notes = post_retry.validation_retry_notes(validation, role)
    assert len(notes) > 500
    prompt = post_retry.build_retry_prompt_from_validation("authored subject. " * 400, validation, role, 1, 32)
    assert notes in prompt


@pytest.mark.parametrize("role", ["item", "projectile"])
def test_zimage_retry_retains_late_art_detail_with_long_diagnostics(monkeypatch, role):
    monkeypatch.setattr(post_retry, "image_backend_is_zimage", lambda: True)
    monkeypatch.setenv("INFINI_ZIMAGE_RETRY_PROMPT_LIMIT", "2200")
    notes = "B" * 682 + " EXACT_DIAG_END_17"
    monkeypatch.setattr(post_retry, "validation_retry_notes", lambda *_: notes)
    source = "A blue metal body. " * 68 + "A unique amber gem at the tail."
    prompt = post_retry.build_retry_prompt_from_validation(source, {}, role, 1, 32)
    assert "A unique amber gem at the tail" in prompt
    assert "EXACT_DIAG_END_17" in prompt


def test_palette_alone_carries_between_related_images_without_copying_an_inventory_subject(monkeypatch, tmp_path):
    data = _accepted_visual_data()
    calls = _capture_backend(monkeypatch, tmp_path)
    before = copy.deepcopy(data)
    for palette in (["teal, enamel", "gold", "gold"], ["охра", 'ivory "stars"', "#03fce0"]):
        kit = copy.deepcopy(data["visualKit"])
        kit["item"]["palette"] = palette
        projected = visual_stage._apply_kit(data, kit)
        generation.maybe_generate_visual_assets(projected)
        assert projected["visualKit"] == kit
        assert len(calls) == 2  # Held body reuses the inventory PNG.
        for call in calls:
            facts = _framing(call["prompt"])
            assert facts["itemPaletteReference"] == palette
            assert call["prompt"].count('"itemPaletteReference"') == 1
            if facts.get("entityId") == "nail":
                assert kit["item"]["silhouette"] not in call["prompt"]
                assert kit["item"]["visualIdentity"] not in call["prompt"]
                assert facts["visualIdentity"] == "wood, steel, feathers"
                assert "grip" not in facts
        calls.clear()
    assert data == before


@pytest.mark.parametrize("role", ["vfx_strip", "vfx_cutout"])
def test_tintable_effect_keeps_its_own_authored_colors_and_layout(role):
    from infini_local.pipelines.images.prompts import normalize_asset_prompt

    data = _accepted_visual_data()
    literal = "White mask with a 2x3 grid of cyan dots"
    prompt = normalize_asset_prompt(data, role, literal, 32)
    assert prompt.startswith(literal) and "itemPaletteReference" not in prompt
    assert data["visualKit"]["item"]["visualIdentity"] not in prompt


@pytest.mark.parametrize("role", ["item", "runtime:child_projectile", "equip_overlay", "vfx_cutout", "vfx_strip"])
def test_zimage_retry_keeps_literal_art_and_layout_including_grid_and_color_names(monkeypatch, role):
    from infini_local.pipelines.images.prompts import normalize_asset_prompt

    monkeypatch.setattr(post_retry, "image_backend_is_zimage", lambda: True)
    source = "2x3 grid of cyan rivets. One 3×4 array of copper stars. A signature red stripe, no magic glow."
    initial = normalize_asset_prompt({}, role, source, 32)
    validation = {"reasons": ["too_few_opaque_pixels"]}
    corrected = post_retry.build_retry_prompt_from_validation(initial, validation, role, 1, 32)
    assert corrected.startswith(source)
    assert post_retry.validation_retry_notes(validation, role) in corrected
    assert corrected.endswith(image_generation_prompt_suffix())
