"""Interrupted crafts retain accepted design; retries cross the real admission gates."""
from __future__ import annotations
from infini_local.core import asset_files
from suite_paths import REPO_ROOT

from collections import Counter
import copy
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from infini_local.core.errors import PlannerUnavailable
from infini_local.core.runtime_authoring.compiler import compile_runtime_program
from infini_local.pipelines import combine_pipeline as pipeline
from infini_local.pipelines.images import stage as images
from infini_local.pipelines.transport import profiles
from infini_local.pipelines.visual import stage as visual
from infini_local.pipelines.visual.delivery import VisualDeliveryBlocked
from infini_local.qa.runtime_program_fixtures import build_runtime_fixture
from infini_local.storage import craft_progress, world_recipe_runtime, world_storage
from tests.generator.authoring.test_low_level_three_stage_pipeline import _vfx_output, _visual_kit, wire_transport  # noqa: F401
from tests.generator.vfx_image_fixtures import offline_backend  # noqa: F401


def _outputs(name=None):
    authored = build_runtime_fixture("workbench_blade")
    if name is not None:
        authored["name"] = name
    compiled = compile_runtime_program(authored)
    kit = _visual_kit(compiled)
    return authored, kit, _vfx_output(visual._apply_kit(compiled, kit))


def _mechanics(data):
    runtime = copy.deepcopy(data["runtimeProgram"])
    for entity in runtime["entities"]:
        entity.pop("visual", None)
    return runtime


@pytest.fixture
def craft(wire_transport, offline_backend, monkeypatch, tmp_path):
    return _craft_environment(wire_transport, offline_backend, monkeypatch, tmp_path)


def _craft_environment(wire_transport, offline_backend, monkeypatch, tmp_path):
    responses, requests = wire_transport
    world_root = tmp_path / "world-recipes"
    monkeypatch.setattr(world_recipe_runtime, "WORLD_RECIPES_DIR", world_root)
    monkeypatch.setattr(pipeline, "USE_LLM", True)
    monkeypatch.setattr(profiles, "configured_llm_pool", lambda: [
        {"profile_id": f"llm_{index}", "label": f"llm_{index}", "provider": "local",
         "model": "test-model", "base_url": "http://127.0.0.1:1"}
        for index in (1, 2, 3)
    ])
    return SimpleNamespace(
        payload={"worldId": "resume-world", "worldName": "Resume test",
                 "itemA": {"id": 9, "name": "Wood", "internalName": "Wood", "tooltip": "Original facts"},
                 "itemB": {"id": 3, "name": "Stone Block", "internalName": "StoneBlock"}},
        responses=responses, requests=requests, image_calls=offline_backend[0],
        backend=images.generate_sdcpp, world_root=world_root,
    )


def _progress_path(payload):
    world = world_recipe_runtime.normalize_world_id_from_payload(payload)
    key, _ = pipeline.combine_cache_lookup(payload)
    return craft_progress.progress_path(pipeline.world_recipe_dir(world), key)


def _fail_image(*args, **kwargs):
    raise RuntimeError("offline image service unavailable")


