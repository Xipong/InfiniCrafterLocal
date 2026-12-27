from __future__ import annotations

from infini_local.pipelines.visual import request as visual_request


from prompt_packet_helpers import request_dossier, dossier_text

import copy
import hashlib
import json
import socket
import pytest

from infini_local.core import llm_config
from infini_local.storage import trace_runtime, trace_tools


def _cache(monkeypatch, tmp_path):
    monkeypatch.setattr(trace_runtime, 'CACHE_DIR', tmp_path)
    monkeypatch.setattr(trace_runtime, 'TRACE_FILE', tmp_path / 'pipeline_trace.ndjson')
    monkeypatch.setattr(trace_runtime, 'PROMPT_TRACE_FILE', tmp_path / 'prompt_trace.ndjson')
    monkeypatch.setattr(trace_runtime, 'TRACE_PROMPTS_ENABLED', True)


def test_exact_stage_artifact_keeps_clean_bytes_and_sanitizes_only_credentials(monkeypatch, tmp_path):
    _cache(monkeypatch, tmp_path)
    clean = '{"parents":"' + ('ж' * 94000) + '","tail":"PARENT_TAIL","escaped":"\\u0410"}\r\n'
    secret = 'sk-fixturecredential123456789'
    request = {'messages': [
        {'role': 'system', 'name': 'contract', 'content': 'Exact\r\n system  text'},
        {'role': 'user', 'name': 'context', 'content': clean},
        {'role': 'user', 'content': 'credential=' + secret},
    ], 'headers': {'Authorization': 'Bearer DO_NOT_PERSIST'}, 'config': {'api_key': 'DO_NOT_PERSIST'}}
    before = copy.deepcopy(request)
    replacements = []
    native_replace = trace_tools.os.replace
    def replace(source, target):
        if str(target).endswith('.json'):
            replacements.append((source, target))
            assert source != target
            assert dossier_text(json.loads(source.read_bytes())) == clean
        return native_replace(source, target)
    monkeypatch.setattr(trace_tools.os, 'replace', replace)
    receipt = trace_runtime.trace_stage_request('gameplay_author', 'r_exact', request, recipe_id='g_exact')
    assert receipt['status'] == 'stored'
    path = tmp_path / receipt['path']
    raw = path.read_bytes()
    artifact = json.loads(raw)
    assert artifact['stage'] == 'gameplay_author' and artifact['recipeKey'] == 'r_exact' and artifact['recipeId'] == 'g_exact'
    assert artifact['messages'][0] == request['messages'][0]
    assert artifact['messages'][1]['content'].encode() == clean.encode()
    assert artifact['messages'][2]['content'] == 'credential=[REDACTED]'
    assert secret.encode() not in raw and b'DO_NOT_PERSIST' not in raw
    assert 'headers' not in artifact and 'config' not in artifact
    assert receipt['artifactSha256'] == hashlib.sha256(raw).hexdigest()
    encoded_messages = json.dumps(artifact['messages'], ensure_ascii=False, separators=(',', ':')).encode()
    assert artifact['messagesSha256'] == hashlib.sha256(encoded_messages).hexdigest()
    assert receipt['messagesSha256'] == artifact['messagesSha256']
    assert artifact['sanitized'] is True and receipt['bytes'] == len(raw)
    assert len(replacements) == 1 and request == before
    event = trace_tools.tail_ndjson(trace_runtime.TRACE_FILE, 1)[0]
    assert event['payload'] == receipt and event['stage'] == 'gameplay_author'


