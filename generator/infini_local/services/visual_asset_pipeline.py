from __future__ import annotations

import re
from pathlib import Path
from typing import Any


class ImageOutputIOError(OSError):
    """An actual local image-output filesystem operation failed, not decoding."""



def write_image_bytes(path: Path, raw: bytes) -> None:
    """Keep disk errors distinct from transport/base64/provider content errors."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    except OSError as exc:
        raise ImageOutputIOError("image bytes write failed") from exc


def save_image_output(image: Any, path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        metadata = image.info.get("infini.chroma-key")
        if metadata is not None:
            from PIL.PngImagePlugin import PngInfo
            info = PngInfo()
            info.add_text("infini.chroma-key", metadata)
            image.save(path, pnginfo=info)
        else:
            image.save(path)
    except OSError as exc:
        raise ImageOutputIOError("processed image write failed") from exc


def load_image_input(path: str, image_cls: Any) -> Any:
    try:
        with image_cls.open(path) as source:
            return source.convert("RGBA")
    except OSError as exc:
        # UnidentifiedImageError and Pillow's truncated-image OSError have no
        # filesystem errno. They remain bounded technical-quality failures.
        if exc.errno is not None:
            raise ImageOutputIOError("image input filesystem read failed") from exc
        raise


# Quality tags alone are not a subject. Inside an authored description these
# words, numbers and punctuation may be literal artwork and must stay intact.
_QUALITY_TAGS = frozenset({
    "masterpiece", "best quality", "high quality", "ultra-detailed", "ultra detailed",
    "highly detailed", "extremely detailed", "absurdres", "8k", "4k", "lowres",
    "low resolution", "low quality", "worse quality", "worst quality", "bad anatomy",
    "jpeg artifacts", "watermark", "no watermark", "blurry",
})


def truncate_prompt_at_boundary(text: str, limit: int) -> str:
    """Trim prompt text without leaving a broken word or half instruction."""
    value = re.sub(r"\s+", " ", str(text or "")).strip(" ,.;")
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    window = value[:limit + 1]
    minimum = max(24, int(limit * 0.55))
    cut = -1
    for separator in (". ", "; ", ", ", " "):
        candidate = window.rfind(separator)
        if candidate >= minimum:
            cut = candidate + (1 if separator != " " else 0)
            break
    if cut < 0:
        cut = limit
    return value[:cut].rstrip(" ,.;")


def compact_zimage_asset_prompt(parts: list[str], role: str, limit: int = 1800) -> str:
    """Build a subject-first prompt while preserving the final technical guard.

    Character slicing used to cut prompts mid-sentence and could remove the chroma/one-
    subject guard entirely. The last part is the caller-owned technical guard; reserve it
    and compact only the descriptive body. No item semantics are added here.
    """
    # The first part already reached the backend as the selected subject.
    # A grid such as 2x3 is not necessarily a resolution, and a word such as
    # "signature" may describe a motif. Never rewrite words within any part.
    cleaned = list(dict.fromkeys(
        text for raw in parts if (text := re.sub(r"\s+", " ", str(raw or "")).strip(" ,.;"))
    ))
    if not any(token.strip().casefold() not in _QUALITY_TAGS
               for text in cleaned for token in re.split("[,;]", text) if token.strip()):
        raise ValueError(f"{role}: explicit non-empty image prompt content required")

    if len(cleaned) == 1:
        return truncate_prompt_at_boundary(cleaned[0], max(1, limit - 1)).rstrip(".") + "."

    guard = cleaned[-1].rstrip(".")
    reserved = min(len(guard), max(120, limit // 2))
    if len(guard) > reserved:
        guard = truncate_prompt_at_boundary(guard, reserved)
    body_limit = max(1, limit - len(guard) - 3)
    # When all of the first part fits, a sentence boundary in its middle
    # must not win over the end of the subject just to fit extra retry prose.
    body = truncate_prompt_at_boundary(cleaned[0], body_limit)
    # Partial composition instructions can reverse the intended constraint.
    for extra in cleaned[1:-1]:
        if len(body) + 2 + len(extra) <= body_limit:
            body += ". " + extra
    return ". ".join(part for part in (body, guard) if part) + "."