@pytest.mark.parametrize("failed_stage,saved_stage,swap_parents", [
    ("visual_director", "author", False),
    ("vfx_director", "visual", False),
    ("images", "vfx", False),
    ("vfx_director", "visual", True),
])
def test_retry_retains_accepted_design_and_commits_only_complete_item(craft, monkeypatch, failed_stage, saved_stage, swap_parents):
    authored, kit, vfx = _outputs()
    first = {"visual_director": [authored, RuntimeError("offline Visual failure")],
             "vfx_director": [authored, kit, RuntimeError("offline VFX failure")],
             "images": [authored, kit, vfx]}[failed_stage]
    craft.responses.extend(first)
    if failed_stage == "images":
        monkeypatch.setattr(images, "generate_sdcpp", _fail_image)
    with pytest.raises(RuntimeError):
        pipeline.combine(copy.deepcopy(craft.payload))

    path = _progress_path(craft.payload)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["stage"] == saved_stage
    accepted = saved["data"]
    assert pipeline.combine_cache_lookup(craft.payload)[1] is None, "an unfinished design is never a delivered recipe"
    accounting = accepted["debug"]["llmStageAccounting"]
    assert accounting["gameplayAuthorCalls"] == 1
    assert accounting["visualDirectorCalls"] == int(saved_stage in {"visual", "vfx"})
    assert accounting["vfxDirectorCalls"] == int(saved_stage == "vfx")

    # Reconstruct storage state from bytes, without a surviving progress object.
    importlib.reload(craft_progress)
    remaining = {"visual_director": [kit, vfx], "vfx_director": [vfx], "images": []}[failed_stage]
    craft.responses.extend(remaining)
    monkeypatch.setattr(images, "generate_sdcpp", craft.backend)
    if swap_parents:
        craft.payload["itemA"], craft.payload["itemB"] = craft.payload["itemB"], craft.payload["itemA"]
    result = pipeline.combine(copy.deepcopy(craft.payload))
    stages = Counter(request["_infini_stage"] for request in craft.requests)
    assert stages == Counter({"planner": 1,
                             "visual_director": 1 + int(failed_stage == "visual_director"),
                             "vfx_director": 1 + int(failed_stage == "vfx_director")})
    assert result["id"] == accepted["id"]
    assert result["name"] == accepted["name"]
    assert _mechanics(result) == _mechanics(accepted)
    if saved_stage in {"visual", "vfx"}:
        expected_prompt = images.normalize_asset_prompt(
            accepted, "item", accepted["visual"]["imagePrompt"], accepted["visual"]["preferredCanvasSize"])
        assert any(call["prompt"] == expected_prompt for call in craft.image_calls)
        assert result["visual"]["imagePrompt"] == accepted["visual"]["imagePrompt"]
        for field in ("negativePrompt", "palette", "preferredCanvasSize"):
            assert result["visual"][field] == accepted["visual"][field]
    if saved_stage == "vfx":
        assert result["vfxManifest"] == accepted["vfxManifest"]
    assert result["llmStageAccounting"] == {
        "gameplayAuthorCalls": 1, "gameplayRepairCalls": 0,
        "visualDirectorCalls": 1, "visualRepairCalls": 0,
        "vfxDirectorCalls": 1, "vfxRepairCalls": 0,
    }
    assert not path.exists()
    assert not craft.responses
    requests_before, images_before = len(craft.requests), len(craft.image_calls)
    cached = pipeline.combine(copy.deepcopy(craft.payload))
    assert (cached["id"], cached["runtimeProgram"], cached["vfxManifest"]) == (
        result["id"], result["runtimeProgram"], result["vfxManifest"])
    assert (cached["parentA"], cached["parentB"]) == (accepted["parentA"], accepted["parentB"])
    assert (len(craft.requests), len(craft.image_calls)) == (requests_before, images_before)


@pytest.mark.parametrize("difference", ["parent_facts", "world", "lane", "contracts"])
def test_checkpoint_identity_never_reuses_another_craft(craft, monkeypatch, difference):
    if difference == "lane":
        craft.payload.update(multiDevCraft=True, llmProfileId="llm_1")
    craft.responses.extend(_outputs())
    monkeypatch.setattr(images, "generate_sdcpp", _fail_image)
    with pytest.raises(VisualDeliveryBlocked):
        pipeline.combine(copy.deepcopy(craft.payload))
    previous_path = _progress_path(craft.payload)
    assert previous_path.is_file()
    changed = copy.deepcopy(craft.payload)
    if difference == "parent_facts":
        changed["itemA"]["tooltip"] = "Changed full native parent facts"
        assert _progress_path(changed) == previous_path, "same recipe identity must still check literal parent facts"
    elif difference == "world":
        changed["worldId"] = "other-world"
    elif difference == "lane":
        changed["llmProfileId"] = "llm_2"
    else:
        contracts = pipeline._progress_contracts()
        monkeypatch.setattr(pipeline, "_progress_contracts", lambda: {**contracts, "revision": "next-contract"})
    craft.responses.extend(_outputs("Independent fresh discovery"))
    monkeypatch.setattr(images, "generate_sdcpp", craft.backend)
    result = pipeline.combine(changed)
    assert result["name"] == "Independent fresh discovery"
    assert result["recipeMeta"]["worldId"] == changed["worldId"]
    assert Counter(request["_infini_stage"] for request in craft.requests) == Counter({
        "planner": 2, "visual_director": 2, "vfx_director": 2,
    })
    assert not _progress_path(changed).exists()
    assert not craft.responses