def test_artifact_refusals_never_publish_partial_or_follow_linked_storage(monkeypatch, tmp_path):
    _cache(monkeypatch, tmp_path)
    external = tmp_path / 'outside'
    external.mkdir()
    (tmp_path / 'stage_requests').symlink_to(external, target_is_directory=True)
    request = {'messages': [{'role': 'system', 'content': 'unchanged'}]}
    receipt = trace_runtime.trace_stage_request('visual_director', 'r_link', request)
    assert receipt['status'] == 'refused' and receipt['reason'] == 'linked_storage'
    assert list(external.iterdir()) == []

    (tmp_path / 'stage_requests').unlink()
    request['messages'][0]['content'] = 'ж' * (2 * 1024 * 1024)
    receipt = trace_runtime.trace_stage_request('visual_director', 'r_large', request)
    assert receipt['status'] == 'stored' and receipt['bytes'] > 2 * 1024 * 1024
    published = tmp_path / receipt['path']
    assert json.loads(published.read_bytes())['messages'] == request['messages']
    published.unlink()

    monkeypatch.setattr(trace_runtime, 'TRACE_PROMPTS_ENABLED', False)
    assert trace_runtime.trace_stage_request('visual_director', 'r_disabled', request) == {'status': 'disabled'}
    assert not list((tmp_path / 'stage_requests').glob('*.json'))
    monkeypatch.setattr(trace_runtime, 'TRACE_PROMPTS_ENABLED', True)
    request['messages'][0]['content'] = 'full payload'
    def fail_replace(*args):
        raise OSError('DO_NOT_PERSIST_PRIVATE_ERROR')
    monkeypatch.setattr(trace_tools.os, 'replace', fail_replace)
    receipt = trace_runtime.trace_stage_request('visual_repair', 'r_disk', request)
    assert receipt['status'] == 'refused' and receipt['reason'] == 'OSError'
    assert list((tmp_path / 'stage_requests').glob('*.json')) == []
    assert list((tmp_path / 'stage_requests').glob('.request-*')) == []
    assert 'DO_NOT_PERSIST' not in json.dumps(trace_tools.tail_ndjson(trace_runtime.TRACE_FILE))


def test_missing_recipe_join_is_an_explicit_refusal_not_an_unowned_artifact(monkeypatch, tmp_path):
    _cache(monkeypatch, tmp_path)
    request = {'messages': [{'role': 'system', 'content': 'complete'}]}
    receipt = trace_runtime.trace_stage_request('visual_director', None, request)
    assert receipt == {'stage': 'visual_director', 'recipeKey': None, 'status': 'refused', 'reason': 'missing_recipe_join'}
    assert not (tmp_path / 'stage_requests').exists()


@pytest.mark.parametrize('stage', ['gameplay_author', 'gameplay_repair', 'visual_director', 'visual_repair'])
def test_actual_stage_seam_records_complete_request_before_provider_without_live_calls(monkeypatch, tmp_path, stage):
    from infini_local.pipelines.author import request as author
    from infini_local.core.runtime_authoring.compiler import compile_runtime_program
    from infini_local.qa.runtime_program_fixtures import build_runtime_fixture
    _cache(monkeypatch, tmp_path)
    captured = []
    class CaptureComplete(BaseException):
        pass
    def stop(request, **kwargs):
        captured.append(copy.deepcopy(request))
        raise CaptureComplete()
    def no_network(*args, **kwargs):
        raise AssertionError('network forbidden in stage artifact tests')
    monkeypatch.setattr(socket.socket, 'connect', no_network)
    monkeypatch.setattr(socket, 'create_connection', no_network)
    for owner in (author, visual_request):
        monkeypatch.setattr(owner, 'llm_chat_json', stop)
        monkeypatch.setattr(owner, 'resolve_llm_model', lambda: 'offline-model')
    monkeypatch.setattr(author, 'USE_LLM', True)
    parent = {'name': 'literal source', 'width': 17, 'height': 29, 'useTime': 21, 'useAnimation': 25,
        'spriteReferenceRaw': {'source': 'TextureAssets.Item', 'textureWidthPx': 73, 'textureHeightPx': 68,
            'currentFrame': {'source': 'draw_animation', 'xPx': 0, 'yPx': 34, 'widthPx': 73, 'heightPx': 32}}}
    source = build_runtime_fixture('workbench_blade')
    source['recipeKey'] = 'r_capture'
    source['id'] = 'g_capture'
    before = copy.deepcopy((parent, source))
    with pytest.raises(CaptureComplete):
        if stage == 'gameplay_author':
            author.try_llm_plan(parent, parent, 'r_capture')
        elif stage == 'gameplay_repair':
            broken = copy.deepcopy(source)
            next(row for row in broken['runtimeProgram']['calls'] if row['fn'] == 'item_stats')['params']['damage'] = -1
            author.repair_author_item_after_failure(broken, parent, parent, 'r_capture', failure_report=author.validate_runtime_program(broken))
        else:
            data = compile_runtime_program(source)
            data_before = copy.deepcopy(data)
            kwargs = {'repair_errors': [{'path': '$.item.silhouette', 'message': 'required'}],
                'previous': {'item': {'prompt': 'frozen'}}, 'repair_scope': {'itemMutable': True, 'fieldPermissions': {'itemPaths': ['silhouette']}}} if stage == 'visual_repair' else {}
            visual_request._request_visual_kit(data, parent, parent, **kwargs)
    paths = list((tmp_path / 'stage_requests').glob('*.json'))
    assert len(paths) == 1, 'production stage must persist the exact request at its provider seam'
    artifact = json.loads(paths[0].read_bytes())
    assert artifact['stage'] == stage and artifact['recipeKey'] == 'r_capture'
    assert artifact['messages'] == captured[0]['messages'] and artifact['sanitized'] is False
    prompt_row = next(row for row in trace_tools.tail_ndjson(trace_runtime.PROMPT_TRACE_FILE, 10) if 'prompt' in row)
    assert prompt_row['prompt']['_traceText']['path'] == paths[0].relative_to(tmp_path).as_posix()
    assert json.loads(trace_tools.expand_trace_value(tmp_path, prompt_row)['prompt']) == captured[0]['messages']
    assert not list((tmp_path / 'transport_artifacts').glob('*.txt')), 'stage messages must not have a second full text copy'
    assert (parent, source) == before
    if stage.startswith('visual'):
        assert data == data_before
        packet = request_dossier(artifact, declaration=captured[0])
        parents = packet['parentFactsReadOnly' if stage == 'visual_repair' else 'parents']
        assert parents['parentA']['packet']['raw']['spriteReference'] == parent['spriteReferenceRaw']
        assert artifact['recipeId'] == 'g_capture'
        rows = packet['runtimeEntitiesReadOnly' if stage == 'visual_repair' else 'runtimeEntities']
        for row, accepted in zip(rows, data['runtimeProgram']['entities']):
            for field in ('spawn', 'lifetimeTicks', 'collision'):
                assert (field in row) == (field in accepted), 'accepted downstream mechanics must not disappear or gain defaults'
                if field in accepted:
                    assert row[field] == accepted[field]
        if stage == 'visual_director':
            mechanics = packet['acceptedPresentationMechanicsReadOnly']['gameplay']
            for field in ('useTime', 'useAnimation', 'reuseDelay'):
                assert (field in mechanics) == (field in data['gameplay'])
                if field in data['gameplay']:
                    assert mechanics[field] == data['gameplay'][field]
        else:
            assert packet['repairScope']['fieldPermissions']['itemPaths'] == ['silhouette']
            assert 'acceptedPresentationMechanicsReadOnly' not in packet
            assert packet['itemLaunchBindingsReadOnly'] == [{
                'id': 'primary_workbench', 'input': 'primary_use',
                'usePolicy': {'action': {'kind': 'spawn_entity', 'targetId': 'workbench_blade'}},
            }]
            assert packet['brokenFragments']['item'] == {'prompt': 'frozen'}
            assert 'geometryCoverage' in packet['spritePresentationReadOnly']




