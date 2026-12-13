import ctypes
import threading

import pytest

from kp_canonicalization import memory

libc = ctypes.CDLL(None)
BLOCK = 64 * 1024
BLOCKS = 3200  # 200 MiB


def anon_kib() -> int:
    with open("/proc/self/status") as status:
        return next(int(line.split()[1]) for line in status if line.startswith("RssAnon:"))


def churn() -> list[int]:
    """Free 200 MiB of touched 64 KiB blocks in a thread of its own, as docling's stage threads
    do, each pinned by a live 32-byte block after it, so no arena can shrink by itself. Returns
    the pins."""
    libc.malloc.restype = ctypes.c_void_p
    blocks, pins = [], []
    for _ in range(BLOCKS):
        block = libc.malloc(BLOCK)
        ctypes.memset(block, 1, BLOCK)
        blocks.append(block)
        pins.append(libc.malloc(32))
    for block in blocks:
        libc.free(ctypes.c_void_p(block))
    return pins


@pytest.mark.skipif(not hasattr(libc, "malloc_trim"), reason="malloc_trim is glibc's")
def test_release_hands_the_pages_of_freed_blocks_back_to_the_system():
    pins: list[int] = []
    thread = threading.Thread(target=lambda: pins.extend(churn()))
    thread.start()
    thread.join()
    held = anon_kib()

    memory.release()
    after = anon_kib()
    for pin in pins:
        libc.free(ctypes.c_void_p(pin))

    # No baseline: memory an earlier test frees meanwhile made held - before flaky in CI (#580).
    assert held - after >= 150 * 1024


def test_release_asks_glibc_to_keep_no_padding(monkeypatch):
    calls = []
    monkeypatch.setattr(memory, "_malloc_trim", calls.append)

    memory.release()

    assert calls == [0]