@pytest.mark.parametrize("corruption", ["json", "runtime_wire"])
def test_corrupt_checkpoint_is_neither_delivered_nor_silently_reauthored(craft, monkeypatch, corruption):
    craft.responses.extend(_outputs())
    monkeypatch.setattr(images, "generate_sdcpp", _fail_image)
    with pytest.raises(VisualDeliveryBlocked):
        pipeline.combine(copy.deepcopy(craft.payload))
    path = _progress_path(craft.payload)
    if corruption == "json":
        path.write_text('{"stage": "vfx",', encoding="utf-8")
    else:
        damaged = json.loads(path.read_text(encoding="utf-8"))
        damaged["data"]["runtimeProgram"] = None
        world_storage.atomic_write_json(path, damaged)
    requests_before = len(craft.requests)
    monkeypatch.setattr(images, "generate_sdcpp", craft.backend)
    with pytest.raises(PlannerUnavailable):
        pipeline.combine(copy.deepcopy(craft.payload))
    assert len(craft.requests) == requests_before, "corruption cannot spend another generation or silently replace the design"
    assert path.is_file(), "retain failed progress for an explicit reset or diagnosis"
    assert pipeline.combine_cache_lookup(craft.payload)[1] is None


def test_progress_write_failure_stops_before_next_paid_stage_and_preserves_old_snapshot(craft, monkeypatch):
    authored, kit, vfx = _outputs()
    craft.responses.extend([authored, RuntimeError("offline Visual failure")])
    with pytest.raises(RuntimeError):
        pipeline.combine(copy.deepcopy(craft.payload))
    path = _progress_path(craft.payload)
    before = path.read_bytes()
    replace = os.replace

    def unwritable(source, destination):
        if Path(destination) == path:
            raise OSError("offline disk full")
        return replace(source, destination)

    craft.responses.append(kit)
    monkeypatch.setattr(os, "replace", unwritable)
    with pytest.raises(OSError, match="offline disk full"):
        pipeline.combine(copy.deepcopy(craft.payload))
    assert path.read_bytes() == before
    assert Counter(request["_infini_stage"] for request in craft.requests) == Counter({"planner": 1, "visual_director": 2})
    assert not craft.image_calls
    assert not craft.responses

    monkeypatch.setattr(os, "replace", replace)
    craft.responses.extend([kit, vfx])
    result = pipeline.combine(copy.deepcopy(craft.payload))
    assert result["id"] == json.loads(before)["data"]["id"]
    assert Counter(request["_infini_stage"] for request in craft.requests) == Counter({
        "planner": 1, "visual_director": 3, "vfx_director": 1,
    })
    assert not path.exists()


def _run_resume_process(directory, phase):
    """Two independent interpreters share only accepted JSON and PNG files."""
    directory.mkdir(parents=True, exist_ok=True)
    with pytest.MonkeyPatch.context() as patch:
        transport = wire_transport.__wrapped__(patch)
        backend = offline_backend.__wrapped__(patch, directory)
        run = _craft_environment(transport, backend, patch, directory)
        if phase == "fail":
            run.responses.extend(_outputs())
            patch.setattr(images, "generate_sdcpp", _fail_image)
            with pytest.raises(VisualDeliveryBlocked):
                pipeline.combine(run.payload)
            path = _progress_path(run.payload)
            saved = json.loads(path.read_text(encoding="utf-8"))
            result = {"id": saved["data"]["id"], "pending": str(path)}
        else:
            result = pipeline.combine(run.payload)
            result = {"id": result["id"], "accounting": result["llmStageAccounting"]}
        result["requests"] = [request["_infini_stage"] for request in run.requests]
        print(json.dumps(result))


