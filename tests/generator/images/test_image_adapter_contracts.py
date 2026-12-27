"""Offline canonical image adapter contracts; no live services."""
from __future__ import annotations
from infini_local.core import asset_files

import base64
import io
import json
import time
from pathlib import Path

import pytest
from infini_local.pipelines.images import backends as backend
from infini_local.pipelines.images import backends as image_backend_pipeline
from infini_local.pipelines.images import stage as generation
from infini_local.pipelines.images import stage as visual_sprite_generation
from infini_local.pipelines.visual import delivery as visual_delivery_gate
from infini_local.pipelines.visual.assets import build_visual_asset_plan
from infini_local.services import asset_sync_service, codex_auth
from PIL import Image, ImageDraw
from provider_test_support import loopback_server
from tests.generator.images.test_image_attempt_contracts import Response, invoke, offline, png
from tests.generator.vfx_image_fixtures import _data, _request, offline_backend


@pytest.mark.parametrize('mode,model,active,positive_only,style', [
    ('0', 'z_image_turbo.gguf', False, False, 'a1111'),
    ('0', 'z_image_turbo.gguf', False, True, 'sdcpp'),
    ('off', 'z-image-turbo.gguf', False, False, 'openai'),
    ('off', 'z-image-turbo.gguf', False, True, 'a1111'),
    ('1', 'flux.2-klein.gguf', True, False, 'openai'),
    ('1', 'flux.2-klein.gguf', True, True, 'a1111'),
    ('on', 'flux.2-klein.gguf', True, False, 'sdcpp'),
    ('on', 'flux.2-klein.gguf', True, True, 'openai'),
    ('auto', 'z_image_turbo.gguf', True, False, 'a1111'),
    ('auto', 'z_image_turbo.gguf', True, True, 'sdcpp'),
    ('auto', 'flux.2-klein.gguf', False, False, 'a1111'),
    ('auto', 'flux.2-klein.gguf', False, True, 'openai'),
])
def test_model_policy_reaches_retry_and_real_sdcpp_payload(offline, monkeypatch, mode, model, active, positive_only, style):
    from infini_local.core.images import config
    from infini_local.pipelines.images import retry

    for key, value in {'IMAGE_BACKEND': 'sdcpp', 'ZIMAGE_PROMPT_CONTRACT': mode,
                       'ZIMAGE_POSITIVE_ONLY': positive_only, 'SDCPP_MODEL': model,
                       'SDCPP_SERVER_COMMAND_TEMPLATE': '', 'SDCPP_SERVER_EXTRA_ARGS': ''}.items():
        monkeypatch.setattr(config, key, value)
    prompt = retry.build_retry_prompt_from_validation('Literal brass subject', {}, 'item', 1, 32)
    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', style)
    payloads = []

    def response(req, **kwargs):
        payloads.append(json.loads(req.data))
        return Response(png((210, 100, 20)))

    monkeypatch.setattr(backend, 'urlopen_no_redirect', response)
    backend.generate_sdcpp(prompt, 'literal authored negative', 'policy')
    assert len(payloads) == 1
    wire = payloads[0]
    assert 'Literal brass subject' in wire['prompt']
    if style == 'openai':
        assert ('literal authored negative' in wire['prompt']) is not (active and positive_only)
    else:
        assert wire['prompt'].split() == prompt.split()
        assert wire['negative_prompt'] == ('' if active and positive_only else 'literal authored negative')
        assert ('zimage_prompt_contract' in wire) is active
        if active:
            assert wire['zimage_prompt_contract'] == mode
            assert wire['zimage_positive_only_prompt'] is positive_only


@pytest.mark.parametrize("mode,model,template_model,extra,active", [
    pytest.param("safe_args", "flux-2-klein-4b.gguf", "z-image.gguf --vae {model}", "", False, id="inactive-template"),
    pytest.param("safe_args", r"C:\z_image\flux-2-klein-4b.gguf", "{model}", "", False, id="parent-folder"),
    pytest.param("safe_args", "flux-2-klein-4b.gguf", "{model}", "--lora-model-dir zimage", False, id="unrelated-lora"),
    pytest.param("template", "flux-2-klein-4b.gguf", "{model}", "--vae z-image-ae", False, id="model-placeholder"),
    pytest.param("template", "z-image.gguf", r'"C:\Flux 2\klein-4b.gguf" --vae {model}', "", False, id="literal-klein"),
    pytest.param("template", "flux-2-klein-4b.gguf", "Z_Image-Turbo.gguf --vae {model}", "", True, id="literal-zimage"),
    pytest.param("template", "flux-2-klein-4b.gguf", "{model}", "--diffusion-model=zimage.gguf", True, id="explicit-extra"),
    pytest.param("template", "flux-2-klein-4b.gguf", "z-image.gguf", "", False, id="repaired-template"),
])
def test_auto_prompt_contract_tracks_effective_diffusion_model(offline, monkeypatch, mode, model, template_model, extra, active):
    from infini_local.core.images import config
    from infini_local.services import sdcpp_backend

    # A template missing {model} is repaired before launch. A valid literal
    # diffusion path can retain that placeholder on a different flag.
    template = sdcpp_backend.DEFAULT_COMMAND_TEMPLATE.replace("{model}", template_model)
    for module in (config, backend):
        monkeypatch.setattr(module, "SDCPP_MODEL", model)
        monkeypatch.setattr(module, "SDCPP_SERVER_COMMAND_MODE", mode)
        monkeypatch.setattr(module, "SDCPP_SERVER_COMMAND_TEMPLATE", template)
        monkeypatch.setattr(module, "SDCPP_SERVER_EXTRA_ARGS", extra)
        monkeypatch.setattr(module, "SDCPP_STEPS", 4)
        monkeypatch.setattr(module, "SDCPP_CFG", 1.0)
        monkeypatch.setattr(module, "SDCPP_SAMPLER", "euler")
    monkeypatch.setattr(config, "ZIMAGE_PROMPT_CONTRACT", "auto")
    monkeypatch.setattr(config, "ZIMAGE_POSITIVE_ONLY", True)
    monkeypatch.setattr(generation, "SPRITE_RETRIES", 1)
    payloads = []

    def respond(req, **kwargs):
        payloads.append(json.loads(req.data))
        return Response(b"corrupt image" if len(payloads) == 1 else png((210, 100, 20)))

    monkeypatch.setattr(backend, "urlopen_no_redirect", respond)
    assert invoke("entity", "model_policy")[3] == "generated"
    first, retry = payloads
    assert first["prompt"] != retry["prompt"]
    for wire in payloads:
        assert wire["negative_prompt"] == ("" if active else "UI, text, atlas")
        assert ("zimage_prompt_contract" in wire) is active
        assert (wire["steps"], wire["cfg_scale"], wire["sampler_name"], wire["seed"]) == (4, 1.0, "euler", 731)


