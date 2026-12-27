from __future__ import annotations

import atexit
from contextlib import contextmanager
import os
import signal
import subprocess
import time
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from infini_local.core.images.errors import IMAGE_BATCH_CANCELLED, raise_if_image_cancelled
from infini_local.services.sdcpp_routes import Txt2ImgHistory


@contextmanager
def _image_admission(lock):
    """Abandoned work must not wait for another craft's GPU slot or model startup."""
    if IMAGE_BATCH_CANCELLED.get() is None:
        with lock:
            yield
        return
    while not lock.acquire(timeout=0.1):
        raise_if_image_cancelled()
    try:
        raise_if_image_cancelled()
        yield
    finally:
        lock.release()


class ImageRequestGate:
    """Bound all image-backend calls that share one GPU/server.

    Multi-dev craft lanes may run their LLM stages in parallel, but they must not
    submit an unbounded burst to the same diffusion process. This gate owns only
    backend request admission; model semantics and asset-role selection stay in
    the visual pipeline.
    """

    def __init__(self, capacity: int) -> None:
        self.capacity = max(1, int(capacity))
        self._semaphore = threading.BoundedSemaphore(self.capacity)

    def slot(self):
        return _image_admission(self._semaphore)


@dataclass
class SdcppServerState:
    """Mutable lifecycle state for the optional persistent stable-diffusion.cpp server.

    Lifecycle calls and their process state share this owner; configuration and
    HTTP routes only supply settings or request startup/shutdown.
    """

    process: subprocess.Popen | None = None
    log_viewer: subprocess.Popen | None = None
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    shutdown_requested: threading.Event = field(default_factory=threading.Event, repr=False)
    cleanup_registered: bool = False
    signal_handlers_registered: bool = False
    previous_signal_handlers: dict[int, Any] = field(default_factory=dict, repr=False)
    lifecycle: str = "unknown"
    startup_deadline: float | None = None
    last_command: str = ""
    last_log_file: str = ""
    last_start_error: str = ""
    last_exit: dict[str, Any] = field(default_factory=dict)
    txt2img: Txt2ImgHistory = field(default_factory=Txt2ImgHistory, repr=False)
    probe_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    last_probe_started: float = 0.0
    last_probe: dict[str, Any] = field(default_factory=lambda: {"outcome": "not_probed", "attempts": 0, "routes": []})


SDCPP_SERVER_STATE = SdcppServerState()


LogEvent = Callable[[str, str, Any], None]
TailTextFile = Callable[[str | Path, int], str]
ServerIsAlive = Callable[[], bool | None]  # None means explicitly loading, not unreachable.
BuildCommand = Callable[[], tuple[list[str] | str, bool]]
StringifyCommand = Callable[[list[str] | str], str]


def _close_process_log_handle(proc: subprocess.Popen | Any) -> None:
    handle = getattr(proc, "_infini_log_handle", None)
    if handle is None:
        return
    try:
        handle.close()
    except (OSError, ValueError):
        pass


