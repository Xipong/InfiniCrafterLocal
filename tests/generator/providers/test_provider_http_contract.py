"""Offline HTTP ingress, diagnostics/asset routes, and actual provider JSON bytes."""
from __future__ import annotations

from dataclasses import dataclass, field
from email.message import Message
import gzip
import io
import json
from pathlib import Path
import socket
import threading
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse

import pytest
from provider_test_support import deliverable_recipe, endpoint_options
from tests.generator.providers.test_provider_transport_contract import loopback_transport  # noqa: F401 - imported pytest fixture

from infini_local.pipelines.transport import client as transport
from infini_local.storage import world_storage
from infini_local.web.http_response_helpers import _combine_failure_http_response, _combine_failure_payload
from infini_local.web import server_handler, server_utility_routes, vfx_debug_routes
from infini_local.web.server_handler import JSON_BODY_READ_TIMEOUT_SECONDS, MAX_JSON_BODY_BYTES, Handler
from infini_local.core.asset_files import MAX_ASSET_RESPONSE_BYTES


class ReadProbe(io.BytesIO):
    def __init__(self, body=b"", *, forbidden=False, timeout=False):
        super().__init__(body)
        self.forbidden, self.timeout, self.read_calls = forbidden, timeout, 0

    def read(self, size=-1):
        self.read_calls += 1
        if self.forbidden:
            raise AssertionError("unexpected body read")
        if self.timeout:
            raise socket.timeout("simulated read timeout")
        return super().read(size)


@dataclass
class Connection:
    timeout: float | None = None
    set_calls: list = field(default_factory=list)

    def gettimeout(self):
        return self.timeout

    def settimeout(self, value):
        self.timeout = value
        self.set_calls.append(value)


@dataclass
class Capture:
    code: int | None = None
    payload: Any = None
    called: int = 0
    headers: dict = field(default_factory=dict)
    wfile: io.BytesIO = field(default_factory=io.BytesIO)

    def json(self, payload):
        self.json_status(200, payload)

    def json_status(self, status, payload):
        self.code, self.payload = status, payload
        self.called += 1

    def json_error(self, status, code, message=""):
        self.json_status(status, {"error": code, "message": str(message)})

    def send_error(self, status, *args, **kwargs):
        self.json_error(status, f"http_{status}")

    def send_response(self, status):
        self.code = status

    def send_header(self, name, value):
        self.headers[str(name)] = str(value)

    def end_headers(self):
        pass


class UtilityProbe:
    def handle_get(self, handler, path):
        route = urlparse(path).path.removeprefix("/")
        if route not in {"get_asset", "health"}:
            return False
        handler.json({"ok": True, "route": route})
        return True

    def handle_post(self, *args):
        return False


def boundary_handler(monkeypatch, *, path="/combine", body=b"{}", length=None, address="127.0.0.1", internal_error=False, utility=None, event_logger=None):
    capture = Capture()
    endpoint = SimpleNamespace(handle_combine_request=(
        lambda *_args, **_kw: (_ for _ in ()).throw(ValueError("internal invariant failed"))
        if internal_error else _kw["json"]({"ok": True, "route": "combine"})))
    monkeypatch.setattr(server_handler, "combine_endpoint", endpoint)
    monkeypatch.setattr(server_handler, "utility_routes", utility if utility is not None else UtilityProbe())
    monkeypatch.setattr(server_handler, "log_event", event_logger or (lambda *_a, **_k: None))
    handler = Handler.__new__(Handler)
    handler.path, handler.client_address = path, (address, 1234)
    handler.headers = {"Content-Length": str(length if length is not None else len(body)), "Host": "127.0.0.1:5055"}
    handler.server = SimpleNamespace(server_port=5055)
    handler.rfile = body if isinstance(body, ReadProbe) else ReadProbe(body)
    handler.wfile, handler.connection = io.BytesIO(), Connection()
    for name in ("json", "json_status", "json_error", "send_error"):
        setattr(handler, name, getattr(capture, name))
    return handler, capture


@pytest.mark.parametrize("path", ["/combine", "/debug/vfx"])
@pytest.mark.parametrize("headers", [
    {"Origin": "https://untrusted.example"}, {"Origin": "null"},
    {"Sec-Fetch-Site": "cross-site"}, {"Host": "rebound.example:5055"},
])
def test_local_generation_mutations_reject_foreign_browser_origins(monkeypatch, path, headers):
    body = ReadProbe(b"{}", forbidden=True)
    handler, capture = boundary_handler(monkeypatch, path=path, body=body, length=2)
    handler.headers.update(headers)
    handler.do_POST()
    assert capture.code == 403
    assert body.read_calls == 0


def utility_routes(root, monkeypatch):
    for name in ("ROOT", "CACHE_DIR", "SPRITE_DIR", "WORLD_RECIPES_DIR"):
        monkeypatch.setattr(server_utility_routes, name, root)
    monkeypatch.setattr(server_utility_routes, "APP_VERSION", "test")
    monkeypatch.setattr(server_utility_routes, "cleanup_server_process", lambda *_: None)
    return server_utility_routes


@pytest.mark.parametrize("headers", [
    [("Content-Length", "2"), ("Content-Length", "2")],
    [("Content-Length", "2"), ("Content-Length", "3")],
    [("Transfer-Encoding", "chunked")],
    [("Transfer-Encoding", "identity"), ("Content-Length", "2")],
    [("Content-Length", "+2")], [("Content-Length", "0_2")],
])
def test_ambiguous_request_framing_never_reaches_combine(monkeypatch, headers):
    body = ReadProbe(b"{}", forbidden=True)
    handler, capture = boundary_handler(monkeypatch, body=body, length=2)
    handler.headers = Message()
    handler.headers["Host"] = "127.0.0.1:5055"
    handler.server = SimpleNamespace(server_port=5055)
    for key, value in headers:
        handler.headers[key] = value
    handler.do_POST()
    assert capture.code == 400 and capture.payload["error"] == "invalid_json"
    assert body.read_calls == 0


@pytest.mark.parametrize("method,path,address,status,payload,reads", [
    pytest.param("GET", "/get_asset?name=foo.png", "198.51.100.20", 200, {"ok": True, "route": "get_asset"}, 0, id="remote-asset"),
    pytest.param("GET", "/shutdown", "198.51.100.20", 403, "loopback_only", 0, id="remote-control"),
    pytest.param("POST", "/shutdown?force=1", "198.51.100.20", 403, "loopback_only", 0, id="remote-post-control"),
    pytest.param("POST", "/combine", "203.0.113.10", 403, "loopback_only", 0, id="remote-post-no-read"),
    pytest.param("POST", "/missing", "127.0.0.1", 404, None, 0, id="unknown-post-no-read"),
    pytest.param("POST", "/combine", "::ffff:127.0.0.1", 200, {"ok": True, "route": "combine"}, 1, id="mapped-loopback"),
])
def test_ingress_route_authority_precedes_body_read(monkeypatch, method, path, address, status, payload, reads):
    body = ReadProbe(b"{}", forbidden=not reads)
    handler, capture = boundary_handler(monkeypatch, path=path, body=body, length=2, address=address)
    getattr(handler, "do_" + method)()
    assert capture.code == status
    if isinstance(payload, dict):
        assert capture.payload == payload
    elif payload:
        assert capture.payload["error"] == payload
    assert body.read_calls == reads