@pytest.mark.parametrize('fault,category', [
    ('missing_url', 'configuration'), ('missing_key', 'configuration'),
    ('missing_workflow', 'configuration'), ('server_unavailable', 'unavailable'),
    ('http401', 'provider_rejected'), ('http403', 'provider_rejected'),
    ('sdcpp_http401', 'provider_rejected'), ('sdcpp_http403', 'provider_rejected'),
    ('a1111_http401', 'provider_rejected'), ('comfyui_execution', 'provider_rejected'),
])
def test_terminal_adapter_cause_survives_attempt_without_retry_or_fallback(offline, monkeypatch, fault, category):
    from email.message import Message
    from urllib.error import HTTPError

    root, _ = offline
    monkeypatch.setattr(generation, 'SPRITE_RETRIES', 3)
    monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'image_api')
    monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', 'https://offline.invalid')
    monkeypatch.setattr(backend, 'IMAGE_API_KEY', 'offline-not-a-secret')
    calls = []

    def rejected(req, **kwargs):
        calls.append(req)
        raise HTTPError(req.full_url, int(fault[-3:]), 'offline denied', Message(), Response(b'offline denied'))

    monkeypatch.setattr(backend, 'urlopen_no_redirect', rejected)
    if fault == 'missing_url':
        monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', '')
    elif fault == 'missing_key':
        monkeypatch.setattr(backend, 'IMAGE_API_KEY', '')
    elif fault == 'missing_workflow':
        monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'comfyui')
        monkeypatch.setattr(backend, 'resolve_comfyui_workflow_path', lambda: None)
    elif fault == 'server_unavailable':
        monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'sdcpp')
        monkeypatch.setattr(backend, 'ensure_sdcpp_server', lambda: False)
        monkeypatch.setattr(backend.SDCPP_SERVER_STATE, 'last_start_error', 'offline model file missing')
    elif fault.startswith('sdcpp_'):
        monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'sdcpp')
        monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'auto')
    elif fault.startswith('a1111_'):
        monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'a1111')

        def rejected_a1111(*args, **kwargs):
            calls.append(args)
            raise HTTPError('https://offline.invalid', 401, 'offline denied', Message(), Response(b'offline denied'))

        monkeypatch.setattr(backend, 'http_json', rejected_a1111)
    elif fault == 'comfyui_execution':
        monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'comfyui')
        workflow = root.parent / 'offline-workflow.json'
        workflow.write_text('{}')
        monkeypatch.setattr(backend, 'resolve_comfyui_workflow_path', lambda: workflow)
        monkeypatch.setattr(backend, 'http_json', lambda *_a, **_k: {'prompt_id': 'pid'})
        monkeypatch.setattr(backend, 'http_get_json', lambda *_a, **_k: {'pid': {'status': {
            'status_str': 'error', 'messages': [['execution_error', {'exception_message': 'offline invalid node'}]],
        }}})
    data = {'id': 'terminal-cause', 'visual': {'imagePrompt': 'one isolated authored brass fixture'}}
    result = generation.maybe_generate_sprite(data)
    assert result['visual']['spriteStatus'] == ('backend_config_error' if category == 'configuration' else 'failed')
    assert result['visual']['spritePath'] == ''
    attempts = json.loads(result['debug']['itemSpriteValidation'])
    assert len(attempts) == 1 and attempts[0]['category'] == category
    assert attempts[0]['retryable'] is False
    assert attempts[0]['error'] and attempts[0].get('status') != 'no_raw_image'
    assert len(calls) == (1 if 'http' in fault else 0)
    if fault == 'server_unavailable':
        assert 'offline model file missing' in attempts[0]['error']
    elif fault == 'comfyui_execution':
        assert 'offline invalid node' in attempts[0]['error']
    assert not list(root.glob('*.png'))


def test_retryable_adapter_failure_is_retained_in_attempts_not_success_error(offline, monkeypatch):
    from email.message import Message
    from urllib.error import HTTPError

    root, _ = offline
    monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'image_api')
    monkeypatch.setattr(generation, 'SPRITE_RETRIES', 1)
    monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', 'https://offline.invalid')
    monkeypatch.setattr(backend, 'IMAGE_API_KEY', 'offline-not-a-secret')
    calls = []

    def transient_then_image(req, **kwargs):
        calls.append(req)
        if len(calls) == 1:
            raise HTTPError(req.full_url, 503, 'offline transient', Message(), Response(b'offline unavailable'))
        return Response(png((210, 100, 20)))

    monkeypatch.setattr(backend, 'urlopen_no_redirect', transient_then_image)
    result = generation.maybe_generate_sprite({'id': 'transient', 'visual': {'imagePrompt': 'one isolated brass fixture'}})
    assert result['visual']['spriteStatus'] == 'generated' and len(calls) == 2
    assert asset_files.is_complete_png_file(result['visual']['spritePath'])
    attempts = json.loads(result['debug']['itemSpriteValidation'])
    assert len(attempts) == 2 and attempts[0]['category'] == 'provider_rejected'
    assert attempts[0]['retryable'] is True and '503' in attempts[0]['error']
    assert 'spriteError' not in result['debug'] and 'itemSpriteFailurePhase' not in result['debug']


@pytest.mark.parametrize('setting', ['COMFYUI_WORKFLOW', 'COMFYUI_WORKFLOW_NO_LORA', 'COMFYUI_WORKFLOW_LORA'])
def test_comfyui_configured_workflow_uses_persistent_state(tmp_path, monkeypatch, setting):
    runtime = tmp_path / 'runtime' / 'generator'
    state = tmp_path / 'persistent data'
    relative = Path('workflows') / 'my-workflow.json'
    for directory, content in ((runtime, 'old runtime copy'), (state, 'user workflow')):
        path = directory / relative
        path.parent.mkdir(parents=True)
        path.write_text(content)
    monkeypatch.setattr(backend, 'ROOT', runtime)
    monkeypatch.setattr(backend, 'STATE_ROOT', state)
    monkeypatch.setattr(backend, 'COMFYUI_WORKFLOW', 'auto')
    monkeypatch.setattr(backend, 'COMFYUI_WORKFLOW_NO_LORA', '')
    monkeypatch.setattr(backend, 'COMFYUI_WORKFLOW_LORA', '')
    monkeypatch.setattr(backend, 'COMFYUI_LORA_NAME', 'configured-lora' if setting == 'COMFYUI_WORKFLOW_LORA' else '')
    monkeypatch.setattr(backend, setting, relative.as_posix())
    assert backend.resolve_comfyui_workflow_path() == state / relative


