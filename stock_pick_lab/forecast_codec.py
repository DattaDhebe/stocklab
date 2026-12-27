"""One bounded gzip member per compressed forecast reservation."""

from __future__ import annotations

import gzip
import io
import sys
import zlib

STORED_OVERHEAD = 65_536


def _check(data, limit):
    if type(data) is not bytes or type(limit) is not int or not 0 <= limit < sys.maxsize:
        raise ValueError("Expected forecast bytes and a nonnegative size limit")


def compress(raw: bytes, *, limit: int) -> bytes:
    """Compress the exact original bytes without recording a file name or wall clock."""
    _check(raw, limit)
    if len(raw) > limit:
        raise ValueError("Forecast exceeds the uncompressed size limit")
    stream = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=stream, compresslevel=6, mtime=0) as member:
        member.write(raw)
    stored = stream.getvalue()
    if len(stored) > limit + STORED_OVERHEAD:
        raise ValueError("Compressed forecast exceeds the storage limit")
    return stored


def decompress(stored: bytes, *, limit: int) -> bytes:
    """Require a complete gzip trailer and reject any bytes beyond the first member."""
    _check(stored, limit)
    if len(stored) > limit + STORED_OVERHEAD:
        raise ValueError("Compressed forecast exceeds the storage limit")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        # One extra byte detects expansion past the boundary. A zero ceiling
        # would disable the zlib limit, and flush() could expand the rest.
        raw = decoder.decompress(stored, limit + 1)
    except zlib.error:
        raise ValueError("Invalid gzip forecast record") from None
    if len(raw) > limit:
        raise ValueError("Forecast exceeds the uncompressed size limit")
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError("Expected exactly one complete gzip forecast record")
    return raw