def _terminate_process_tree(proc: subprocess.Popen | Any, *, hard: bool) -> None:
    """Terminate the sd.cpp process and children without leaking helper processes.

    sd-server may be launched through WSL interop, cmd.exe, or a wrapper script. Killing
    only the immediate Popen object can leave the real model process alive, which in turn
    keeps tests/Python shutdown hanging and makes the next autostart race for the port.
    """
    if proc.poll() is not None:
        return
    if os.name == "nt":
        # Always target the whole Windows process tree. A wrapper can exit quickly while
        # the real sd-server child keeps the port/VRAM alive, so waiting for a timeout
        # before using /T is too late.
        command = ["taskkill", "/PID", str(proc.pid), "/T"]
        if hard:
            command.append("/F")
        try:
            subprocess.run(
                command,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            return
        except (OSError, subprocess.SubprocessError):
            proc.kill() if hard else proc.terminate()
        return

    grouped = bool(getattr(proc, "_infini_process_group", False))
    if grouped:
        try:
            os.killpg(proc.pid, signal.SIGKILL if hard else signal.SIGTERM)
            return
        except ProcessLookupError:
            return
        except OSError:
            pass
    proc.kill() if hard else proc.terminate()


def cleanup_server_process(state: SdcppServerState, log_event: LogEvent, reason: str = "cleanup") -> None:
    # The starter holds the lifecycle lock until readiness. Stop it and queued
    # starts before waiting for that lock, not after the entire model timeout.
    if reason in {"http_shutdown", "atexit"}:
        state.shutdown_requested.set()
    with state.lock:
        state.startup_deadline = None
        viewer = state.log_viewer
        if viewer is not None:
            try:
                if viewer.poll() is None:
                    try:
                        viewer.terminate()
                        viewer.wait(timeout=3)
                    except (OSError, subprocess.TimeoutExpired):
                        viewer.kill()
                        viewer.wait(timeout=3)
                if viewer.poll() is not None:
                    state.log_viewer = None
            except (OSError, subprocess.SubprocessError) as error:
                # Retain a still-owned viewer for a later cleanup retry.
                log_event("warn", "sd.cpp log viewer cleanup failed", {"reason": reason, "error": repr(error)})
        proc = state.process
        if proc is None:
            if state.shutdown_requested.is_set():
                state.lifecycle = "stopped"
            return
        state.lifecycle = "stopping"
        try:
            if proc.poll() is None:
                log_event("info", "terminating stable-diffusion.cpp server", {"reason": reason, "pid": getattr(proc, "pid", None)})
                _terminate_process_tree(proc, hard=False)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    log_event("warn", "stable-diffusion.cpp server did not terminate; killing process tree", {"reason": reason, "pid": getattr(proc, "pid", None)})
                    _terminate_process_tree(proc, hard=True)
                    try:
                        proc.wait(timeout=3)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
        except (OSError, subprocess.SubprocessError) as e:
            log_event("warn", "stable-diffusion.cpp cleanup failed", {"reason": reason, "error": repr(e)})
        finally:
            # Do not forget a child whose termination is unconfirmed.
            try:
                exited = proc.poll() is not None
            except (OSError, subprocess.SubprocessError):
                exited = False
            state.lifecycle = ("failed" if reason in {"startup_exited", "startup_timeout"} else "stopped") if exited else "unknown"
            if exited:
                state.process = None
                _close_process_log_handle(proc)


def install_cleanup_handlers(state: SdcppServerState, log_event: LogEvent) -> None:
    with state.lock:
        if not state.cleanup_registered:
            state.cleanup_registered = True
            atexit.register(lambda: cleanup_server_process(state, log_event, "atexit"))

        # Python only permits signal registration on the main thread. A worker
        # may install atexit first; a later main-thread autostart must still get
        # its signal handlers, hence the separate registration flag.
        if state.signal_handlers_registered or threading.current_thread() is not threading.main_thread():
            return

        registered_any = False
        for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
            if sig is None:
                continue
            try:
                previous = signal.getsignal(sig)
                state.previous_signal_handlers[int(sig)] = previous

                def _handler(signum, frame, previous=previous):
                    if previous in (signal.SIG_DFL, signal.default_int_handler):
                        state.shutdown_requested.set()
                    cleanup_server_process(state, log_event, f"signal:{signum}")
                    if callable(previous):
                        previous(signum, frame)
                        return
                    if previous == signal.SIG_IGN:
                        return
                    if signum == getattr(signal, "SIGINT", None):
                        raise KeyboardInterrupt
                    raise SystemExit(128 + int(signum))

                signal.signal(sig, _handler)
                registered_any = True
            except (ValueError, OSError, RuntimeError):
                pass
        state.signal_handlers_registered = registered_any


def debug_snapshot(
    *,
    state: SdcppServerState,
    app_version: str,
    server_url: str,
    server_autostart: bool,
    show_console: bool,
    server_exe: str,
    model: str,
    vae: str,
    llm: str,
    lora_dir: str,
    lora_prompt_tags: str,
    lora_file: str = "",
    lora_weight: str = "",
    command_mode: str,
    command_template: str,
    template_repair: tuple[str, bool, str],
    manual_extra_args: str,
    effective_extra_args: str,
    command: str,
    server_log_file: str,
    server_is_alive: bool | None,
    server_is_configured: bool,
    tail_text_file: TailTextFile,
    include_log_tail: bool = True,
) -> dict[str, Any]:
    proc_alive = False
    proc_returncode = None
    try:
        if state.process is not None:
            proc_returncode = state.process.poll()
            proc_alive = proc_returncode is None
    except Exception:
        pass
    log_file = state.last_log_file or server_log_file
    return {
        "ok": True,
        "version": app_version,
        "serverUrl": server_url,
        "serverAlive": server_is_alive,
        "lastProbe": dict(state.last_probe),
        "serverConfigured": server_is_configured,
        "autostart": server_autostart,
        "showConsole": show_console,
        "processAlive": proc_alive,
        "processLifecycle": ("exited" if proc_returncode is not None else state.lifecycle),
        "processReturncode": proc_returncode,
        "serverExe": server_exe,
        "model": model,
        "vae": vae,
        "llm": llm,
        "loraDir": lora_dir,
        "loraFile": lora_file,
        "loraWeight": lora_weight,
        "loraPromptTags": lora_prompt_tags,
        "commandMode": command_mode,
        "commandTemplate": command_template,
        "templateRepair": template_repair,
        "manualExtraArgs": manual_extra_args,
        "effectiveExtraArgs": effective_extra_args,
        "command": state.last_command or command,
        "logFile": log_file,
        "lastStartError": state.last_start_error,
        "lastExit": state.last_exit,
        "logTail": tail_text_file(log_file, 16000) if include_log_tail and log_file else "",
    }


def _probe_existing(
    state: SdcppServerState, server_is_alive: ServerIsAlive, server_autostart: bool, log_event: LogEvent
) -> bool | None:
    ready = server_is_alive()
    if ready is True or state.process is None:
        return ready
    if state.process.poll() is not None:
        cleanup_server_process(state, log_event, "exited")
    elif state.startup_deadline is not None and time.monotonic() < state.startup_deadline:
        # A cancelled image batch may have left our shared child warming up.
        return None
    elif ready is False and server_autostart and not state.shutdown_requested.wait(0.5):
        # Give an unhealthy owned server a second probe before restarting.
        return server_is_alive()
    return ready


def _publish_ready(state: SdcppServerState, log_event: LogEvent) -> bool:
    # The tracked child can exit while a different server answers the probe.
    if state.process is not None and state.process.poll() is not None:
        cleanup_server_process(state, log_event, "exited")
    state.startup_deadline = None
    state.lifecycle = "ready" if state.process is not None else "external"
    return True


def _await_readiness(
    state: SdcppServerState,
    server_is_alive: ServerIsAlive,
    server_url: str,
    startup_timeout: int,
    log_event: LogEvent,
    tail_text_file: TailTextFile,
    *,
    launched: bool,
) -> bool:
    state.lifecycle = "starting"
    timeout = max(5, startup_timeout)
    deadline = state.startup_deadline or time.monotonic() + timeout
    if launched:
        # The startup budget belongs to the child, even if its first caller
        # cancels and a later craft resumes waiting for the same process.
        state.startup_deadline = deadline
    delay = 0.0 if launched else 1.0
    while (remaining := deadline - time.monotonic()) > 0:
        raise_if_image_cancelled()
        if state.shutdown_requested.wait(min(delay, remaining)):
            return False
        raise_if_image_cancelled()
        if time.monotonic() >= deadline:
            break
        ready = server_is_alive()
        if state.shutdown_requested.is_set():
            return False
        if ready is True and time.monotonic() < deadline:
            log_event("info", "stable-diffusion.cpp server is ready", {"url": server_url, "logFile": state.last_log_file})
            return _publish_ready(state, log_event)
        if state.process is not None and (code := state.process.poll()) is not None:
            state.last_start_error = f"sd.cpp exited during startup with code {code}"
            tail = tail_text_file(state.last_log_file, 16000) if state.last_log_file else ""
            state.last_exit = {"returncode": code, "logTail": tail}
            log_event("warn", "stable-diffusion.cpp server exited during startup", {
                "returncode": code, "logFile": state.last_log_file, "logTail": tail[-2000:],
            })
            cleanup_server_process(state, log_event, "startup_exited")
            return False
        delay = 1.0
    state.last_start_error = f"startup timeout after {timeout}s"
    timeout_tail = tail_text_file(state.last_log_file, 16000)[-2000:] if state.last_log_file else ""
    log_event("warn", "stable-diffusion.cpp server startup timeout", {
        "url": server_url, "timeout": timeout, "cmd": state.last_command,
        "logFile": state.last_log_file, "logTail": timeout_tail,
    })
    if state.startup_deadline is not None:
        cleanup_server_process(state, log_event, "startup_timeout")
    else:
        state.lifecycle = "failed"
    return False


def ensure_server(
    *,
    state: SdcppServerState,
    root: Path,
    cache_dir: Path,
    server_url: str,
    server_autostart: bool,
    startup_timeout: int,
    show_console: bool,
    server_log_file: str,
    server_is_alive: ServerIsAlive,
    build_command: BuildCommand,
    stringify_cmd: StringifyCommand,
    log_event: LogEvent,
    tail_text_file: TailTextFile,
    process_env: dict[str, str] | None = None,
    diagnostics_enabled: bool = True,
) -> bool:
    """Ensure persistent sd.cpp server is alive, optionally autostarting it."""
    with _image_admission(state.lock):
        if state.shutdown_requested.is_set():
            return False
        state.last_start_error = ""
        ready = _probe_existing(state, server_is_alive, server_autostart, log_event)
        raise_if_image_cancelled()
        if state.shutdown_requested.is_set():
            return False
        if ready is True:
            return _publish_ready(state, log_event)
        if ready is None:
            # Someone is already starting a model. Never launch a competing
            # process or kill an existing one just because loading is slow.
            return _await_readiness(state, server_is_alive, server_url, startup_timeout, log_event, tail_text_file, launched=False)
        if not server_autostart:
            state.lifecycle = "unknown"
            return False
        install_cleanup_handlers(state, log_event)
        if state.process is not None:
            cleanup_server_process(state, log_event, "restart_unhealthy")
            if state.process is not None:
                state.last_start_error = "previous sd.cpp server has not exited"
                return False
        if state.shutdown_requested.is_set():
            return False
        raise_if_image_cancelled()
        state.lifecycle = "starting"
        log_handle = None
        spawned_process: subprocess.Popen | None = None
        state.last_command = state.last_log_file = ""
        try:
            cmd, shell = build_command()
            state.last_command = stringify_cmd(cmd)
            log_path = Path(server_log_file) if server_log_file else (cache_dir / "sdcpp_server.log")
            state.last_log_file = str(log_path) if diagnostics_enabled else ""
            log_event("info", "starting stable-diffusion.cpp persistent server", {
                "cmd": state.last_command, "shell": shell, "url": server_url,
                "showConsole": show_console, "logFile": state.last_log_file,
            })
            creationflags = 0
            stdout_target = None
            stderr_target = None
            if not diagnostics_enabled:
                stdout_target = stderr_target = subprocess.DEVNULL
            else:
                # Always persist both streams, including when a console is requested.
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_handle = open(log_path, "a", encoding="utf-8", errors="replace")
                log_handle.write("\n\n===== sd.cpp start " + time.strftime("%Y-%m-%d %H:%M:%S") + " =====\n")
                log_handle.write(state.last_command + "\n")
                log_handle.flush()
                stdout_target = log_handle
                stderr_target = subprocess.STDOUT
            start_new_session = os.name != "nt"
            if os.name == "nt":
                creationflags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                creationflags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
            spawned_process = subprocess.Popen(
                cmd,
                shell=shell,
                cwd=str(root),
                env=process_env,
                stdout=stdout_target,
                stderr=stderr_target,
                text=False if stdout_target is None else True,
                creationflags=creationflags,
                start_new_session=start_new_session,
            )
            state.process = spawned_process
            setattr(spawned_process, "_infini_process_group", bool(start_new_session or creationflags & getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)))
            # The Popen object does not keep this handle alive reliably across implementations if it is GC'd.
            # Store it as a private attribute so logs keep flowing while the process lives.
            if log_handle is not None:
                setattr(spawned_process, "_infini_log_handle", log_handle)
            if os.name == "nt" and show_console and diagnostics_enabled and state.log_viewer is None:
                # A separate viewer tails the same file; sd-server remains the owned
                # process, so its actual return code and process tree are preserved.
                viewer_env = dict(os.environ)
                viewer_env["INFINI_SDCPP_LOG_VIEW"] = str(log_path.resolve())
                try:
                    state.log_viewer = subprocess.Popen(
                        ["powershell.exe", "-NoProfile", "-Command",
                         "Get-Content -LiteralPath $env:INFINI_SDCPP_LOG_VIEW -Wait"],
                        env=viewer_env,
                        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                    )
                except OSError as e:
                    log_event("warn", "could not open sd.cpp log viewer", {"error": repr(e), "logFile": state.last_log_file})
        except Exception as error:
            if spawned_process is not None:
                cleanup_server_process(state, log_event, "startup_failed")
            if log_handle is not None and log_handle is not getattr(state.process, "_infini_log_handle", None):
                try:
                    log_handle.close()
                except (OSError, ValueError):
                    pass
            state.lifecycle = "failed" if state.process is None else "unknown"
            state.last_start_error = repr(error)
            log_event("warn", "failed to start stable-diffusion.cpp server", {
                "error": state.last_start_error, "cmd": state.last_command, "logFile": state.last_log_file,
            })
            return False
        return _await_readiness(state, server_is_alive, server_url, startup_timeout, log_event, tail_text_file, launched=True)