@pytest.fixture
def adapter_transport(offline, monkeypatch, tmp_path):
    root, sdcpp_requests = offline
    raw = png((220, 100, 20))
    b64 = base64.b64encode(raw).decode('ascii')
    requests = []
    monkeypatch.setattr(backend.random, 'randint', lambda low, high: 91023)
    monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', 'https://offline.invalid')
    monkeypatch.setattr(backend, 'IMAGE_API_KEY', 'offline-fixture-not-a-secret')
    workflow = tmp_path / 'workflow.json'
    workflow.write_text(json.dumps({'node': {'inputs': {
        'logical_id': '{{SPRITE_ID}}', 'seed': '{{SEED}}', 'text': '{{PROMPT}}',
        'negative': '{{NEGATIVE_PROMPT}}',
    }}}))
    monkeypatch.setattr(backend, 'resolve_comfyui_workflow_path', lambda: workflow)
    monkeypatch.setattr(backend, 'poll_comfyui_history', lambda *args: {
        'pid': {'outputs': {'save': {'images': [{'filename': 'remote-fixture.png'}]}}},
    })

    def http_json(url, payload, **kwargs):
        requests.append((url, payload))
        if url.endswith('/prompt'):
            return {'prompt_id': 'pid'}
        return {'images': [b64, 'invalid surplus image must not be decoded']}

    def urlopen(req, **kwargs):
        requests.append((req.full_url, json.loads(req.data) if req.data else {}))
        if req.full_url == backend.image_api_url():
            response = Response(json.dumps({'data': [
                {'b64_json': b64}, {'b64_json': 'invalid surplus image must not be decoded'},
            ]}).encode())
            response.headers = {'Content-Type': 'application/json'}
            return response
        return Response(raw)

    monkeypatch.setattr(backend, 'http_json', http_json)
    monkeypatch.setattr(backend, 'urlopen_no_redirect', urlopen)
    monkeypatch.setattr(codex_auth, 'get_credentials', lambda: codex_auth.Credentials(
        'offline-access-not-real', 'offline-refresh-not-real', 'offline-account', time.time() + 3600,
    ))

    def codex_post(url, payload, **kwargs):
        requests.append((url, payload))
        return {'data': [{'b64_json': b64}]}

    monkeypatch.setattr(codex_auth, 'post_json', codex_post)
    return root, requests, raw

@pytest.mark.parametrize('name', ['sdcpp', 'a1111', 'comfyui', 'image_api', 'openai_codex'])
def test_every_real_adapter_writes_only_to_the_explicit_private_owner(adapter_transport, monkeypatch, tmp_path, name):
    root, requests, raw = adapter_transport
    private = tmp_path / 'owned-private'
    private.mkdir()
    monkeypatch.setattr(generation, 'IMAGE_BACKEND', name)
    path = generation._generate_backend_image(
        {}, prompt='Literal authored brass fixture', negative='literal authored negative',
        asset_id='owner_probe', canvas=32, role='item', output_dir=private,
    )
    assert Path(path).parent == private and Path(path).read_bytes() == raw
    assert list(private.iterdir()) == [Path(path)]
    assert not list(root.glob('*.png'))
    assert not list(root.glob('*.part'))
    assert len(requests) == (2 if name == 'comfyui' else 1)
    if name == 'comfyui':
        queued = next(payload for url, payload in requests if url.endswith('/prompt'))
        inputs = queued['prompt']['node']['inputs']
        assert inputs['logical_id'] == 'owner_probe'
        assert inputs['seed'] == 91023
        assert inputs['negative'] == 'literal authored negative'
        assert inputs['text'].endswith('Literal authored brass fixture')
    elif name == 'sdcpp':
        assert [payload['seed'] for url, payload in requests] == [731]
    elif name == 'a1111':
        assert requests[0][1]['batch_size'] == requests[0][1]['n_iter'] == 1
    elif name == 'image_api':
        assert requests[0][1]['n'] == 1
    elif name == 'openai_codex':
        assert all(payload['prompt'] == 'Literal authored brass fixture\n\nAvoid: literal authored negative' for url, payload in requests)

@pytest.mark.parametrize('name', ['sdcpp', 'a1111', 'comfyui', 'image_api', 'openai_codex'])
def test_each_adapter_surfaces_raw_filesystem_errors_as_terminal_local_io(adapter_transport, monkeypatch, tmp_path, name):
    root, requests, raw = adapter_transport
    original_write = Path.write_bytes

    def denied_raw(path, contents):
        if '_raw_' in path.name:
            raise PermissionError('offline raw disk fault')
        return original_write(path, contents)

    monkeypatch.setattr(Path, 'write_bytes', denied_raw)
    # Codex uses its own atomic writer, not Path.write_bytes.
    if name == 'openai_codex':
        import os
        replace = os.replace
        def denied_replace(*args):
            if '_raw_' in Path(args[1]).name:
                raise PermissionError('offline Codex raw commit fault')
            return replace(*args)
        from infini_local.services import codex_image_backend
        monkeypatch.setattr(codex_image_backend.os, 'replace', denied_replace)
    monkeypatch.setattr(generation, 'IMAGE_BACKEND', name)
    monkeypatch.setattr(generation, 'SPRITE_RETRIES', 2)
    data = {'id': 'raw-owner-fault', 'visual': {'imagePrompt': 'one isolated brass round fixture'}}
    result = generation.maybe_generate_sprite(data)
    assert result['visual']['spriteStatus'] == 'failed'
    assert result['visual']['spritePath'] == result['visual']['spriteUrl'] == result['visual']['spriteRawPath'] == ''
    assert result['debug']['itemSpriteFailurePhase'] == 'backend'
    assert len([url for url, payload in requests if not url.endswith('/view?filename=remote-fixture.png&subfolder=&type=output')]) == 1
    assert not list(root.glob('*.png'))