def test_new_process_resumes_paid_design_without_any_llm_call(tmp_path):
    root = REPO_ROOT
    script = (
        "import sys; from pathlib import Path; "
        "sys.path[:0] = [str(Path.cwd() / 'generator'), str(Path.cwd() / 'tests/generator')]; "
        "from tests.generator.authoring.test_generation_resume import _run_resume_process; "
        "_run_resume_process(Path(sys.argv[1]), sys.argv[2])"
    )
    results = []
    for phase in ("fail", "resume"):
        process = subprocess.run([sys.executable, "-c", script, str(tmp_path), phase],
                                 cwd=root, text=True, capture_output=True, timeout=60)
        assert process.returncode == 0, process.stdout + process.stderr
        results.append(json.loads(process.stdout.strip().splitlines()[-1]))
    first, resumed = results
    assert first["requests"] == ["planner", "visual_director", "vfx_director"]
    assert resumed["requests"] == []
    assert resumed["id"] == first["id"]
    assert resumed["accounting"] == {
        "gameplayAuthorCalls": 1, "gameplayRepairCalls": 0,
        "visualDirectorCalls": 1, "visualRepairCalls": 0,
        "vfxDirectorCalls": 1, "vfxRepairCalls": 0,
    }
    assert not Path(first["pending"]).exists()


def test_accepted_author_is_not_repeated_after_later_failure(craft, monkeypatch):
    """Same executable test on base and candidate; observe actual provider calls."""
    from infini_local.pipelines.author import request as author_request
    from infini_local.pipelines.visual import request as visual_request
    from infini_local.pipelines.vfx import request as vfx_request
    from infini_local.core.vfx.materials import vfx_model_payload

    authored, kit, vfx = _outputs()
    counts = Counter()

    def reply(request, **kwargs):
        stage = request['_infini_stage']
        counts[stage] += 1
        if stage == 'visual_director' and counts[stage] == 1:
            raise RuntimeError('downstream interruption')
        value = {'planner': authored, 'visual_director': kit, 'vfx_director': vfx_model_payload(vfx)}[stage]
        return {'choices': [{'message': {'content': json.dumps(value)}}]}

    for module in (author_request, visual_request, vfx_request):
        monkeypatch.setattr(module, 'llm_chat_json', reply)
    with pytest.raises(RuntimeError, match='downstream interruption'):
        pipeline.combine(copy.deepcopy(craft.payload))
    result = pipeline.combine(copy.deepcopy(craft.payload))
    assert result['llmStageAccounting']['gameplayAuthorCalls'] == 1
    assert counts == Counter(planner=1, visual_director=2, vfx_director=1)


def test_cancelled_visual_preserves_repaired_author(craft):
    from concurrent.futures import CancelledError
    from tests.generator.authoring.test_low_level_three_stage_pipeline import _empty_gameplay_patch

    authored, kit, vfx = _outputs()
    authored['name'] = craft.payload['itemA']['name']
    patch = _empty_gameplay_patch()
    patch['metadataPatch'] = {'name': 'Surviving Repaired Blade'}
    craft.responses.extend([authored, patch, CancelledError('cancelled pending Visual')])
    with pytest.raises(CancelledError):
        pipeline.combine(copy.deepcopy(craft.payload))
    path = _progress_path(craft.payload)
    accepted = json.loads(path.read_text())['data']
    assert accepted['name'] == 'Surviving Repaired Blade'
    assert accepted['debug']['llmStageAccounting']['gameplayRepairCalls'] == 1
    assert pipeline.combine_cache_lookup(craft.payload)[1] is None
    craft.responses.extend([kit, vfx])
    result = pipeline.combine(copy.deepcopy(craft.payload))
    assert result['name'] == accepted['name']
    assert _mechanics(result) == _mechanics(accepted)
    assert result['llmStageAccounting']['gameplayRepairCalls'] == 1
    assert Counter(r['_infini_stage'] for r in craft.requests)['planner'] == 1
    assert not craft.responses