@pytest.mark.parametrize("body,length,status,error,reads,timeout,internal", [
    pytest.param(body, len(body), 400, "invalid_json", 1, False, False, id=label)
    for label, body in [("array", b"[]"), ("null", b"null"), ("nan", b'{"value":NaN}'),
        ("duplicate-key", b'{"value":1,"value":2}'), ("invalid-utf8", b'{"value":"\xff"}'),
        ("excessive-nesting", b'{"value":' + b'[' * 10000 + b'0' + b']' * 10000 + b'}')]
] + [
    pytest.param(b"{}", 8, 400, "invalid_json", 2, False, False, id="early-eof"),
    pytest.param(b"", MAX_JSON_BODY_BYTES + 1, 413, "request_too_large", 0, False, False, id="oversized-no-read"),
    pytest.param(b"", -1, 400, "invalid_json", 0, False, False, id="negative-length-no-read"),
    pytest.param(b"", 6, 408, "request_timeout", 1, True, False, id="bounded-timeout"),
    pytest.param(b"{}", 2, 500, "internal_error", 1, False, True, id="internal-value-error-not-json"),
])
def test_post_body_validation_has_bounded_exact_failure(monkeypatch, body, length, status, error, reads, timeout, internal):
    stream = ReadProbe(body, forbidden=not reads, timeout=timeout)
    handler, capture = boundary_handler(monkeypatch, body=stream, length=length, internal_error=internal)
    handler.do_POST()
    assert capture.code == status
    assert capture.payload["error"] == error
    assert stream.read_calls == reads
    if timeout:
        assert handler.connection.set_calls == [JSON_BODY_READ_TIMEOUT_SECONDS, None]


@pytest.mark.parametrize("cache_only", [False, True])
@pytest.mark.parametrize("cache_hit", [False, True])
def test_gzip_combine_preserves_entire_payload_before_cache_and_generation(monkeypatch, cache_only, cache_hit):
    from infini_local.services import combine_endpoint
    from infini_local.storage.world_recipe_runtime import recipe_key

    # Repeated source is intentionally unequal between direct/effective and
    # fingerprint projections. No alias assumption may erase either observation.
    source = "const string text = \"Тест { }\";\n" * 30000
    payload = {"worldId": 7, "cacheOnly": cache_only,
               "itemA": {"type": 1, "name": "Тест", "directProjectileRaw": {"source": source, "value": None},
                         "effectiveProjectileRaw": {"source": source, "value": 0},
                         "fingerprint": {"directProjectileRaw": {"source": source, "value": False}}},
               "itemB": {"type": 2, "name": "B", "values": [None, 0, False, 0, None]}}
    original = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    encoded = gzip.compress(original, compresslevel=1)
    assert len(original) > MAX_JSON_BODY_BYTES > len(encoded)
    handler, capture = boundary_handler(monkeypatch, body=encoded)
    handler.headers["Content-Encoding"] = "gzip"
    # Keep the real endpoint owner and verify the decoded object reaches both
    # consumers, including cache-only requests that must never start generation.
    monkeypatch.setattr(server_handler, "combine_endpoint", combine_endpoint)
    seen = []
    expected_key = recipe_key(payload["itemA"], payload["itemB"], "7")

    def lookup(value):
        assert json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode() == original
        assert recipe_key(value["itemA"], value["itemB"], "7") == expected_key
        seen.append("cache")
        return expected_key, {"id": "cached-result"} if cache_hit else None

    def generate(value):
        assert json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode() == original
        seen.append("generate")
        return {"id": "test-result"}

    monkeypatch.setattr(server_handler.combine_pipeline, "combine_cache_lookup", lookup)
    monkeypatch.setattr(server_handler.combine_pipeline, "combine", generate)
    monkeypatch.setattr(server_handler, "sanitize_recipe_for_delivery", lambda value: value)
    monkeypatch.setattr(server_handler, "trace_event", lambda *_a, **_kw: None)
    monkeypatch.setattr(server_handler.generation_debug, "clear_combine_failure", lambda *_: None)
    handler.do_POST()
    assert capture.code == (404 if cache_only and not cache_hit else 200)
    assert seen == (["cache"] if cache_only or cache_hit else ["cache", "generate"])


@pytest.mark.parametrize("case", ["truncated", "checksum", "trailing", "second-member", "empty",
                                  "duplicate-json-key", "non-object", "non-finite", "invalid-utf8"])
def test_gzip_combine_rejects_invalid_stream_and_strict_json(monkeypatch, case):
    body = gzip.compress(b"{}")
    if case == "truncated":
        body = body[:-1]
    elif case == "checksum":
        body = body[:-8] + bytes([body[-8] ^ 1]) + body[-7:]
    elif case == "trailing":
        body += b"trailing"
    elif case == "second-member":
        body += gzip.compress(b"{}")
    elif case == "empty":
        body = b""
    else:
        body = gzip.compress({"duplicate-json-key": b'{"x":1,"x":2}', "non-object": b"[]",
                              "non-finite": b'{"x":NaN}', "invalid-utf8": b'{"x":"\xff"}'}[case])
    handler, capture = boundary_handler(monkeypatch, body=body)
    handler.headers["Content-Encoding"] = "gzip"
    handler.do_POST()
    assert capture.code == 400 and capture.payload["error"] == "invalid_json"


def test_gzip_combine_keeps_compressed_wire_size_bound_before_read(monkeypatch):
    body = ReadProbe(b"", forbidden=True)
    handler, capture = boundary_handler(monkeypatch, body=body, length=MAX_JSON_BODY_BYTES + 1)
    handler.headers["Content-Encoding"] = "gzip"
    handler.do_POST()
    assert capture.code == 413 and body.read_calls == 0


@pytest.mark.parametrize("extra", [0, 1])
def test_gzip_combine_has_independent_exact_decoded_size_bound(monkeypatch, extra):
    monkeypatch.setattr(server_handler, "MAX_COMBINE_DECODED_BODY_BYTES", 1024)
    body = gzip.compress(b'{"x":"' + b"a" * (1016 + extra) + b'"}')
    handler, capture = boundary_handler(monkeypatch, body=body)
    handler.headers["Content-Encoding"] = "gzip"
    handler.do_POST()
    assert capture.code == (413 if extra else 200)