@pytest.mark.parametrize('key,content,expected_calls', [
    ('path', 'denied', 1), ('file', 'missing', 1),
    ('filename', 'directory', 1), ('output_path', 'denied', 1),
    ('path', 'readable', 1), ('file', 'malformed_then_valid', 2),
    ('path', 'malformed', 3),
])
def test_sdcpp_local_response_read_failure_never_retries_or_substitutes_art(
    offline, monkeypatch, tmp_path, key, content, expected_calls,
):
    root, _ = offline
    source = tmp_path / 'provider.png'
    raw = png((210, 100, 20))
    if content == 'directory':
        source.mkdir()
    elif content != 'missing':
        source.write_bytes(raw)
    read_bytes = Path.read_bytes

    def read(path):
        if path == source and content == 'denied':
            raise PermissionError(13, 'offline provider source read denied', str(path))
        return read_bytes(path)

    requests = []

    def response(req, **kwargs):
        requests.append(json.loads(req.data))
        if content == 'malformed' or content == 'malformed_then_valid' and len(requests) == 1:
            source.write_bytes(b'not an image: offline provider content')
        elif content == 'malformed_then_valid':
            source.write_bytes(raw)
        result = Response(json.dumps({key: str(source)}).encode('utf-8'))
        result.headers = {'Content-Type': 'application/json'}
        return result

    monkeypatch.setattr(Path, 'read_bytes', read)
    monkeypatch.setattr(backend, 'urlopen_no_redirect', response)
    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'auto')
    monkeypatch.setattr(backend, 'zimage_positive_only_enabled', lambda: False)
    monkeypatch.setattr(generation, 'SPRITE_RETRIES', 2)
    terminal_io = content in {'denied', 'missing', 'directory'}
    data = {'id': 'literal_local_response', 'visual': {
        'imagePrompt': 'one isolated amber ring fixture', 'negativePrompt': 'literal negative',
    }}
    result = generation.maybe_generate_sprite(data)
    assert len(requests) == expected_calls, 'local source I/O consumed transport/quality retry budget'
    assert all(row.get('seed') == 731 for row in requests)
    assert all(row.get('negative_prompt') == 'literal negative' for row in requests)
    if terminal_io:
        visual = result['visual']
        assert visual['spriteStatus'] == 'failed'
        assert visual['spritePath'] == visual['spriteUrl'] == visual['spriteRawPath'] == ''
        assert result['debug']['itemSpriteFailurePhase'] == 'backend'
        assert not list(root.glob('*.png'))
    elif content != 'malformed':
        assert result['visual']['spriteStatus'] == 'generated'
        assert asset_files.is_complete_png_file(result['visual']['spritePath'])
        if expected_calls == 2:
            assert requests[1]['prompt'] != requests[0]['prompt']
    else:
        assert result['visual']['spriteStatus'] == 'failed'
    diagnostics = json.loads(result['debug']['itemSpriteDiagnostics'])
    private = Path(diagnostics['directory'])
    assert private.is_relative_to(root) and private.parent.name == 'diagnostics'
    for raw in private.rglob('*.png'):
        assert asset_sync_service.find_asset_file(raw.name, sprite_dir=root, world_recipes_dir=root / 'world-recipes') is None
    assert generation.IMAGE_GENERATION_GATE._semaphore.acquire(blocking=False)
    generation.IMAGE_GENERATION_GATE._semaphore.release()


@pytest.mark.parametrize('kind,returned_url', [
    ('sdcpp', False), ('sdcpp', True), ('image_api', False), ('image_api', True),
    ('binary_get', False),
])
def test_image_dripping_body_deadline_releases_gate_without_retry_or_dev_art(
    offline, monkeypatch, kind, returned_url,
):
    import threading
    from http.server import BaseHTTPRequestHandler
    from urllib import request as urlrequest

    from infini_local.core import http_io

    root, _ = offline
    raw = png((210, 100, 20))
    wire_calls, deadlines = [], []
    body_started = threading.Event()
    stop = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def reply(self, contents, ctype, drip):
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(contents)))
            self.end_headers()
            body_started.set()
            try:
                for index in range(0, len(contents), 8 if drip else len(contents)):
                    self.wfile.write(contents[index:index + (8 if drip else len(contents))])
                    self.wfile.flush()
                    if drip and stop.wait(0.01):
                        break
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            wire_calls.append(('POST', self.path, payload))
            healthy = 'healthy' in payload['prompt']
            if returned_url:
                image_url = f'http://127.0.0.1:{server.server_port}/' + ('healthy.png' if healthy else 'image.png')
                self.reply(json.dumps({'data': [{'url': image_url}]}).encode(), 'application/json', False)
            else:
                self.reply(raw, 'image/png', not healthy)

        def do_GET(self):
            wire_calls.append(('GET', self.path, None))
            self.reply(raw, 'image/png', not self.path.startswith('/healthy'))

    with loopback_server(Handler) as server:
        server.daemon_threads = True
        url = f'http://127.0.0.1:{server.server_port}'
        # Restore real loopback HTTP, overriding only the offline fixture seam.
        monkeypatch.setenv('NO_PROXY', '127.0.0.1')
        monkeypatch.setenv('no_proxy', '127.0.0.1')
        monkeypatch.setattr(backend.urlrequest, 'urlopen', urlrequest.build_opener(urlrequest.ProxyHandler({})).open)

        def real_open(req, *, deadline):
            deadlines.append(deadline)
            return http_io.urlopen_no_redirect(req, deadline=deadline)

        monkeypatch.setattr(backend, 'urlopen_no_redirect', real_open, raising=False)
        monkeypatch.setattr(backend, 'SDCPP_SERVER_URL', url)
        monkeypatch.setattr(backend, 'SDCPP_SERVER_REQUEST_TIMEOUT', 0.08)
        monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'auto')
        monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', url)
        monkeypatch.setattr(backend, 'IMAGE_API_KEY', 'offline-not-a-secret')
        monkeypatch.setattr(backend, 'IMAGE_API_PATH', '/images/generations')
        monkeypatch.setattr(backend, 'IMAGE_API_TIMEOUT', 0.08)
        monkeypatch.setattr(generation, 'IMAGE_BACKEND', kind)
        monkeypatch.setattr(generation, 'SPRITE_RETRIES', 2)
        try:
            started = time.monotonic()
            if kind == 'binary_get':
                with pytest.raises(http_io.HttpDeadlineExceeded):
                    backend.http_binary_get(url + '/image.png', timeout=0.08)
            else:
                data = {'id': 'deadline_fixture', 'visual': {'imagePrompt': 'one isolated amber deadline fixture'}}
                result = generation.maybe_generate_sprite(data)
                visual = result['visual']
                assert visual['spriteStatus'] == 'failed', 'socket-idle timeout adopted a trickling image'
                assert visual['spritePath'] == visual['spriteUrl'] == visual['spriteRawPath'] == ''
                assert result['debug']['itemSpriteFailurePhase'] == 'backend'
                assert len([row for row in wire_calls if row[0] == 'POST']) == 1
                assert not list(root.glob('*.png'))
            elapsed = time.monotonic() - started
            assert body_started.is_set() and elapsed < 0.6
            assert deadlines and len(set(deadlines)) == 1, 'POST and returned-URL reads reset the logical image budget'
            assert generation.IMAGE_GENERATION_GATE._semaphore.acquire(blocking=False)
            generation.IMAGE_GENERATION_GATE._semaphore.release()
            # A real healthy sibling can still use the released admission slot.
            if kind == 'binary_get':
                assert backend.http_binary_get(url + '/healthy.png', timeout=1) == raw
            else:
                healthy = generation.maybe_generate_sprite({'id': 'healthy', 'visual': {'imagePrompt': 'one isolated healthy amber fixture'}})
                assert healthy['visual']['spriteStatus'] == 'generated'
                assert asset_files.is_complete_png_file(healthy['visual']['spritePath'])
        finally:
            stop.set()


