"""The C heap's free pages back to the system (#580): glibc keeps inside its arenas what docling's
threads free, and the paper-pdf inference worker grew to its memory limit without this
(docs/validation/580)."""

import ctypes

_malloc_trim = getattr(ctypes.CDLL(None), "malloc_trim", None)
if _malloc_trim is not None:
    _malloc_trim.argtypes = [ctypes.c_size_t]


def release() -> None:
    """glibc's malloc_trim(0): every whole free page inside every arena goes back to the system,
    and the main arena's top is trimmed; a thread arena's top is not. A no-op without glibc."""
    if _malloc_trim is not None:
        _malloc_trim(0)