def test_unknown_sprite_reference_never_comes_from_collider_dump_or_fallback(monkeypatch, tmp_path):
    import infini_local.pipelines.visual.request as visual_request
    from infini_local.core.runtime_authoring.compiler import compile_runtime_program
    from infini_local.qa.runtime_program_fixtures import build_runtime_fixture
    _cache(monkeypatch, tmp_path)
    parent = {'name': 'unknown loaded texture', 'width': 91, 'height': 7,
        'textureMetrics': {'width': 91, 'height': 7},
        'spriteReferenceRaw': {'source': 'fallback_texture', 'textureWidthPx': 91, 'textureHeightPx': 7}}
    data = compile_runtime_program(build_runtime_fixture('workbench_blade'))
    data['recipeKey'] = 'r_unknown_texture'
    class CaptureComplete(BaseException):
        pass
    requests = []
    def stop(request, **kwargs):
        requests.append(copy.deepcopy(request))
        raise CaptureComplete()
    monkeypatch.setattr(visual_request, 'llm_chat_json', stop)
    monkeypatch.setattr(visual_request, 'resolve_llm_model', lambda: 'offline-model')
    for repair in (False, True):
        kwargs = {'repair_errors': [], 'previous': {'item': {}}, 'repair_scope': {}} if repair else {}
        with pytest.raises(CaptureComplete):
            visual_request._request_visual_kit(data, parent, parent, **kwargs)
    paths = list((tmp_path / 'stage_requests').glob('*.json'))
    assert len(paths) == 2
    for path in paths:
        artifact = json.loads(path.read_bytes())
        declaration = next(request for request in requests if request["_infini_stage"] == artifact["stage"])
        packet = request_dossier(artifact, declaration=declaration)
        parents = packet['parentFactsReadOnly' if artifact['stage'] == 'visual_repair' else 'parents']
        for row in parents.values():
            assert 'spriteReference' not in row['packet']['raw']
            assert 'textureMetrics' not in row['packet']['raw']