@pytest.mark.parametrize('overall_timeout', [0.025, 0.6], ids=['whole-budget-expired', 'advisory-only-expired'])
def test_lora_catalog_subdeadline_does_not_cancel_remaining_image_budget(offline, monkeypatch, tmp_path, overall_timeout):
    import threading
    from http.server import BaseHTTPRequestHandler

    from infini_local.core import http_io

    raw = png((210, 100, 20))
    release, entered = threading.Event(), threading.Event()
    posts, outer_deadlines, post_deadlines = [], [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', '2')
            self.end_headers()
            entered.set()
            release.wait(2)
            try:
                self.wfile.write(b'[]')
            except OSError:
                pass

        def do_POST(self):
            posts.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with loopback_server(Handler) as server:
        server.daemon_threads = True
        actual_catalog_get = backend.http_json_get

        def short_catalog(url, timeout, *, deadline):
            outer_deadlines.append(deadline)
            # Scale only the advisory 5s subbudget; actual socket/read/deadline code runs.
            return actual_catalog_get(url, timeout=min(timeout, 0.08), deadline=deadline)

        def open_request(req, *, deadline):
            if req.get_method() == 'POST':
                post_deadlines.append(deadline)
            return http_io.urlopen_no_redirect(req, deadline=deadline)

        monkeypatch.setenv('NO_PROXY', '127.0.0.1')
        monkeypatch.setenv('no_proxy', '127.0.0.1')
        monkeypatch.setattr(backend, 'http_json_get', short_catalog)
        monkeypatch.setattr(backend, 'urlopen_no_redirect', open_request)
        monkeypatch.setattr(backend, 'SDCPP_SERVER_URL', f'http://127.0.0.1:{server.server_port}')
        monkeypatch.setattr(backend, 'SDCPP_SERVER_REQUEST_TIMEOUT', overall_timeout)
        monkeypatch.setattr(backend, '_effective_sdcpp_lora_prompt_tags', lambda: '<lora:fixture:1>')
        private = tmp_path / 'private'
        private.mkdir()
        try:
            if overall_timeout < 0.08:
                with pytest.raises(http_io.HttpDeadlineExceeded):
                    backend.generate_sdcpp_server('literal fixture', '', 'budget', output_dir=private)
                assert not posts and not list(private.iterdir())
            else:
                path = backend.generate_sdcpp_server('literal fixture', '', 'budget', output_dir=private)
                assert len(posts) == 1
                assert Path(path).read_bytes() == raw
                assert post_deadlines == outer_deadlines, 'continuation must not reset the original image budget'
            # A whole deadline may expire before the server thread accepts GET. The
            # refusal/no-POST/no-file oracle above still proves the total-budget path;
            # handler entry is required only for the advisory-timeout continuation.
            if overall_timeout >= 0.08:
                assert entered.is_set()
        finally:
            release.set()


@pytest.mark.parametrize('kind,expected_calls', [('sdcpp', 3), ('image_api', 2)])
def test_image_negotiation_closes_rejected_http_response_bodies(offline, monkeypatch, kind, expected_calls):
    from email.message import Message
    from urllib.error import HTTPError

    errors = []

    def rejected(req, **kwargs):
        response = Response(b'explicit offline rejected provider body')
        code = 400 if kind == 'image_api' and not errors else 500
        error = HTTPError(req.full_url, code, 'offline response rejection', Message(), response)
        errors.append(error)  # Keep the exception alive: closure must not rely on GC.
        raise error

    monkeypatch.setattr(backend, 'urlopen_no_redirect', rejected)
    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'auto')
    monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', 'https://offline.invalid')
    monkeypatch.setattr(backend, 'IMAGE_API_KEY', 'offline-fixture-not-a-secret')
    adapter = backend.generate_sdcpp_server if kind == 'sdcpp' else backend.generate_image_api
    from infini_local.core.images.errors import ImageBackendError
    with pytest.raises(ImageBackendError) as failed:
        adapter('literal prompt', 'literal negative', 'http_error_owner')
    assert failed.value.category == 'provider_rejected' and failed.value.retryable is True
    assert '500' in str(failed.value)
    assert len(errors) == expected_calls
    assert all(error.closed for error in errors), 'adapter leaked a rejected HTTP body across negotiation'


