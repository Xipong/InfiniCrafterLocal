"""Soft txt2img preferences. Only configured path indices and formats can win."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from threading import Lock
from typing import Any

from infini_local.core.images.errors import ImageBackendConfigurationError


Route = tuple[int, str]  # 1-based index into configured paths, payload style
_STYLES = ("a1111", "sdcpp", "openai")


def candidates(paths: list[str], style: str) -> list[Route]:
    if style != "auto" and style not in _STYLES:
        raise ImageBackendConfigurationError("Unknown INFINI_SDCPP_SERVER_PAYLOAD_STYLE (auto, a1111, sdcpp, openai)")
    styles = _STYLES if style == "auto" else (style,)
    seen: set[str] = set()
    routes: list[Route] = []
    for index, path in enumerate(paths, 1):
        if path not in seen:
            seen.add(path)
            routes.extend((index, fmt) for fmt in styles)
    return routes


def _read_preference(file: Path, routes: list[Route]) -> Route | None:
    try:
        with file.open("rb") as stream:
            raw = stream.read(129)
        if len(raw) > 128:
            return None
        row = json.loads(raw)
        if isinstance(row, dict) and type(row.get("pathIndex")) is int:
            route = (row["pathIndex"], row.get("style"))
            if route in routes:
                return route
    except (OSError, ValueError):
        pass
    return None


class Txt2ImgHistory:
    """One running server has one configuration. Never lock around HTTP or decoding."""

    def __init__(self) -> None:
        self.last: dict[str, Any] = {}
        self._lock = Lock()
        self._file: Path | None = None
        self._preferred: Route | None = None
        self._serial = self._published = 0

    def begin(self, cache_dir: Path, routes: list[Route], *, url: str, paths: list[str],
              style: str, model: str, executable: str, autostart: bool) -> tuple[int, Route | None]:
        file = None
        if len(routes) > 1:
            scope = json.dumps([url, paths, style, model, executable, autostart], separators=(",", ":"))
            file = cache_dir / "sdcpp-routes-v1" / (hashlib.sha256(scope.encode()).hexdigest() + ".json")
        with self._lock:
            self._serial += 1
            if file != self._file:
                self._file = file
                self._preferred = _read_preference(file, routes) if file else None
                self._published = self._serial  # Ignore late completions for the old configuration.
            return self._serial, self._preferred

    def finish(self, serial: int, preferred: Route | None, route: Route, attempts: int,
               outcome: str, *, rejected: bool) -> None:
        selection = "none"
        if preferred:
            selection = ("reused" if route == preferred else "recovered") if outcome == "delivered" else "missed"
        with self._lock:
            if serial < self._published:
                return
            self._published = serial
            self.last = {"outcome": outcome, "attempts": attempts, "pathIndex": route[0],
                         "style": route[1], "preference": selection}
            if self._file is None:
                return
            # A transient outage or a cancelled job is not evidence of a protocol change.
            winner = route if outcome == "delivered" else None
            if winner == self._preferred or (winner is None and (not rejected or preferred != self._preferred)):
                return
            self._preferred = winner
            try:
                if winner:
                    from infini_local.storage.world_storage import atomic_write_json

                    atomic_write_json(self._file, {"pathIndex": winner[0], "style": winner[1]})
                else:
                    self._file.unlink(missing_ok=True)
            except OSError:
                # The in-memory preference still works in a read-only cache.
                pass