@pytest.mark.parametrize("path,encodings", [
    ("/combine", ["br"]), ("/combine", ["gzip, identity"]), ("/combine", [""]),
    ("/combine", ["gzip", "gzip"]), ("/shutdown", ["gzip"]), ("/debug/vfx", ["gzip"]),
])
def test_unsupported_request_codings_are_rejected_before_read(monkeypatch, path, encodings):
    body = ReadProbe(b"{}", forbidden=True)
    handler, capture = boundary_handler(monkeypatch, path=path, body=body, length=2)
    handler.headers = Message()
    handler.headers["Host"] = "127.0.0.1:5055"
    handler.headers["Content-Length"] = "2"
    for coding in encodings:
        handler.headers["Content-Encoding"] = coding
    handler.do_POST()
    assert capture.code == 400 and body.read_calls == 0


@pytest.mark.parametrize("owner,method,path,accepted", [
    ("utility", "post", "/shutdown?force=1", True), ("utility", "get", "/shutdownAnything", False),
    ("vfx", "get", "/debug/vfx_contract?verbose=1", True), ("vfx", "get", "/debug/vfx_contract_extra", False),
    ("vfx", "post", "/debug/vfx_select?dryRun=1", True), ("vfx", "post", "/debug/vfx_select_extra", False),
])
def test_utility_and_debug_dispatch_use_exact_parsed_route(tmp_path, monkeypatch, owner, method, path, accepted):
    from infini_local.services import combine_endpoint

    monkeypatch.setattr(combine_endpoint, "_GENERATION_ACCEPTING", True)
    routes = utility_routes(tmp_path, monkeypatch) if owner == "utility" else vfx_debug_routes
    monkeypatch.setattr(vfx_debug_routes, "APP_VERSION", "test")
    if method == "post" and owner == "vfx":
        monkeypatch.setattr(routes, "select_manifest", lambda payload: {"payload": payload})
    handler = Capture()
    scheduled, lifecycle = [], []
    if owner == "utility":
        # Keep the delayed callback inside fixture lifetime: module dependencies
        # must not be restored while a background shutdown can still use them.
        monkeypatch.setattr(routes, "threading", SimpleNamespace(Thread=lambda *, target, daemon:
            SimpleNamespace(start=lambda: scheduled.append(target))))
        monkeypatch.setattr(routes, "time", SimpleNamespace(sleep=lambda _: None))
        monkeypatch.setattr(routes, "cleanup_server_process", lambda _state, _log, reason: lifecycle.append(reason))
        handler.server = SimpleNamespace(shutdown=lambda: lifecycle.append("server shutdown"))
    arguments = (handler, path, {"x": 1}) if method == "post" else (handler, path)
    assert getattr(routes, "handle_" + method)(*arguments) is accepted
    assert handler.called == int(accepted)
    if accepted and owner == "utility":
        assert handler.payload is not None and handler.payload["message"] == "shutdown scheduled"
        assert not lifecycle
        assert len(scheduled) == 1
        scheduled[0]()
        assert lifecycle == ["http_shutdown", "server shutdown"]
    elif accepted and method == "get":
        assert handler.payload["ok"] is True and handler.payload["version"] == "test"
        assert handler.payload["schema"] and handler.payload["sampleRuntimeEvents"]
    elif accepted:
        assert handler.payload == {"payload": {"x": 1}}


@pytest.mark.parametrize("kind", ["encoded-traversal", "outside-symlink"])
def test_sprite_path_cannot_escape_serving_root(monkeypatch, tmp_path, kind):
    root = tmp_path / "sprites"
    root.mkdir()
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"not-a-real-png")
    routes = utility_routes(tmp_path, monkeypatch)
    monkeypatch.setattr(routes, "SPRITE_DIR", root)
    if kind == "outside-symlink":
        (root / "leak.png").symlink_to(outside)
    handler = Capture()
    routes.sprite_file(handler, "/sprite/leak.png" if kind == "outside-symlink" else "/sprite/%2e%2e%2foutside.png")
    assert handler.code == 404 and handler.wfile.getvalue() == b""


