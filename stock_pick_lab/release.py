"""Compare a saved implementation pin with a local wheel, without loading its code."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import stat
import struct
import zipfile
import zlib
from pathlib import Path

from . import provenance
from .arithmetic import checked_float
from .evidence import _day
from .snapshot import _encode, _unique

_PART = r"(?:0|[1-9][0-9]*)"
_VERSION = rf"{_PART}\.{_PART}\.{_PART}(?:(?:a|b|rc){_PART})?(?:\.post{_PART})?(?:\.dev{_PART})?"
_AUXILIARY = {
    "__main__", "choice_dashboard", "collection", "dashboard", "dashboard_chart", "exposure", "forecast_capacity", "levels",
    "model_check", "order_dashboard", "paired_dashboard", "pick_affordability", "pick_dashboard", "picks",
    "ranking_dashboard", "reaction_dashboard", "release", "server", "setup", "stop_demo", "tool_results",
    "trial_dashboard",
}
_REQUIRED_METADATA = ("METADATA", "WHEEL", "RECORD")
_OPTIONAL_METADATA = ("licenses/LICENSE", "LICENSE", "entry_points.txt", "top_level.txt")
_MAX_ARCHIVE = 12_000_000
_MAX_ENTRY = 2_000_000
_MAX_TOTAL = 16_000_000
# Bound the directory by the installed allowlist, including one bundled skill.
_MAX_ENTRIES = len(set(provenance._MODULES) | _AUXILIARY) + len(_REQUIRED_METADATA) + len(_OPTIONAL_METADATA) + 1


class _InvalidRelease(ValueError):
    """Safe error without a local path or values from an input file."""


def _check(ok, message):
    if not ok:
        raise _InvalidRelease(message)


def _local(path, limit):
    _check(not str(path).replace("\\", "/").startswith("//"), "Use local files only")
    _check(not any(p.is_symlink() for p in (path, *path.parents)), "Symlinks are unsupported")
    info = path.stat()
    _check(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, "Invalid or oversized input file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _check(len(raw) == info.st_size, "Input changed while reading")
    return raw


def _hex(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value)


def _record(raw):
    data = json.loads(raw.decode("utf8"), object_pairs_hook=_unique, parse_float=checked_float)
    _check(type(data) is dict and type(data.get("format")) is int, "Expected a snapshot or plan")
    pin = data.get("implementation")
    _check(type(pin) is dict and set(pin) == {"scheme", "release", "sha256"}
           and pin["scheme"] == provenance._SCHEME and _hex(pin["sha256"])
           and type(pin["release"]) is str and len(pin["release"]) <= 64
           and re.fullmatch(_VERSION, pin["release"], re.ASCII), "Missing or unsupported implementation pin")
    settings = data.get("settings")
    _check(type(settings) is dict and type(settings.get("horizon")) is int and settings["horizon"] == 5
           and {"exchange", "capital", "limit", "cost_bps"} <= settings.keys(), "Expected a five-session record")
    if data["format"] == 2:
        choices = data.get("choices")
        _check(type(choices) is dict and choices.get("implementation") == pin,
               "Missing or inconsistent nested economic pin")
        _check(type(data.get("candidates")) is list and type(choices.get("choices")) is list
               and _hex(data.get("input_sha256")) and choices["signal_date"] == data["cutoff"]
               and _day(data["cutoff"]).isoformat() == data["cutoff"],
               "Invalid economic snapshot")
        body = {k: v for k, v in data.items() if k != "record_sha256"}
        _check(hashlib.sha256(_encode(body)).hexdigest() == data.get("record_sha256"),
               "Economic snapshot checksum mismatch")
        return "economic_snapshot", pin
    _check(data["format"] == 1 and {"selection", "execution", "funding"} <= data.keys()
           and _hex(data.get("base_input_id")) and _hex(data.get("calendar_sha256"))
           and type(data.get("windows")) is int and data["windows"] > 0
           and _day(data["through"]) < _day(data["first_signal"]) < _day(data["last_exit"]), "Invalid plan")
    _encode(data)  # Reject non-finite numeric fields anywhere in the plan.
    if data.get("experiment") == "annual-stop-distance-v1":
        if "reference_id" in data or "reference_set_id" in data:
            _check(_hex(data.get("reference_id"))
                   and ("reference_set_id" not in data or _hex(data["reference_set_id"])),
                   "Invalid recorded forecast control")
        _check(data.get("primary") == "top_3" and data.get("year") == _day(data["first_signal"]).year
               and _day(data["last_exit"]) < _day(data["holdout_start"]), "Invalid stop study plan")
        return "stop_plan", pin
    if "experiment" in data:
        _check(data.get("primary") == "calls" and _hex(data.get("model_id")), "Invalid forecast plan")
        if "horizon_models" in data or "horizon_policy" in data:
            bundle, policy = data.get("horizon_models"), data.get("horizon_policy")
            _check(type(bundle) is dict and type(policy) is dict
                   and hashlib.sha256(_encode(bundle)).hexdigest() == policy.get("models_id"),
                   "Inconsistent frozen horizon models")
        return "forecast_plan", pin
    _check(data.get("primary") == "top_3", "Expected a study plan")
    return "study_plan", pin


def _headers(raw, required):
    header = raw.decode("utf8").replace("\r\n", "\n").partition("\n\n")[0]
    _check("\r" not in header and "\0" not in header, "Invalid wheel metadata")
    result, previous = {}, None
    for line in header.splitlines():
        if line.startswith((" ", "\t")):
            _check(previous and previous not in required, "Ambiguous wheel metadata")
            continue
        name, sep, value = line.partition(":")
        _check(sep and re.fullmatch("[A-Za-z0-9-]+", name), "Invalid wheel metadata header")
        previous = name.lower()
        if previous in required:
            _check(previous not in result, "Duplicate wheel metadata")
            result[previous] = value.strip()
    _check(result.keys() == required, "Missing wheel metadata")
    return result


def _metadata(files, folder, version):
    meta = _headers(files[folder + "METADATA"], {"metadata-version", "name", "version"})
    _check(meta["name"] == "stock-pick-lab" and meta["version"] == version
           and re.fullmatch(r"2\.[0-9]+", meta["metadata-version"]), "Wheel identity mismatch")
    wheel = _headers(files[folder + "WHEEL"], {"wheel-version", "root-is-purelib", "tag"})
    _check(wheel == {"wheel-version": "1.0", "root-is-purelib": "true", "tag": "py3-none-any"},
           "Unsupported wheel format")
    manifest = folder + "RECORD"
    seen = set()
    for name, digest, size in csv.reader(io.StringIO(files[manifest].decode("utf8")), strict=True):
        _check(name in files and name not in seen, "Unrecognized or duplicate wheel RECORD entry")
        seen.add(name)
        if name == manifest:
            _check(not digest and not size, "Invalid wheel RECORD self-reference")
        else:
            body = files[name]
            checksum = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b"=").decode("ascii")
            _check(digest == "sha256=" + checksum and size == str(len(body)), "Wheel RECORD mismatch")
    _check(seen == files.keys(), "Incomplete wheel RECORD")


def _member(raw, info, offset):
    # Require one unambiguous local header per directory item. Limit output even
    # if a compressed stream produces more bytes than its declared size.
    header = struct.unpack_from("<4s5H3L2H", raw, offset)
    magic, _, flags, method, _, _, crc, packed, size, name_size, extra = header
    start = offset + 30 + name_size
    end = start + packed
    _check(magic == b"PK\x03\x04" and not extra and offset == info.header_offset
           and raw[offset + 30:start] == info.filename.encode("ascii")
           and flags == info.flag_bits and not flags & ~0x800 and method == info.compress_type
           and (crc, packed, size) == (info.CRC, info.compress_size, info.file_size)
           and size <= _MAX_ENTRY and end <= len(raw), "Invalid or oversized wheel member")
    body = raw[start:end]
    if method == zipfile.ZIP_DEFLATED:
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        body = decoder.decompress(body, size + 1)
        _check(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
               "Invalid or oversized compressed member")
    else:
        _check(method == zipfile.ZIP_STORED, "Unsupported wheel compression")
    _check(len(body) == size and zlib.crc32(body) == crc, "Wheel member integrity failure")
    return body, end


def _sources(raw, version):
    stem = "stock_pick_lab-" + version
    folder = stem + ".dist-info/"
    required = {f"stock_pick_lab/{name}.py" for name in provenance._MODULES}
    required.update(folder + name for name in _REQUIRED_METADATA)
    allowed = required | {f"stock_pick_lab/{name}.py" for name in _AUXILIARY}
    allowed.update(folder + name for name in _OPTIONAL_METADATA)
    allowed.add(stem + ".data/data/share/stock-pick-lab/skills/stock-pick-lab/SKILL.md")

    # Bound the central directory before allowing ZipFile to materialize its index.
    magic, disk, start, entries, count, size, directory, comment = struct.unpack("<4s4H2LH", raw[-22:])
    _check(magic == b"PK\x05\x06" and not (disk or start or comment) and 0 < entries == count <= _MAX_ENTRIES
           and size <= _MAX_ENTRIES * 4096 and directory + size == len(raw) - 22, "Invalid wheel directory")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        _check(len(infos) == count and sum(i.file_size for i in infos) <= _MAX_TOTAL,
               "Invalid or oversized wheel directory")
        files, offset = {}, 0
        for info in sorted(infos, key=lambda entry: entry.header_offset):
            name = info.filename
            _check(info.orig_filename == name and name in allowed and name not in files
                   and not info.extra and not info.comment and not info.external_attr & 0x10
                   and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG),
                   "Unexpected, duplicate or non-regular wheel member")
            files[name], offset = _member(raw, info, offset)
    _check(offset == directory, "Unaccounted wheel content")
    _check(required <= files.keys(), "Missing essential replay modules or wheel metadata")
    _metadata(files, folder, version)
    return provenance._source_hash(lambda name: files[f"stock_pick_lab/{name}.py"])


def verify_release(record_path: Path, wheel_path: Path) -> dict:
    """Check a retained pure-Python distribution against an economic record offline."""
    try:
        record_path, wheel_path = Path(record_path), Path(wheel_path)
        match = re.fullmatch(rf"stock_pick_lab-({_VERSION})-py3-none-any\.whl", wheel_path.name, re.ASCII)
        _check(match and len(match[1]) <= 64, "Use a canonical stock_pick_lab pure-Python wheel filename")
        record = _local(record_path, 16_000_000)
        kind, pin = _record(record)
        raw = _local(wheel_path, _MAX_ARCHIVE)
        wheel = {"release": match[1], "scheme": provenance._SCHEME, "sha256": _sources(raw, match[1])}
    except _InvalidRelease:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError,
            NotImplementedError, struct.error, csv.Error, zipfile.BadZipFile, zlib.error):
        raise ValueError("Malformed or unreadable record or release wheel") from None
    try:
        installed = provenance.implementation_pin()
    except provenance.ReplayVersionError:
        installed = None
    return {
        "record_kind": kind, "record_sha256": hashlib.sha256(record).hexdigest(),
        "wheel_sha256": hashlib.sha256(raw).hexdigest(), "record_implementation": pin,
        "wheel_implementation": wheel, "installed_implementation": installed,
        "record_matches_wheel": wheel == pin, "installed_matches_record": installed == pin,
        "authenticity_verified": False,
        "limitations": [
            "Only the named evaluator modules and release are compared to the supplied pin.",
            "A matching wheel does not prove authorship, capture time, evidence quality or runtime equality.",
            "No archived code was executed. No installation or performance claim is authorized.",
        ],
    }