def test_image_resume_needs_no_text_lease_even_after_provider_changes(craft, monkeypatch):
    craft.responses.extend(_outputs())
    monkeypatch.setattr(images, 'generate_sdcpp', _fail_image)
    with pytest.raises(VisualDeliveryBlocked):
        pipeline.combine(copy.deepcopy(craft.payload))
    accepted = json.loads(_progress_path(craft.payload).read_text())['data']
    monkeypatch.setattr(images, 'generate_sdcpp', craft.backend)
    monkeypatch.setattr(profiles, 'configured_llm_pool', lambda: [])
    monkeypatch.setenv('INFINI_LLM_MODEL', 'different-user-selection')
    def no_lease(*args, **kwargs):
        pytest.fail('accepted text stages must not require a text provider')
    monkeypatch.setattr(pipeline, 'begin_llm_item_lease', no_lease)
    result = pipeline.combine(copy.deepcopy(craft.payload))
    assert result['id'] == accepted['id']
    assert _mechanics(result) == _mechanics(accepted)
    assert len(craft.requests) == 3


@pytest.mark.parametrize('failure', ['read', 'identity', 'schema', 'wire'])
def test_unreadable_or_rejected_progress_never_reauthors(craft, monkeypatch, failure):
    import hashlib
    craft.responses.extend(_outputs())
    monkeypatch.setattr(images, 'generate_sdcpp', _fail_image)
    with pytest.raises(VisualDeliveryBlocked):
        pipeline.combine(copy.deepcopy(craft.payload))
    path = _progress_path(craft.payload)
    if failure == 'read':
        original = Path.read_text
        def denied(self, *args, **kwargs):
            if self == path:
                raise PermissionError('checkpoint read denied')
            return original(self, *args, **kwargs)
        monkeypatch.setattr(Path, 'read_text', denied)
    else:
        saved = json.loads(path.read_text())
        if failure == 'wire':
            saved['data']['runtimeProgram'] = None
            # Valid envelope checksum is not a substitute for runtime admission.
            payload = {key: value for key, value in saved.items() if key != 'sha256'}
            saved['sha256'] = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                                       separators=(',', ':')).encode()).hexdigest()
        else:
            saved[failure] = 'damaged metadata'
        path.write_text(json.dumps(saved))
    before = path.read_bytes()
    with pytest.raises((PlannerUnavailable, PermissionError)):
        pipeline.combine(copy.deepcopy(craft.payload))
    assert len(craft.requests) == 3
    assert path.read_bytes() == before


def test_pending_design_is_not_an_asset_and_committed_cache_wins(craft, monkeypatch):
    from infini_local.services import asset_sync_service
    craft.responses.extend(_outputs())
    monkeypatch.setattr(images, 'generate_sdcpp', _fail_image)
    with pytest.raises(VisualDeliveryBlocked):
        pipeline.combine(copy.deepcopy(craft.payload))
    path = _progress_path(craft.payload)
    assert path.is_file()
    assert not asset_files.asset_filename_from_path(path.name)
    assert not asset_sync_service.safe_asset_file_from_query({'file': [path.name]},
        sprite_dir=images.SPRITE_DIR, world_recipes_dir=craft.world_root)
    monkeypatch.setattr(images, 'generate_sdcpp', craft.backend)
    completed = pipeline.combine(copy.deepcopy(craft.payload))
    # Completed cache is authoritative even if stale pending data is damaged
    # and optional cleanup fails. No checkpoint validation or paid call occurs.
    path.write_text('damaged stale checkpoint')
    unlink = Path.unlink
    def denied(self, *args, **kwargs):
        if self == path:
            raise PermissionError('optional cleanup denied')
        return unlink(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', denied)
    cached = pipeline.combine(copy.deepcopy(craft.payload))
    assert cached['id'] == completed['id']
    assert cached['runtimeProgram'] == completed['runtimeProgram']
    assert len(craft.requests) == 3
    assert path.exists()


def test_unaccepted_author_is_not_checkpointed(craft):
    from tests.generator.authoring.test_low_level_three_stage_pipeline import _empty_gameplay_patch
    authored, _, _ = _outputs()
    authored['name'] = craft.payload['itemA']['name']
    craft.responses.extend([authored, _empty_gameplay_patch()])
    with pytest.raises(PlannerUnavailable):
        pipeline.combine(copy.deepcopy(craft.payload))
    assert not _progress_path(craft.payload).exists()
    assert pipeline.combine_cache_lookup(craft.payload)[1] is None
    assert not craft.image_calls
    assert not craft.responses