@pytest.mark.parametrize('seed', [0, 731, -1])
def test_private_output_ownership_never_becomes_a_seed_input(adapter_transport, monkeypatch, tmp_path, seed):
    root, requests, raw = adapter_transport
    monkeypatch.setattr(backend, 'SDCPP_SEED', seed)
    one = tmp_path / 'private-one'
    two = tmp_path / 'private-two'
    one.mkdir()
    two.mkdir()
    for owner in (one, two):
        backend.generate_sdcpp('authored prompt', 'authored negative', 'same_logical_id', 32, output_dir=owner)
    assert [payload['seed'] for url, payload in requests] == ([seed] * 2 if seed >= 0 else [91023] * 2)
    assert [payload['prompt'] for url, payload in requests] == ['authored prompt'] * 2
    assert one != two and sorted(path.name for path in one.iterdir()) == sorted(path.name for path in two.iterdir())

@pytest.mark.parametrize('layout', ['cutout', 'strip'])
def test_vfx_comfy_placeholder_preserves_the_accepted_nonce_digest_calls(adapter_transport, monkeypatch, layout):
    import hashlib
    from types import SimpleNamespace

    from infini_local.pipelines.visual.assets import build_visual_asset_plan
    from tests.generator.vfx_image_fixtures import _data, _request
    root, requests, raw = adapter_transport
    nonce = '0123456789abcdef0123456789abcdef'
    monkeypatch.setattr(generation.uuid, 'uuid4', lambda: SimpleNamespace(hex=nonce))
    monkeypatch.setattr(generation, 'IMAGE_BACKEND', 'comfyui')
    monkeypatch.setattr(generation, 'SPRITE_RETRIES', 1)
    downloads = []

    def corrupt_then_valid(req, **kwargs):
        downloads.append(req.full_url)
        return Response(b'corrupt Comfy image content' if len(downloads) == 1 else raw)

    monkeypatch.setattr(backend, 'urlopen_no_redirect', corrupt_then_valid)
    data = _data([_request('grain', layout=layout)])
    job = next(row for row in build_visual_asset_plan(data) if row['role'] == 'vfx:grain')
    result = generation.generate_visual_asset(data, 'vfx:grain', job['prompt'], job['negativePrompt'], job['assetId'], 32, processing_role='vfx_' + layout)
    assert result[3] == 'generated'
    prompts = [payload['prompt']['node']['inputs'] for url, payload in requests if url.endswith('/prompt')]
    expected_ids = ['infini_vfx_job_' + hashlib.sha256(f"{job['assetId']}\0{nonce}\0{attempt}".encode('utf-8')).hexdigest() for attempt in range(2)]
    assert [row['logical_id'] for row in prompts] == expected_ids
    assert [row['seed'] for row in prompts] == [91023, 91023]
    assert all(row['negative'] == job['negativePrompt'] for row in prompts)
    assert prompts[0]['text'].endswith(generation.normalize_asset_prompt(data, 'vfx_' + layout, job['prompt'], 32))
    assert prompts[1]['text'] != prompts[0]['text']
    assert len(downloads) == 2

@pytest.mark.parametrize("configured_seed", [0, 731])
def test_real_adapter_retry_keeps_raw_evidence_unique_and_configured_seeds(offline_backend, monkeypatch, tmp_path, configured_seed):
    """Execute the adapter/request decoder; urlopen returns authored offline bytes."""
    backend = image_backend_pipeline
    # Hydrate ordinary item/entity producers with the same offline fixture seam.
    data = visual_sprite_generation.maybe_generate_visual_assets(_data([_request("band", layout="strip")]))
    requests = []
    all_raw_paths = []
    fixtures = [b"offline corrupt first-attempt PNG", b"offline corrupt second-attempt PNG"]
    image = Image.new("RGBA", (64, 64), (255, 0, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 16, 63, 23), fill=(210, 100, 20, 144))
    draw.rectangle((48, 16, 63, 23), fill=(30, 90, 210, 144))
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    fixtures.append(stream.getvalue())

    class FixtureResponse(io.BytesIO):
        headers = {"Content-Type": "image/png"}

    def offline_urlopen(request, **kwargs):
        requests.append(json.loads(request.data))
        return FixtureResponse(fixtures[len(requests) - 1])

    original_adapter = backend.generate_sdcpp

    def real_adapter(prompt, negative, asset_id, canvas, *, output_dir=None):
        path = original_adapter(prompt, negative, asset_id, canvas, output_dir=output_dir)
        all_raw_paths.append(Path(path))
        return path

    monkeypatch.setattr(backend, "SPRITE_DIR", tmp_path)
    monkeypatch.setattr(backend, "ensure_sdcpp_server", lambda: True)
    monkeypatch.setattr(backend, "_effective_sdcpp_lora_prompt_tags", lambda: "")
    monkeypatch.setattr(backend, "urlopen_no_redirect", offline_urlopen)
    monkeypatch.setattr(backend, "SDCPP_SEED", configured_seed)
    monkeypatch.setattr(backend, "SDCPP_SERVER_TXT2IMG_PATHS", ["/sdapi/v1/txt2img"])
    monkeypatch.setattr(backend, "SDCPP_SERVER_PAYLOAD_STYLE", "a1111")
    monkeypatch.setattr(visual_sprite_generation, "generate_sdcpp", real_adapter)
    monkeypatch.setattr(visual_sprite_generation, "SPRITE_RETRIES", 2)
    job = next(row for row in build_visual_asset_plan(data) if row["role"] == "vfx:band")
    result = visual_sprite_generation.generate_visual_asset(
        data, "vfx:band", job["prompt"], job["negativePrompt"], job["assetId"], job["canvas"],
        processing_role="vfx_strip",
    )
    assert result[3] == "generated", data["debug"]
    assert len(requests) == len(all_raw_paths) == 3
    assert [row["seed"] for row in requests] == [configured_seed] * 3
    attempts = json.loads(data["debug"]["vfx:bandSpriteValidation"])
    assert [row["attempt"] for row in attempts] == [0, 1, 2]
    assert attempts[-1]["validation"]["ok"]
    with Image.open(result[0]) as final:
        assert final.size == (32, 32)
        alpha = final.getchannel("A")
        assert alpha.getbbox() == (0, 8, 32, 12)
        assert alpha.getpixel((0, 8)) == alpha.getpixel((31, 11)) == 144
    assert len({path.name.casefold() for path in all_raw_paths}) == 3, "retry raw filenames alias after the real adapter's 80-character stem projection"
    for index, path in enumerate(all_raw_paths):
        assert path.read_bytes() == fixtures[index]
    data["vfxManifest"]["assets"][0].update(
        spritePath=result[0], spriteUrl=result[1], spriteTechnicalScore=result[2], spriteStatus=result[3],
    )
    report = visual_delivery_gate.visual_delivery_report(data, check_backend_config=False)
    assert report["ok"], report["problems"]

