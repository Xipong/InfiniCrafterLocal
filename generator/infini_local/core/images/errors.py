"""Small adapter failure contract; image quality/PNG validation lives elsewhere."""
from __future__ import annotations

from concurrent.futures import CancelledError
from contextvars import ContextVar
from threading import Event


# Each parallel worker runs in a private context, with a shared signal only
# for its own craft. A synchronous image request has no batch to cancel.
IMAGE_BATCH_CANCELLED = ContextVar[Event | None]("image_batch_cancelled", default=None)


def raise_if_image_cancelled() -> None:
    signal = IMAGE_BATCH_CANCELLED.get()
    if signal is not None and signal.is_set():
        raise CancelledError("image batch closed")


class ImageBackendError(RuntimeError):
    def __init__(self, message: str, *, category: str, retryable: bool) -> None:
        self.category = category
        self.retryable = retryable
        super().__init__(message[:2000])


class ImageBackendConfigurationError(ImageBackendError):
    """Selected adapter cannot run with the supplied configuration."""

    def __init__(self, message: str) -> None:
        super().__init__(message, category="configuration", retryable=False)
