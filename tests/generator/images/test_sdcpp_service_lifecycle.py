"""sd.cpp readiness through the actual image pipeline with offline HTTP and process boundaries."""
from concurrent.futures import ThreadPoolExecutor
import io
import threading
from types import SimpleNamespace

import pytest

from infini_local.pipelines.images import backends
from infini_local.services import sdcpp_backend, sdcpp_service as service
from infini_local.storage import trace_runtime
from infini_local.web import server_status
from provider_test_support import HttpReply
from tests.generator.runtime.test_comfyui_execution_contract import Clock


@pytest.fixture
def state(monkeypatch, tmp_path):
    owner = service.SdcppServerState(cleanup_registered=True, signal_handlers_registered=True)
    for name, value in {
        "SDCPP_SERVER_STATE": owner, "SDCPP_SERVER_AUTOSTART": True, "SDCPP_SERVER_SHOW_CONSOLE": False,
        "SDCPP_SERVER_HEALTH_PATHS": ["/health"], "SDCPP_SERVER_EXE": "offline-sd-server", "SDCPP_MODEL": "offline.gguf",
        "SDCPP_SERVER_LOG_FILE": str(tmp_path / "sdcpp.log"), "SDCPP_SERVER_STARTUP_TIMEOUT": 5,
        "CACHE_DIR": tmp_path, "STATE_ROOT": tmp_path,
    }.items():
        monkeypatch.setattr(backends, name, value)
    monkeypatch.setattr(trace_runtime, "TRACE_PROMPTS_ENABLED", False)
    monkeypatch.setattr(service.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("unexpected autostart"))
    monkeypatch.setattr(service, "_terminate_process_tree", lambda *_a, **_kw: pytest.fail("unexpected termination"))
    monkeypatch.setattr(backends, "urlopen_no_redirect", lambda *_a, **_kw: pytest.fail("unexpected image request"))
    return owner