@pytest.fixture
def sdcpp_routes(offline, monkeypatch, tmp_path):
    from infini_local.services.sdcpp_service import SdcppServerState

    monkeypatch.setattr(backend, 'CACHE_DIR', tmp_path / 'routes')
    monkeypatch.setattr(backend, 'SDCPP_SERVER_STATE', SdcppServerState())
    monkeypatch.setattr(backend, 'SDCPP_SERVER_TXT2IMG_PATHS', ['first', '/second', '/last'])
    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'auto')
    monkeypatch.setattr(backend, 'SDCPP_SERVER_URL', 'http://offline.invalid')
    return png((10, 70, 120))


def _posted_style(payload):
    return 'openai' if 'response_format' in payload else 'sdcpp' if 'sample_steps' in payload else 'a1111'


def test_sdcpp_learns_reuses_and_replaces_the_working_route_on_real_http(sdcpp_routes, monkeypatch):
    from http.server import BaseHTTPRequestHandler
    from infini_local.services.sdcpp_service import SdcppServerState
    from infini_local.core import http_io
    from provider_test_support import write_json_response

    posts = []
    working = ('/last', 'openai')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            pair = self.path, _posted_style(payload)
            posts.append((pair, payload))
            if pair != working:
                write_json_response(self, {'error': 'unsupported format'}, status=422)
                return
            write_json_response(self, {'data': [{'b64_json': base64.b64encode(sdcpp_routes).decode()}]})

    def generate(prompt):
        posts.clear()
        path = backend.generate_sdcpp(prompt, 'negative', 'sprite')
        assert Path(path).read_bytes() == sdcpp_routes
        assert all(wire['prompt'].startswith(prompt) for _, wire in posts)
        return [pair for pair, _ in posts]

    monkeypatch.setattr(backend, 'urlopen_no_redirect', http_io.urlopen_no_redirect)
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    monkeypatch.setenv('no_proxy', '127.0.0.1')
    with loopback_server(Handler) as server:
        monkeypatch.setattr(backend, 'SDCPP_SERVER_URL', f'http://127.0.0.1:{server.server_port}')
        cold = [(path, style) for path in ('/first', '/second', '/last') for style in ('a1111', 'sdcpp', 'openai')]
        assert generate('fresh') == cold
        assert generate('warm') == [working]
        monkeypatch.setattr(backend, 'SDCPP_SERVER_STATE', SdcppServerState())
        assert generate('restart') == [working]
        previous, working = working, ('/second', 'sdcpp')
        assert generate('changed') == [previous, *cold[:5]]
        assert backend.sdcpp_debug_snapshot(False, probe_server=False)['lastTxt2Img'] == {
            'outcome': 'delivered', 'attempts': 6, 'pathIndex': 2, 'style': 'sdcpp', 'preference': 'recovered'}
        assert generate('again') == [working]
        assert backend.sdcpp_debug_snapshot(False, probe_server=False)['lastTxt2Img']['preference'] == 'reused'
        monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'openai')
        working = ('/last', 'openai')
        assert generate('explicit') == cold[2::3]
        assert generate('explicit again') == [working]


def test_sdcpp_preferences_are_scoped_deduplicated_and_never_contain_request_text(sdcpp_routes, monkeypatch):
    from urllib.error import HTTPError

    requests = []
    def serve(req, *, deadline):
        requests.append((req.full_url, deadline, json.loads(req.data)['seed']))
        if '/first' in req.full_url:
            raise HTTPError(req.full_url, 404, 'missing', {}, Response(b'private-response'))
        return Response(sdcpp_routes)

    monkeypatch.setattr(backend, 'urlopen_no_redirect', serve)
    monkeypatch.setattr(backend, 'SDCPP_SERVER_TXT2IMG_PATHS', ['first', '/first', '/second?key=private-value'])
    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'sdcpp')
    def generate():
        requests.clear()
        assert backend.generate_sdcpp('private-prompt', '', 'fixture')
        assert len({deadline for _, deadline, _ in requests}) == 1
        assert all(seed == 731 for _, _, seed in requests)
        return [url.split('/')[-1].split('?')[0] for url, _, _ in requests]

    assert generate() == ['first', 'second']
    assert generate() == ['second']
    for name, value in (('SDCPP_SERVER_URL', 'http://elsewhere.invalid'),
                        ('SDCPP_MODEL', 'other-model.gguf'),
                        ('SDCPP_SERVER_TXT2IMG_PATHS', ['first', '/third', '/second'])):
        monkeypatch.setattr(backend, name, value)
        assert generate()[0] == 'first'
    files = [p for p in backend.CACHE_DIR.rglob('*') if p.is_file()]
    assert files
    saved = ''.join(str(p.name) + p.read_text() for p in files)
    assert all(text not in saved for text in ('private-', 'invalid', 'gguf', '/second'))


def test_sdcpp_corrupt_image_and_missing_image_do_not_become_preferred(sdcpp_routes, monkeypatch):
    requests = []
    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'a1111')
    # Missing image negotiates another shape. A corrupt raw delivery belongs
    # to the stage's bounded technical retry and remains private.
    def serve(req, **kwargs):
        requests.append(req.full_url.split('/')[-1])
        if len(requests) == 1:
            reply = Response(b'{}')
            reply.headers = {'Content-Type': 'application/json'}
            return reply
        return Response(b'bad bytes') if len(requests) == 2 else Response(sdcpp_routes)

    monkeypatch.setattr(backend, 'urlopen_no_redirect', serve)
    assert Path(backend.generate_sdcpp('a', '', 'broken')).read_bytes() == b'bad bytes'
    assert requests == ['first', 'second']
    assert backend.sdcpp_debug_snapshot(False, probe_server=False)['lastTxt2Img']['outcome'] == 'invalid_image'
    assert Path(backend.generate_sdcpp('b', '', 'good')).read_bytes() == sdcpp_routes
    assert requests == ['first', 'second', 'first']