def test_health_acknowledges_only_allowlisted_applied_config(tmp_path, monkeypatch):
    from infini_local.web import server_status as server

    monkeypatch.setattr(server.combine_endpoint, "_GENERATION_ACCEPTING", True)
    monkeypatch.setattr(server, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(server, "WORLD_RECIPES_DIR", tmp_path / "worlds")
    monkeypatch.setattr(server, "sdcpp_debug_snapshot", lambda **_: {"autostart": False, "command": []})
    monkeypatch.setattr(server, "multiplayer_connect_info", lambda: {})
    monkeypatch.setattr(server, "llm_auth_snapshot", lambda: {
        "provider": "openrouter", "model": "fixture/model", "openrouterProvider": "Exact/slug",
        "api_key": "SYNTHETIC-SECRET-MUST-NOT-ENTER-PROJECTION",
        "baseUrl": "https://fixture.invalid/?key=SYNTHETIC-URL-SECRET",
    })
    health = server.health_payload()
    assert health["effectiveConfig"] == {
        "cacheDir": str((tmp_path / "cache").resolve()),
        "worldRecipesDir": str((tmp_path / "worlds").resolve()),
        "imageBackend": server.visual_config.IMAGE_BACKEND,
        "language": server.LANGUAGE,
        "llmProvider": "openrouter", "llmModel": "fixture/model",
        "openrouterProvider": "Exact/slug", "sdcppAutostart": False,
    }
    assert "SECRET" not in json.dumps(health["effectiveConfig"])
    assert health["generationActivity"]["accepting"] is True


@pytest.mark.parametrize("phase,forced", [
    pytest.param("active", False, id="safe-active"),
    pytest.param("waiting", False, id="safe-waiting"),
    pytest.param("failure", False, id="safe-failing-work"),
    pytest.param("waiting", True, id="force-ordinary-waiter"),
])
def test_shutdown_admission_and_activity_are_atomic(tmp_path, monkeypatch, phase, forced):
    from infini_local.services import combine_endpoint as endpoint

    entered, release, stopped = (threading.Event() for _ in range(3))

    class ObservedSemaphore(threading.BoundedSemaphore):
        def acquire(self, blocking=True, timeout=None):
            acquired = super().acquire(blocking=blocking, timeout=timeout)
            if not blocking and not acquired:
                entered.set()
            return acquired

    semaphore = ObservedSemaphore(1)
    monkeypatch.setattr(endpoint, "_GENERATION_ACCEPTING", True)
    monkeypatch.setattr(endpoint, "COMBINE_BUSY_WAIT_SECONDS", 2)
    monkeypatch.setattr(endpoint, "COMBINE_SEMAPHORE", semaphore)
    if phase == "waiting":
        semaphore.acquire()
    result, shutdown, failures, calls = Capture(), Capture(), [], []
    shutdown.server = SimpleNamespace(shutdown=stopped.set)

    def generate(_):
        calls.append("generate")
        entered.set()
        assert release.wait(5)
        if phase == "failure":
            raise ValueError("intentional pipeline failure")
        return {"id": "finished"}

    def run():
        try:
            endpoint.handle_combine_request(
                {}, **endpoint_options(
                    combine=generate,
                    json=result.json,
                    json_status=result.json_status,
                ),
            )
        except BaseException as exc:
            failures.append(exc)

    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert entered.wait(5)
        utility_routes(tmp_path, monkeypatch).handle_post(shutdown, "/shutdown?force=1" if forced else "/shutdown", {})
        assert shutdown.code == (200 if forced else 409)
        if forced:
            assert shutdown.payload["forced"] is True
        else:
            assert shutdown.payload["status"] == "generator_busy"
        activity = shutdown.payload["generationActivity"]
        assert {k: activity[k] for k in ("active", "waiting", "accepting")} == {
            "active": int(phase != "waiting"), "waiting": int(phase == "waiting"), "accepting": not forced,
        }
        assert len(activity["requests"]) == 1
    finally:
        release.set()
        if phase == "waiting":
            semaphore.release()
        worker.join(5)
    assert not worker.is_alive()
    assert len(failures) == int(phase == "failure"), failures
    if forced:
        assert not calls
        assert result.code == 503
        assert stopped.wait(2)
    activity = endpoint.generation_activity_snapshot()
    assert activity["active"] == activity["waiting"] == 0
    assert activity["accepting"] is not forced
    assert semaphore.acquire(blocking=False)
    semaphore.release()


def test_safe_shutdown_closes_admission_before_acknowledging(tmp_path, monkeypatch):
    from infini_local.services import combine_endpoint as endpoint

    monkeypatch.setattr(endpoint, "_GENERATION_ACCEPTING", True, raising=False)
    shutdown, generated = Capture(), Capture()
    stopped = threading.Event()
    shutdown.server = SimpleNamespace(shutdown=stopped.set)
    routes = utility_routes(tmp_path, monkeypatch)
    routes.handle_post(shutdown, "/shutdown", {})
    assert shutdown.code == 200
    endpoint.handle_combine_request(
        {}, **endpoint_options(
            combine=lambda _: {'id': 'must_not_start'},
            json=generated.json,
            json_status=generated.json_status,
        ),
    )
    assert generated.code == 503 and generated.payload["status"] == "generator_shutting_down"
    assert endpoint.generation_activity_snapshot()["accepting"] is False
    assert stopped.wait(2)


@pytest.mark.parametrize("view,recipe_reads,rows", [("recipes", 50, 50), ("health", 100, 100), ("latest", 1, 1), ("contracts", 1, 1)])
def test_debug_views_read_only_selected_recipe_bodies(monkeypatch, tmp_path, view, recipe_reads, rows):
    import os

    routes = utility_routes(tmp_path, monkeypatch)
    for index in range(200):
        world = tmp_path / f"world_{index % 2}"
        recipes = world / "recipes"
        recipes.mkdir(parents=True, exist_ok=True)
        (world / "manifest.json").write_text(json.dumps({"worldId": str(index % 2)}))
        path = recipes / f"r_{index:024x}.json"
        path.write_text(json.dumps({"name": f"recipe-{index}", "recipeKey": path.stem,
                                   "recipeHealth": {"ok": True, "status": "ready"},
                                   "contractVersions": {"fixture": index}}))
        os.utime(path, (1000 + index, 1000 + index))
    reads = []

    def read(path):
        reads.append(path)
        return world_storage.read_json_file(path)

    monkeypatch.setattr(routes, "read_json_file", read)
    handler = Capture()
    route = {"recipes": "/debug/recipes", "health": "/debug/recipe_health",
             "latest": "/debug/latest_recipe", "contracts": "/debug/contracts"}[view]
    routes.handle_get(handler, route)
    if view in {"recipes", "health"}:
        actual = handler.payload[view]
        assert len(actual) == rows
        assert actual[0]["key"] == f"r_{199:024x}"
    elif view == "latest":
        assert handler.payload["name"] == "recipe-199"
    else:
        assert handler.payload["latestRecipeContractVersions"] == {"fixture": 199}
    assert sum(p.parent.name == "recipes" for p in reads) == recipe_reads
    assert sum(p.name == "manifest.json" for p in reads) <= 2


def test_debug_views_skip_unreadable_without_mutating_authority(monkeypatch, tmp_path):
    import os

    directory = tmp_path / "world_test" / "recipes"
    directory.mkdir(parents=True)
    good, broken = directory / "valid.json", directory / "newest.json"
    good.write_text(json.dumps({"name": "valid", "recipeKey": "valid"}))
    broken.write_text("{broken")
    os.utime(good, (1000, 1000))
    os.utime(broken, (1001, 1001))
    routes = utility_routes(tmp_path, monkeypatch)
    monkeypatch.setattr(routes, "read_json_file", world_storage.read_json_file)
    before = {p: p.read_bytes() for p in (good, broken)}
    assert routes.debug_latest_recipe_dump()["name"] == "valid"
    assert [row["key"] for row in routes.debug_recipes()] == ["valid"]
    assert routes.debug_contracts()["latestRecipeContractVersions"] == {}
    assert routes.debug_recipe_health() == []
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("backend,autostart,alive,configured,local_files,expected", [
    ("sdcpp", False, True, False, False, True),
    ("sdcpp", False, False, False, False, False),
    ("sdcpp", True, False, False, False, False),
    ("sdcpp", True, False, True, True, True),
    ("sdcpp", True, True, True, False, False),
    ("a1111", False, False, False, False, True),
])
def test_visual_doctor_checks_selected_backend_ownership(monkeypatch,
    tmp_path, backend, autostart, alive, configured, local_files, expected,
):
    routes = utility_routes(tmp_path, monkeypatch)
    monkeypatch.setattr(routes, "health_payload", lambda: {
        "imageBackend": backend, "visualRequireItemSprite": True,
        "visualRequireZImageBackend": False, "pillowAvailable": True,
    })
    local = tmp_path / "local-component"
    if local_files:
        local.write_bytes(b"fixture")
    snapshot = {"autostart": autostart, "serverAlive": alive, "serverConfigured": configured,
                "serverUrl": "http://127.0.0.1:8080", "serverExe": str(local), "model": str(local)}
    calls = []
    monkeypatch.setattr(routes, "sdcpp_debug_snapshot", lambda **_: calls.append("sdcpp") or snapshot)
    result = routes.visual_doctor_payload("/visual_doctor.json")
    assert result["ok"] is expected, result["checks"]
    checks = {check["name"]: check for check in result["checks"]}
    if backend != "sdcpp":
        assert not calls and not any(name.startswith("sdcpp_") for name in checks)
    elif not autostart:
        assert not any(name in checks for name in ("sdcpp_serverExe", "sdcpp_model"))
        assert checks["sdcpp_alive"]["ok"] is alive


@pytest.mark.parametrize("succeeds", [True, False])
def test_visual_doctor_reports_the_completed_probe_without_an_extra_request(tmp_path, monkeypatch, succeeds):
    routes = utility_routes(tmp_path, monkeypatch)
    existing = tmp_path / ".infini_write_probe"
    existing.write_bytes(b"unrelated data")
    monkeypatch.setattr(routes, "health_payload", lambda: {
        "imageBackend": "sdcpp", "visualRequireItemSprite": True, "pillowAvailable": True,
    })
    calls = []
    current = {"autostart": False, "serverAlive": False, "serverUrl": "http://127.0.0.1:7861", "lastTxt2Img": {}}
    outcome = {"outcome": "delivered" if succeeds else "failed", "pathIndex": 2,
               "style": "sdcpp", "attempts": 4, "preference": "none"}

    def generate(**kwargs):
        calls.append("generate")
        current.update(serverAlive=True, lastTxt2Img=outcome)
        if not succeeds:
            raise RuntimeError("fixture rejection")
        return {"ok": True}

    def snapshot(**kwargs):
        calls.append("snapshot")
        return current.copy()

    monkeypatch.setattr(routes, "_visual_probe_payload", generate)
    monkeypatch.setattr(routes, "sdcpp_debug_snapshot", snapshot)
    result = routes.visual_doctor_payload("/visual_doctor.json?probe=1")
    assert result["sdcpp"]["lastTxt2Img"] == outcome
    assert [row["ok"] for row in result["checks"] if row["name"] == "sdcpp_alive"] == [True]
    assert result["ok"] is result["probe"]["ok"] is succeeds
    assert calls == ["generate", "snapshot"]
    assert existing.read_bytes() == b"unrelated data"
    assert list(tmp_path.iterdir()) == [existing]


@pytest.mark.parametrize("mutation", ["replace", "truncate"])
def test_asset_response_pins_open_handle_and_bounds_body(tmp_path, monkeypatch, mutation):
    from infini_local.web import server_utility_routes as routes_module

    monkeypatch.setattr(routes_module.asset_files, "MAX_ASSET_RESPONSE_BYTES", 128)
    path = tmp_path / "mutable.png"
    initial = b"original" * 8
    path.write_bytes(initial)
    handler = Capture()

    def mutate_after_headers():
        if mutation == "replace":
            replacement = tmp_path / "replacement.png"
            replacement.write_bytes(b"replacement" * 64)
            replacement.replace(path)
        else:
            path.write_bytes(initial[:8])

    handler.end_headers = mutate_after_headers
    server_utility_routes.send_bounded_asset_file(handler, path, "image/png", immutable=True)
    assert handler.code == 200
    assert int(handler.headers["Content-Length"]) == len(initial)
    assert len(handler.wfile.getvalue()) <= len(initial) <= routes_module.asset_files.MAX_ASSET_RESPONSE_BYTES
    if mutation == "truncate":
        assert handler.wfile.getvalue() == initial[:8]
        assert getattr(handler, "close_connection", False), "short body must close the HTTP connection"
    else:
        assert handler.wfile.getvalue() == initial


@pytest.mark.parametrize("oversized", [False, True], ids=["streamed-small", "oversize-refused"])
def test_asset_streaming_enforces_server_byte_bound(tmp_path, oversized):
    path = tmp_path / "asset.png"
    if oversized:
        with path.open("wb") as stream:
            stream.truncate(MAX_ASSET_RESPONSE_BYTES + 1)
    else:
        path.write_bytes(b"small-png-payload")
    handler = Capture()
    server_utility_routes.send_bounded_asset_file(handler, path, "image/png", immutable=True)
    assert handler.code == (413 if oversized else 200)
    assert handler.wfile.getvalue() == (b"" if oversized else b"small-png-payload")
    if not oversized:
        assert handler.headers["Content-Length"] == str(path.stat().st_size)




def test_debug_views_consume_authoritative_recipe_files(tmp_path: Path, monkeypatch) -> None:
    from infini_local.pipelines.visual import delivery as visual_delivery_gate
    from infini_local.qa.live_no_image_fixture import write_no_image_fixture_png

    # Present transfer-roster paths require actual offline PNG bytes in the
    # serving roots; a generated status alone cannot certify a cache fixture.
    world_root, image_root = tmp_path / "recipes", tmp_path / "images"
    monkeypatch.setattr(visual_delivery_gate, "SPRITE_DIR", image_root)
    monkeypatch.setattr(visual_delivery_gate, "WORLD_RECIPES_DIR", world_root)
    routes = utility_routes(world_root, monkeypatch)
    monkeypatch.setattr(routes, "read_json_file", world_storage.read_json_file)

    from infini_local.web.vfx_debug_routes import _sample_data
    from infini_local.pipelines.vfx.stage import attach_vfx_manifest
    from infini_local.core.runtime_authoring.capability_registry import RUNTIME_PROGRAM_API_VERSION

    for suffix, parents, versions in [
        ("a", ("Wooden Sword", "Work Bench"), {"runtimeApiVersion": RUNTIME_PROGRAM_API_VERSION}),
        ("b", ("Gel", "Torch"), None),
    ]:
        recipe = _sample_data()
        recipe.update({"id": f"generated-{suffix}", "name": f"Generated {suffix.upper()}",
                       "visual": {"spriteStatus": "generated", "spritePath": f"generated-{suffix}.png"}})
        from infini_local.storage import image_store
        source = write_no_image_fixture_png(image_root / f"generated-{suffix}.png")
        published = image_store.publish(image_root, recipe, "item", f"debug-{suffix}".encode(), source)
        recipe["visual"].update(spritePath=published.name, preferredCanvasSize=32, renderSizePx=32, forwardAngleDegrees=0)
        recipe["runtimeProgram"]["entities"][0]["visual"]["spritePath"] = published.name
        if versions is not None:
            recipe["contractVersions"] = versions
        recipe = attach_vfx_manifest(recipe, f"recipe-{suffix}")
        world_storage.write_world_recipe_cache(
            world_root, "9.9.9", f"recipe-{suffix}", "debug-world", recipe,
            parent_a_name=parents[0], parent_b_name=parents[1], world_name="Debug World",
        )

    root = world_storage.world_recipe_dir(world_root, "debug-world")
    assert not (root / "index.json").exists()
    assert not (root / "health.json").exists()

    recipes = routes.debug_recipes()
    assert {row["key"] for row in recipes} == {"recipe-a", "recipe-b"}
    assert next(row for row in recipes if row["key"] == "recipe-a")["a"] == "Wooden Sword"

    health = routes.debug_recipe_health()
    assert {row["key"] for row in health} == {"recipe-a", "recipe-b"}
    assert all(row["status"] == "healthy" for row in health)

    worlds = routes.debug_worlds()
    assert len(worlds) == 1
    assert worlds[0]["worldId"] == "debug-world" and worlds[0]["recipeCount"] == 2
    assert worlds[0]["healthCounts"] == {"healthy": 2}

    latest_dump = routes.debug_latest_recipe_dump()
    assert latest_dump["ok"] is True
    assert latest_dump["name"] in {"Generated A", "Generated B"}
    assert routes.debug_contracts()["latestRecipeContractVersions"] == {"runtimeApiVersion": RUNTIME_PROGRAM_API_VERSION}


@pytest.mark.parametrize("move_fails", [False, True], ids=["quarantined", "quarantine-io-refused"])
def test_cache_rejection_retains_quarantine_diagnostics(tmp_path, monkeypatch, move_fails):
    from infini_local.storage import trace_runtime
    from infini_local.web.vfx_debug_routes import _sample_data

    path = world_storage.world_recipe_file(tmp_path, "world", "recipe")
    world_storage.atomic_write_json(path, _sample_data())
    events = []
    monkeypatch.setattr(trace_runtime, "trace_event", lambda *event: events.append(event))
    if move_fails:
        def refuse(*_a, **_k):
            raise PermissionError("quarantine fixture denied")
        monkeypatch.setattr(world_storage, "quarantine_world_recipe_cache", refuse)
    cached = world_storage.read_world_recipe_cache(
        tmp_path, "fixture", "fixture-identity", "recipe", "world",
        validate_payload=lambda _: {"ok": False, "errors": ["fixture:invalid_binding"]},
    )
    assert cached is None
    assert path.exists() is move_fails
    assert len(events) == 1 and events[0][0] == "warn"
    assert events[0][3]["recipeKey"] == "recipe"
    assert ("could not quarantine" in events[0][2]) is move_fails


def test_cache_only_stale_validation_never_quarantines_fresh_writer(tmp_path, monkeypatch):
    """Schedule either an atomic reader or a versioned/CAS reader without sleeps."""
    from copy import deepcopy
    from infini_local.pipelines import combine_pipeline as pipeline
    from infini_local.services import combine_endpoint
    from infini_local.storage import world_recipe_runtime as recipes

    good = deliverable_recipe(tmp_path, monkeypatch, manifest_key="cache-race-contract")
    payload = {"worldId": "race", "itemA": {"type": 1}, "itemB": {"type": 2}}
    key, _ = pipeline.combine_cache_lookup(payload)
    path = recipes.world_recipe_file("race", key)
    recipes.cache_put(key, payload["itemA"], payload["itemB"], good, "race")
    assert pipeline.combine_cache_lookup(payload)[1]["id"] == good["id"]
    bad = world_storage.read_json_file(path)
    assert bad is not None
    bad["runtimeProgram"]["bindings"][0]["id"] = ""
    world_storage.atomic_write_json(path, bad)
    fresh = deepcopy(good)
    fresh["id"] = "fresh_valid_recipe"
    entered, resume, probed, written = (threading.Event() for _ in range(4))
    failures, schedule = [], {}
    original_admission = world_storage.recipe_definition_report

    def paused_admission(data):
        if threading.current_thread().name == "stale-reader":
            entered.set()
            assert resume.wait(5), "reader barrier not released"
        return original_admission(data)

    def reader():
        try:
            pipeline.combine_cache_lookup(payload)
        except BaseException as exc:
            failures.append(exc)

    def writer():
        lock = world_storage._storage_lock(path)
        # Arrange a deterministic race for the old/CAS design, or let an atomic
        # read finish first. This controls scheduling, not the correctness oracle.
        immediate = lock.acquire(blocking=False)
        schedule["immediate"] = immediate
        probed.set()
        try:
            recipes.cache_put(key, payload["itemA"], payload["itemB"], fresh, "race")
            written.set()
        except BaseException as exc:
            failures.append(exc)
        finally:
            if immediate:
                lock.release()

    monkeypatch.setattr(world_storage, "recipe_definition_report", paused_admission)
    rt = threading.Thread(target=reader, name="stale-reader")
    wt = threading.Thread(target=writer, name="fresh-writer")
    rt.start()
    try:
        assert entered.wait(5)
        wt.start()
        assert probed.wait(5)
        if schedule["immediate"]:
            assert written.wait(5)
    finally:
        resume.set()
        rt.join(5)
        if wt.ident is not None:
            wt.join(5)
    assert not rt.is_alive() and not wt.is_alive()
    assert not failures, failures
    assert written.is_set()
    assert path.exists(), "stale reader removed the committed fresh recipe"
    assert world_storage.read_json_file(path)["id"] == "fresh_valid_recipe"
    handler = Capture()
    combine_endpoint.handle_combine_request(
        {**payload, 'cacheOnly': True}, **endpoint_options(
            combine=lambda _: pytest.fail('cacheOnly must not generate'),
            json=handler.json,
            json_status=handler.json_status,
            combine_cache_lookup=pipeline.combine_cache_lookup,
            sanitize_recipe_for_delivery=world_storage.sanitize_recipe_for_delivery,
        ),
    )
    assert handler.code == 200 and handler.payload["id"] == "fresh_valid_recipe"
    assert all(world_storage.read_json_file(p).get("id") != "fresh_valid_recipe"
               for p in (path.parent.parent / "invalid").glob("*.json") if not p.name.endswith(".reason.json"))


PROVIDER_SCHEMA_ERROR = (
    "OpenAI HTTP 400: Invalid schema for response_format 'infini_low_level_runtime_author': "
    "In context=('properties', 'runtimeProgram', 'properties', 'apiVersion'), "
    "schema must have a 'type' key."
)


@pytest.mark.parametrize("scenario,error_text,expected", [
    pytest.param("snapshot", PROVIDER_SCHEMA_ERROR, (424, "llm_request_rejected", False), id="provider-schema-snapshot"),
    pytest.param("exception", PROVIDER_SCHEMA_ERROR, (424, "llm_request_rejected", False), id="provider-schema-exception"),
    pytest.param("authored", "Gameplay Author failed: schema validation rejected the authored runtimeProgram", (422, "llm_output_invalid", True), id="authored-schema"),
    pytest.param("authored", "Gameplay Author failed: invalid JSON output after repair", (422, "llm_output_invalid", True), id="authored-json"),
    pytest.param("promise", "PlannerUnavailable('planner repeated unsupported gameplay promises after 2 re-author attempts: orbiting_companion')", (424, "combine_failed", True), id="promise-exhaustion"),
])
def test_http_failure_classification_preserves_boundary_and_retry_authority(scenario, error_text, expected):
    from infini_local.services.codex_auth import CodexError

    provider_rejection = scenario in {"snapshot", "exception"}
    failure = {
        "stage": "01_author_llm_plan" if scenario == "promise" else "01_gameplay_author",
        "error": f"Gameplay Author failed: {CodexError(error_text)!r}" if provider_rejection else error_text,
    }
    error = CodexError(error_text) if scenario == "exception" else "structured combine failure"
    status, code, retryable, friendly = _combine_failure_http_response(error, {} if scenario == "exception" else failure)
    assert (status, code, retryable) == expected
    payload = _combine_failure_payload(status, code, friendly, failure, retryable=retryable)
    assert payload["lastFailure"] == failure
    if provider_rejection:
        assert payload["cacheRecoveryAllowed"] is False
        assert payload["manualRegenerateAllowed"] is False
        player_message = payload["playerMessage"].lower()
        assert "provider" in player_message
        assert "request" in player_message
        assert "repair" not in player_message
        assert "try crafting again" not in player_message
        assert "update" in player_message
        assert "schema" in payload["message"].lower()
    elif scenario == "promise":
        assert payload["error"] == "combine_failed"


@pytest.mark.parametrize("flag", ["cacheOnly", "cacheOnlyIfReady"])
def test_cache_probe_miss_returns_404_without_calling_planner(flag):
    from infini_local.services import combine_endpoint

    capture = Capture()
    combine_endpoint.handle_combine_request(
        {flag: True}, **endpoint_options(
            combine=lambda _: pytest.fail('cache probe must not invoke Planner'),
            json=capture.json,
            json_status=capture.json_status,
            combine_cache_lookup=lambda _: ('saved-pair', None),
            sanitize_recipe_for_delivery=lambda _: pytest.fail('cache miss has no recipe to sanitize'),
        ),
    )
    assert capture.code == 404 and capture.payload["status"] == "cache_miss"
    assert capture.payload["cacheRecoveryAllowed"] is True and capture.payload["recipeKey"] == "saved-pair"


@pytest.mark.parametrize("mode,responses_missing,upstream,paths", [
    pytest.param("chat_completions", False, "ExactVendor/region-1", ["/v1/chat/completions"], id="pinned-chat"),
    pytest.param("responses", False, "ExactVendor/region-1", ["/v1/responses"], id="pinned-responses"),
    pytest.param("auto", True, "ExactVendor/region-1", ["/v1/responses", "/v1/chat/completions"], id="pinned-negotiation"),
    pytest.param("chat_completions", False, "", ["/v1/chat/completions"], id="automatic-chat"),
])
def test_actual_serialized_http_preserves_provider_pin(loopback_transport, mode, responses_missing, upstream, paths):
    endpoint, _events = loopback_transport
    replies = ([{"status": 404, "body": {"error": {"message": "Responses endpoint not supported"}}}]
               if responses_missing else [])
    envelope = ({"id": "local-response", "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"ok":true}'}]}]}
                if mode == "responses" else {"choices": [{"message": {"role": "assistant", "content": '{"ok":true}'}, "finish_reason": "stop"}]})
    base, observed = endpoint([*replies, {"body": envelope}])
    context = {
        "provider": "openrouter", "openrouter_provider": upstream, "base_url": base,
        "model": "owner/model:free", "api_mode": mode, "api_key": "offline-loopback-only",
    }
    payload = {"messages": [{"role": "user", "content": "offline transport fixture"}], "max_tokens": 32}
    result = transport._llm_json_single_context(payload, 3, context)
    assert json.loads(result["choices"][0]["message"]["content"]) == {"ok": True}
    assert [path for _, path, _, _ in observed] == paths
    for _, _, body, _ in observed:
        assert body["model"] == "owner/model:free"
        if upstream:
            assert body["provider"] == {"only": [upstream], "allow_fallbacks": False}
        else:
            assert "provider" not in body
    assert "provider" not in payload  # No mutation of author-owned input.



@pytest.mark.parametrize("path", ["/trace_clear", "/shutdown?force=1"])
@pytest.mark.parametrize("method,headers,status", [
    ("GET", {}, 405),
    ("POST", {"Origin": "https://untrusted.example", "Sec-Fetch-Site": "cross-site"}, 403),
    ("POST", {"Origin": "null"}, 403),
    ("POST", {"Sec-Fetch-Site": "cross-site"}, 403),
    ("POST", {"Sec-Fetch-Site": "same-site"}, 403),
    ("POST", {"Host": "rebound.example:5055"}, 403),
    ("POST", {"Host": "127.0.0.1:5056"}, 403),
    ("POST", {"Host": "127.0.0.1:bad"}, 403),
    ("POST", {"Host": ""}, 403),
    ("POST", {"Host": "user@127.0.0.1:5055"}, 403),
    ("POST", {"Origin": "http://localhost:5055"}, 403),
    ("POST", {}, 200),
    ("POST", {"Origin": "http://127.0.0.1:5055", "Sec-Fetch-Site": "same-origin"}, 200),
    ("POST", {"Host": "[::1]:5055", "Origin": "http://[::1]:5055"}, 200),
])
def test_control_requests_reject_browser_csrf_and_rebinding_before_mutation(tmp_path, monkeypatch, path, method, headers, status):
    from infini_local.services import combine_endpoint

    monkeypatch.setattr(combine_endpoint, "_GENERATION_ACCEPTING", True)
    routes = utility_routes(tmp_path, monkeypatch)
    trace = tmp_path / "events.ndjson"
    trace.write_text("retain diagnostic history\n")
    monkeypatch.setattr(routes.trace_runtime, "TRACE_FILE", trace)
    monkeypatch.setattr(routes.trace_runtime, "PROMPT_TRACE_FILE", tmp_path / "prompt.ndjson")
    handler, capture = boundary_handler(monkeypatch, path=path, utility=routes)
    handler.headers.update({"Host": "127.0.0.1:5055", **headers})
    stopped = threading.Event()
    handler.server = SimpleNamespace(server_port=5055, shutdown=stopped.set)
    getattr(handler, "do_" + method)()
    assert capture.code == status
    if status != 200:
        assert trace.read_text() == "retain diagnostic history\n"
        assert combine_endpoint.generation_activity_snapshot()["accepting"] is True
        assert handler.rfile.read_calls == 0
    elif path == "/trace_clear":
        assert trace.read_bytes() == b""
    else:
        assert combine_endpoint.generation_activity_snapshot()["accepting"] is False
        assert capture.payload["forced"] is True
        assert stopped.wait(2)


@pytest.mark.parametrize("error,method,path,status", [
    (OSError(22, "Invalid argument"), "GET", "/health", 200),
    (ValueError("I/O operation on closed file"), "GET", "/missing", 404),
    (OSError(22, "Invalid argument"), "POST", "/combine", 200),
])
def test_broken_access_log_console_preserves_http_delivery(monkeypatch, tmp_path, error, method, path, status):
    from infini_local.storage import trace_runtime, trace_tools
    from contextlib import redirect_stdout

    handler, _ = boundary_handler(monkeypatch, path=path, utility=utility_routes(tmp_path, monkeypatch),
        event_logger=lambda *args: trace_tools.log_event(tmp_path, *args, echo_levels=("warn",)))
    # Exercise the real response writer, including BaseHTTPRequestHandler.log_request.
    for name in ("json", "json_status", "json_error", "send_error"):
        delattr(handler, name)
    handler.request_version = "HTTP/1.1"
    handler.command = method
    handler.requestline = f"{method} {path} HTTP/1.1"
    writes = []
    class UnavailableConsole:
        def write(self, text):
            writes.append(text)
            raise error
    monkeypatch.setattr(trace_runtime, "TRACE_PROMPTS_ENABLED", True)

    with redirect_stdout(UnavailableConsole()):
        getattr(handler, "do_" + method)()

    headers, body = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
    assert headers.splitlines()[0].split()[1] == str(status).encode()
    assert len(writes) == 2  # Access log and the existing file logger's best-effort echo.
    if status == 200:
        assert json.loads(body)["ok"] is True
    else:
        assert body
    events = [json.loads(line) for line in (tmp_path / "events.ndjson").read_text().splitlines()]
    assert len(events) == 1
    assert events[0]["payload"]["error"] == repr(error)
    assert path in events[0]["payload"]["accessLog"]


@pytest.mark.parametrize("entrypoint", [
    "infini_local.pipelines.visual.delivery",
    "infini_local.web.server",
    "infini_local.web.server_handler",
])
def test_production_entrypoints_import_in_fresh_process_without_starting_services(entrypoint, tmp_path):
    import os
    import subprocess
    import sys
    environment = dict(os.environ, INFINI_SKIP_CONFIG_FILE="1", INFINI_DATA_DIR=str(tmp_path))
    result = subprocess.run([sys.executable, "-c", "import importlib, sys; importlib.import_module(sys.argv[1])", entrypoint],
                            env=environment, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert not list(tmp_path.iterdir())

@pytest.mark.parametrize("path", ["/sdcpp_start", "/visual_doctor.json?probe=1&role=item", "/visual_doctor?probe=1"])
@pytest.mark.parametrize("method,headers,status", [
    ("GET", {}, 405),
    ("POST", {"Origin": "https://foreign.example"}, 403),
    ("POST", {"Host": "foreign.example:5055"}, 403),
    ("POST", {"Sec-Fetch-Site": "cross-site"}, 403),
    ("POST", {}, 200),
])
def test_live_utility_actions_require_trusted_post(tmp_path, monkeypatch, path, method, headers, status):
    routes = utility_routes(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(routes, "ensure_sdcpp_server", lambda: calls.append("start") or True)
    monkeypatch.setattr(routes, "sdcpp_debug_snapshot", lambda **_: {})
    monkeypatch.setattr(routes, "health_payload", lambda: {"imageBackend": "off"})
    monkeypatch.setattr(routes, "_visual_probe_payload", lambda **_: calls.append("probe") or {"ok": True})
    handler, capture = boundary_handler(monkeypatch, path=path, utility=routes)
    for name in ("send_response", "send_header", "end_headers"):
        setattr(handler, name, getattr(capture, name))
    handler.headers.update(headers)
    getattr(handler, "do_" + method)()
    assert capture.code == status
    assert calls == (["start" if path == "/sdcpp_start" else "probe"] if status == 200 else [])


def test_visual_doctor_escapes_all_diagnostic_text(tmp_path, monkeypatch):
    routes = utility_routes(tmp_path, monkeypatch)
    marker = '<script id="probe">alert(1)</script>'
    monkeypatch.setattr(routes, "health_payload", lambda: {"imageBackend": "off", "imageBackendConfigError": marker})
    handler = Capture()
    routes.visual_doctor_html(handler, "/visual_doctor")
    html = handler.wfile.getvalue().decode()
    assert marker not in html
    assert "&lt;script" in html and "&lt;/script&gt;" in html


@pytest.mark.parametrize("path", ["/trace.json", "/sdcpp_debug", "/visual_doctor.json", "/debug/recipes"])
def test_private_diagnostics_reject_rebinding_host(monkeypatch, path):
    handler, capture = boundary_handler(monkeypatch, path=path)
    handler.headers["Host"] = "foreign.example:5055"
    handler.do_GET()
    assert capture.code == 403


@pytest.mark.parametrize("role", ["runtime:projectile", "runtime:child_projectile", "runtime:field", "runtime:held_body", "runtime:deployed_entity", "runtime:helper", "equip_overlay"])
def test_visual_doctor_uses_current_processing_roles(tmp_path, monkeypatch, role):
    from infini_local.pipelines.images import stage
    from PIL import Image, ImageDraw
    raw = tmp_path / "raw.png"
    image = Image.new("RGBA", (64, 64), (255, 0, 255, 255))
    ImageDraw.Draw(image).rectangle((24, 8, 40, 56), fill=(200, 100, 30, 255))
    image.save(raw)
    calls = []
    def backend(data, *, prompt, canvas, **kwargs):
        calls.append((prompt, canvas))
        return str(raw)
    monkeypatch.setattr(stage, "IMAGE_BACKEND", "sdcpp")
    monkeypatch.setattr(stage, "SPRITE_RETRIES", 0)
    monkeypatch.setattr(stage, "SPRITE_DIR", tmp_path)
    monkeypatch.setattr(stage, "_backend_configuration_error", lambda: "")
    monkeypatch.setattr(stage, "_generate_backend_image", backend)
    result = server_utility_routes._visual_probe_payload(role, "vertical copper bar")
    assert result["ok"], json.dumps(result, ensure_ascii=False)
    assert result["role"] == role
    assert len(calls) == 1 and "vertical copper bar" in calls[0][0]
    assert calls[0][0].count("Terraria (tModLoader) game asset.") == 1
    with Image.open(result["path"]) as baked:
        box = baked.getchannel("A").getbbox()
        assert box and box[3] - box[1] > box[2] - box[0]
        assert baked.size == ((48, 48) if role == "runtime:projectile" else (32, 32))


@pytest.mark.parametrize("role", ["unknown", "vfx_strip"])
def test_visual_doctor_rejects_roles_outside_public_probe_before_image_request(monkeypatch, role):
    calls = []
    monkeypatch.setattr(server_utility_routes, "generate_visual_asset", lambda *_: calls.append("entity"))
    monkeypatch.setattr(server_utility_routes, "maybe_generate_sprite", lambda *_: calls.append("item"))
    with pytest.raises(ValueError, match="Unsupported visual probe role"):
        server_utility_routes._visual_probe_payload(role)
    assert not calls
