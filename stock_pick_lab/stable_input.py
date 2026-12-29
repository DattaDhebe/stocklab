"""Bounded, byte-exact reads for local inputs that must survive validation."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

_CHUNK = 64 * 1024
_WINDOWS = os.name == "nt"
_CHANGED = "Input changed during validation. Retry with stable local files."


def file_identity(info: os.stat_result) -> tuple[int, ...]:
    """Compare an open regular file with the path naming it, ignoring access time."""
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Supply a regular local input file")
    # On Windows, stat and fstat can disagree on whether ctime describes
    # creation or a later metadata change. Compare creation times explicitly
    # when available. Older Windows runtimes report creation in both views.
    stamp = getattr(info, "st_birthtime_ns", info.st_ctime_ns) if _WINDOWS else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, stamp


def file_version(info: os.stat_result) -> tuple[int, ...]:
    """Keep the change time when rechecking the same path or the same handle."""
    return (*file_identity(info), info.st_ctime_ns)


@dataclass(frozen=True)
class Snapshot:
    path: Path = field(repr=False)
    limit: int
    sha256: str
    _identity: tuple[int, ...]

    def check(self) -> None:
        """Hash again without holding another copy in memory."""
        if _scan(self.path, self.limit, None) != self:
            raise ValueError(_CHANGED)

    def _check_identity(self) -> None:
        try:
            if file_version(self.path.stat()) != self._identity:
                raise ValueError(_CHANGED)
        except OSError:
            raise ValueError("Local input is no longer available") from None


def _scan(path: Path, limit: int, buffer: BytesIO | None) -> Snapshot:
    if type(limit) is not int or limit < 0:
        raise ValueError("Supply a nonnegative byte limit")
    try:
        info = path.stat()
        identity = file_version(info)
        if info.st_size > limit:
            raise ValueError(f"Input exceeds the limit of {limit} bytes")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if file_identity(opened) != file_identity(info):
                raise ValueError(_CHANGED)
            remaining = info.st_size
            while remaining:
                chunk = source.read(min(remaining, _CHUNK))
                if not chunk:
                    raise ValueError(_CHANGED)
                remaining -= len(chunk)
                digest.update(chunk)
                if buffer is not None:
                    buffer.write(chunk)
            if source.read(1) or file_version(os.fstat(source.fileno())) != file_version(opened):
                raise ValueError(_CHANGED)
    except OSError:
        raise ValueError("Cannot read local input file") from None
    receipt = Snapshot(path, limit, digest.hexdigest(), identity)
    receipt._check_identity()
    return receipt


def read_snapshot(path: str | Path, limit: int) -> tuple[bytes, Snapshot]:
    """Read at most limit bytes plus a one-byte probe for unexpected growth."""
    with BytesIO() as buffer:
        receipt = _scan(Path(path).absolute(), limit, buffer)
        return buffer.getvalue(), receipt


def verify_identities(receipts: Iterable[Snapshot]) -> None:
    """Catch path replacements between the more expensive byte checks."""
    for receipt in receipts:
        receipt._check_identity()


def verify_snapshots(receipts: Iterable[Snapshot]) -> None:
    """Check bytes, then catch earlier files replaced while checking later ones."""
    receipts = tuple(receipts)
    for receipt in receipts:
        receipt.check()
    verify_identities(receipts)


@contextmanager
def staged_bytes(directory: Path, raw: bytes) -> Iterator[str]:
    """Flush a private sibling before making a complete file visible."""
    name = None
    try:
        with NamedTemporaryFile(dir=directory, delete=False) as tmp:
            name = tmp.name
            if tmp.write(raw) != len(raw):
                raise OSError("Incomplete local record")
            tmp.flush()
            os.fsync(tmp.fileno())
        yield name
    finally:
        if name is not None:
            os.unlink(name)


def publish_new(output: Path, raw: bytes, sources: Iterable[Snapshot]) -> None:
    """Create exclusively. Preserve a visible record even on a late input failure."""
    output = Path(output)
    sources = tuple(sources)
    with staged_bytes(output.parent, raw) as name:
        verify_snapshots(sources)
        os.link(name, output)
    try:
        verify_snapshots(sources)
    except ValueError as exc:
        raise ValueError(f"Record already published. Preserve it for review. {exc}") from None