def test_sdcpp_transient_rejection_survives_later_missing_routes(sdcpp_routes, monkeypatch):
    from urllib.error import HTTPError
    from infini_local.core.images.errors import ImageBackendError
    requests = []
    status = 200
    def serve(req, **kwargs):
        name = req.full_url.split('/')[-1]
        requests.append(name)
        code = status if name == 'second' else 404
        if code != 200:
            raise HTTPError(req.full_url, code, 'rejected', {}, Response(b'error'))
        return Response(sdcpp_routes)
    monkeypatch.setattr(backend, 'urlopen_no_redirect', serve)
    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'sdcpp')
    assert backend.generate_sdcpp('cold', '', 'fixture')
    requests.clear()
    status = 503
    with pytest.raises(ImageBackendError, match='503') as error:
        backend.generate_sdcpp('retry', '', 'fixture')
    assert error.value.retryable
    assert requests == ['second', 'first', 'last']
    for status in (401, 403, 429):
        requests.clear()
        with pytest.raises(ImageBackendError, match=str(status)) as error:
            backend.generate_sdcpp('stop', '', 'fixture')
        assert requests == ['second'] and error.value.retryable == (status == 429)


def test_sdcpp_late_completion_cannot_replace_newer_route(sdcpp_routes, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from urllib.error import HTTPError

    entered, release = threading.Event(), threading.Event()
    calls = []

    def serve(req, **kwargs):
        prompt = json.loads(req.data)['prompt']
        name = req.full_url.split('/')[-1]
        calls.append((prompt, name))
        if prompt == 'older':
            entered.set()
            assert release.wait(5)
        elif name != 'second':
            raise HTTPError(req.full_url, 404, 'missing', {}, Response(b'no'))
        return Response(sdcpp_routes)

    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'a1111')
    monkeypatch.setattr(backend, 'urlopen_no_redirect', serve)
    with ThreadPoolExecutor(max_workers=2) as pool:
        older = pool.submit(backend.generate_sdcpp, 'older', '', 'older')
        try:
            assert entered.wait(5)
            newer = pool.submit(backend.generate_sdcpp, 'newer', '', 'newer')
            assert Path(newer.result(timeout=5)).read_bytes() == sdcpp_routes
        finally:
            release.set()
        assert Path(older.result(timeout=5)).read_bytes() == sdcpp_routes
    assert backend.sdcpp_debug_snapshot(False, probe_server=False)['lastTxt2Img']['pathIndex'] == 2
    assert backend.generate_sdcpp('next', '', 'next')
    assert calls == [('older', 'first'), ('newer', 'first'), ('newer', 'second'), ('next', 'second')]


@pytest.mark.parametrize('bad_cache', [b'{', b'{"pathIndex":2,"style":"openai"}', b'{"pathIndex":-1,"style":"sdcpp"}'])
def test_sdcpp_receipts_cannot_add_routes_or_break_generation(sdcpp_routes, monkeypatch, bad_cache):
    from infini_local.services.sdcpp_service import SdcppServerState
    from urllib.error import HTTPError

    calls = []
    def serve(req, **kwargs):
        name = req.full_url.split('/')[-1]
        calls.append((name, _posted_style(json.loads(req.data))))
        if name != 'second':
            raise HTTPError(req.full_url, 404, 'missing', {}, Response(b'missing'))
        return Response(sdcpp_routes)

    monkeypatch.setattr(backend, 'SDCPP_SERVER_PAYLOAD_STYLE', 'sdcpp')
    monkeypatch.setattr(backend, 'urlopen_no_redirect', serve)
    assert backend.generate_sdcpp('a', '', 'a')
    receipt, = backend.CACHE_DIR.rglob('*.json')
    receipt.write_bytes(bad_cache)
    monkeypatch.setattr(backend, 'SDCPP_SERVER_STATE', SdcppServerState())
    assert backend.generate_sdcpp('b', '', 'b')
    assert calls == [('first', 'sdcpp'), ('second', 'sdcpp')] * 2
    # A filesystem failure publishing a hint must not cost another model call.
    monkeypatch.setattr(backend, 'CACHE_DIR', receipt)
    assert backend.generate_sdcpp('c', '', 'c')
    assert backend.generate_sdcpp('d', '', 'd')
    assert calls[4:] == [('first', 'sdcpp'), ('second', 'sdcpp'), ('second', 'sdcpp')]


@pytest.mark.parametrize('status', [403, 404, 503])
@pytest.mark.parametrize('adapter', [backend.generate_sdcpp, backend.generate_image_api])
def test_download_failure_is_not_an_image_format_rejection(sdcpp_routes, monkeypatch, status, adapter):
    from urllib.error import HTTPError
    from infini_local.core.images.errors import ImageBackendError
    calls = []
    def serve(req, **kwargs):
        calls.append(req.get_method())
        if req.get_method() == 'GET':
            raise HTTPError(req.full_url, status, 'download error', {}, Response(b'error'))
        reply = Response(b'{"data":[{"url":"http://offline.invalid/download"}]}')
        reply.headers = {'Content-Type': 'application/json'}
        return reply

    monkeypatch.setattr(backend, 'urlopen_no_redirect', serve)
    monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', 'https://offline.invalid')
    monkeypatch.setattr(backend, 'IMAGE_API_KEY', 'offline-fixture-not-a-secret')
    with pytest.raises(ImageBackendError, match=str(status)) as error:
        adapter('image', '', 'fixture')
    assert calls == ['POST', 'GET']
    assert error.value.retryable == (status == 503)


def test_image_api_can_still_negotiate_post_without_logging_private_content(offline, monkeypatch):
    from urllib.error import HTTPError

    requests, events = [], []
    image = png((7, 42, 56))

    def serve(req, *, deadline):
        requests.append((json.loads(req.data), deadline))
        if len(requests) == 1:
            raise HTTPError(req.full_url, 422, 'format', {}, Response(b'private-message'))
        return Response(image)

    monkeypatch.setattr(backend, 'urlopen_no_redirect', serve)
    monkeypatch.setattr(backend, 'log_event', lambda *args: events.append(args))
    monkeypatch.setattr(backend, 'IMAGE_API_BASE_URL', 'https://offline.invalid')
    monkeypatch.setattr(backend, 'IMAGE_API_PATH', '/generate?key=private-value')
    monkeypatch.setattr(backend, 'IMAGE_API_KEY', 'offline-fixture-not-a-secret')
    path = backend.generate_image_api('private-prompt', '', 'fixture')
    assert Path(path).read_bytes() == image
    (first, original), (second, retry) = requests
    assert original == retry
    assert first == {**second, 'response_format': 'b64_json'} and 'response_format' not in second
    assert second['prompt'] == 'private-prompt'
    assert events and 'private-' not in str(events)