@pytest.mark.parametrize("managed,owned", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("becomes_ready", [False, True])
def test_initializing_endpoint_waits_without_starting_or_replacing_process(monkeypatch, state, managed, owned, becomes_ready):
    child = SimpleNamespace(poll=lambda: None) if owned else None
    state.process = child
    monkeypatch.setattr(backends, "SDCPP_SERVER_AUTOSTART", managed)
    clock = Clock()
    monkeypatch.setattr(service, "time", clock)
    monkeypatch.setattr(state.shutdown_requested, "wait", clock.sleep)
    probes = []

    def probe(request, **_kwargs):
        probes.append(clock.elapsed)
        if becomes_ready and clock.elapsed >= 2:
            return HttpReply(b"sd.cpp")
        return HttpReply(b'{"status":"loading","product":"sd.cpp"}')

    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", probe)
    assert backends.ensure_sdcpp_server() is becomes_ready
    assert state.process is child
    if becomes_ready:
        assert probes == [0, 1, 2]
        assert state.lifecycle == ("ready" if owned else "external")
    else:
        assert probes == [0, 1, 2, 3, 4] and clock.elapsed == 5
        assert state.lifecycle == "failed" and "timeout" in state.last_start_error


def test_external_endpoint_releases_dead_child_and_does_not_claim_ownership(monkeypatch, state):
    log = io.StringIO()
    state.process = SimpleNamespace(poll=lambda: 17, _infini_log_handle=log)
    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", lambda *_a, **_kw: HttpReply(b"sd.cpp"))
    assert backends.ensure_sdcpp_server()
    assert state.process is None and log.closed
    assert server_status.health_payload()["sdcpp"]["processLifecycle"] == "external"


def test_early_exit_reaches_generation_and_studio_even_without_logging(monkeypatch, state):
    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", lambda *_a, **_kw: HttpReply(b"{}"))
    monkeypatch.setattr(service.subprocess, "Popen", lambda *_a, **_kw: SimpleNamespace(poll=lambda: 17, returncode=17))
    with pytest.raises(backends.ImageBackendError, match="17"):
        backends.generate_sdcpp_server("example", "", "early-exit")
    snap = server_status.health_payload()["sdcpp"]
    assert snap["processLifecycle"] == "failed" and not snap["processAlive"]
    assert "17" in snap["lastStartError"] and snap["lastExit"] == {"returncode": 17, "logTail": ""}


def test_malformed_launch_template_keeps_helper_health_and_failure_visible(monkeypatch, state):
    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", lambda *_a, **_kw: HttpReply(b"{}"))
    monkeypatch.setattr(backends, "SDCPP_SERVER_COMMAND_MODE", "template")
    monkeypatch.setattr(backends, "SDCPP_SERVER_COMMAND_TEMPLATE", sdcpp_backend.DEFAULT_COMMAND_TEMPLATE + " {unknown}")
    assert server_status.health_payload()["ok"]
    assert not backends.ensure_sdcpp_server()
    snap = server_status.health_payload()["sdcpp"]
    assert snap["processLifecycle"] == "failed" and "unknown" in snap["lastStartError"]
    assert not snap["processAlive"] and not snap["serverConfigured"]


def test_shutdown_during_startup_rejects_late_ready_and_prevents_relaunch(monkeypatch, state):
    spawned, probing, release = threading.Event(), threading.Event(), threading.Event()
    child = SimpleNamespace(returncode=None)
    child.poll = lambda: child.returncode
    child.wait = lambda timeout: child.returncode
    actions = []

    def spawn(*_args, **_kwargs):
        actions.append("spawn")
        spawned.set()
        return child

    def stop(process, *, hard):
        assert process is child and not hard
        actions.append("stop")
        process.returncode = 0

    def probe(request, **_kwargs):
        if not spawned.is_set():
            return HttpReply(b"{}")
        probing.set()
        if not release.wait(5):
            pytest.fail("blocked probe not released")
        return HttpReply(b"sd.cpp")

    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", probe)
    monkeypatch.setattr(service.subprocess, "Popen", spawn)
    monkeypatch.setattr(service, "_terminate_process_tree", stop)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = pool.submit(backends.ensure_sdcpp_server)
        try:
            assert probing.wait(5)
            cleanup = pool.submit(service.cleanup_server_process, state, lambda *_: None, "http_shutdown")
            assert state.shutdown_requested.wait(5)
        finally:
            release.set()
        cleanup.result(timeout=5)
        assert not result.result(timeout=5)
    assert not backends.ensure_sdcpp_server()
    assert actions == ["spawn", "stop"] and state.process is None and state.lifecycle == "stopped"


@pytest.mark.parametrize("becomes_ready", [False, True])
def test_cancelled_batch_leaves_model_startup_for_the_next_craft(monkeypatch, state, becomes_ready):
    from concurrent.futures import CancelledError
    from infini_local.core.images.errors import IMAGE_BATCH_CANCELLED

    clock, cancelled = Clock(), threading.Event()
    monkeypatch.setattr(service, "time", clock)
    monkeypatch.setattr(state.shutdown_requested, "wait", clock.sleep)
    child = SimpleNamespace(returncode=None)
    child.poll = lambda: child.returncode
    child.wait = lambda timeout: child.returncode
    spawns, probes = [], []

    def stop(process, *, hard):
        assert process is child and not hard
        process.returncode = 0

    def spawn(*_args, **_kwargs):
        spawns.append(child)
        return child

    def probe(request, **_kwargs):
        probes.append(clock.elapsed)
        if len(probes) == 2:
            clock.sleep(2)
            cancelled.set()
        return HttpReply(b"sd.cpp" if becomes_ready and clock.elapsed >= 4 else b"{}")

    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", probe)
    monkeypatch.setattr(service.subprocess, "Popen", spawn)
    monkeypatch.setattr(service, "_terminate_process_tree", stop)
    token = IMAGE_BATCH_CANCELLED.set(cancelled)
    try:
        with pytest.raises(CancelledError):
            backends.ensure_sdcpp_server()
    finally:
        IMAGE_BATCH_CANCELLED.reset(token)
    assert probes == [0, 0] and state.lifecycle == "starting"
    assert backends.ensure_sdcpp_server() is becomes_ready
    assert spawns == [child] and probes == [0, 0, 2, 3, 4]
    if becomes_ready:
        assert state.lifecycle == "ready" and state.process is child
    else:
        assert clock.elapsed == 5  # The second craft cannot extend the child's timeout.
        assert state.lifecycle == "failed" and state.process is None and child.returncode == 0


@pytest.mark.parametrize("setting", ["SDCPP_SERVER_EXE", "SDCPP_MODEL", "SDCPP_SERVER_URL"])
def test_missing_managed_settings_do_not_launch_a_broken_command(monkeypatch, state, setting):
    monkeypatch.setattr(backends, setting, "")
    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", lambda *_a, **_kw: HttpReply(b"{}"))
    assert not backends.ensure_sdcpp_server()
    assert state.lifecycle == "failed" and state.last_start_error and state.process is None


def test_cancelled_batch_can_leave_while_another_craft_holds_startup_lock(state, monkeypatch):
    from concurrent.futures import CancelledError
    from infini_local.core.images.errors import IMAGE_BATCH_CANCELLED

    waiting, cancel = threading.Event(), threading.Event()

    def queued():
        token = IMAGE_BATCH_CANCELLED.set(cancel)
        try:
            waiting.set()
            return backends.ensure_sdcpp_server()
        finally:
            IMAGE_BATCH_CANCELLED.reset(token)

    monkeypatch.setattr(sdcpp_backend.urlrequest, "urlopen", lambda *_a, **_kw: pytest.fail("unexpected probe"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        with state.lock:
            future = pool.submit(queued)
            assert waiting.wait(5)
            cancel.set()
            with pytest.raises(CancelledError):
                future.result(timeout=3)
