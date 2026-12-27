"""Exercise the byte boundary before any reservation JSON is parsed."""

import gzip
import random
import sys
import unittest
import zlib
from unittest.mock import Mock, patch

from stock_pick_lab.forecast_codec import STORED_OVERHEAD, compress, decompress


class ForecastCodecTests(unittest.TestCase):
    def test_repeatable_member_without_filename_or_timestamp(self):
        raw = ('{"issuer":"Fictional Δ","probability":null}\n' * 100).encode()
        stored = compress(raw, limit=len(raw))
        self.assertEqual(stored, compress(raw, limit=len(raw) + 1))
        self.assertEqual(stored[:8], b"\x1f\x8b\x08\x00\x00\x00\x00\x00")
        self.assertLess(len(stored), len(raw))
        self.assertEqual(gzip.decompress(stored), raw)
        self.assertEqual(decompress(stored, limit=len(raw)), raw)

    def test_empty_and_incompressible_inputs_at_the_exact_raw_limit(self):
        for raw in (b"", random.Random(329).randbytes(100_000)):
            stored = compress(raw, limit=len(raw))
            self.assertGreater(len(stored), len(raw))
            self.assertEqual(decompress(stored, limit=len(raw)), raw)
        with self.assertRaises(ValueError):
            compress(b"X", limit=0)
        with self.assertRaises(ValueError):
            decompress(gzip.compress(b"X", mtime=0), limit=0)

    def test_storage_ceiling_checked_before_inflating_even_valid_members(self):
        self.assertEqual(STORED_OVERHEAD, 65536)
        raw = b"x"
        member = gzip.compress(raw, mtime=0)

        def padded(size):
            # A legal optional extra field increases storage without changing the payload.
            n = size - len(member) - 2
            return (member[:3] + b"\x04" + member[4:10] + n.to_bytes(2, "little")
                    + bytes(n) + member[10:])

        ceiling = len(raw) + STORED_OVERHEAD
        self.assertEqual(decompress(padded(ceiling), limit=len(raw)), raw)
        above = padded(ceiling + 1)
        self.assertEqual(gzip.decompress(above), raw)
        with (patch.object(zlib, "decompressobj", side_effect=AssertionError),
              self.assertRaises(ValueError)):
            decompress(above, limit=len(raw))

    def test_expansion_is_bounded_during_decode(self):
        stored = gzip.compress(b"A" * 1_000_000, mtime=0)
        decoder = Mock(wraps=zlib.decompressobj(16 + zlib.MAX_WBITS))
        with patch.object(zlib, "decompressobj", return_value=decoder), self.assertRaises(ValueError):
            decompress(stored, limit=40)
        decoder.decompress.assert_called_once_with(stored, 41)
        decoder.flush.assert_not_called()

    def test_every_truncation_bad_wrapper_checksum_and_suffix_is_rejected(self):
        raw = b"fictional forecast"
        stored = gzip.compress(raw, mtime=0)
        self.assertEqual(decompress(stored, limit=100), raw)
        for length in range(len(stored)):
            with self.subTest(length=length), self.assertRaises(ValueError):
                decompress(stored[:length], limit=100)
        for offset in (0, 2, -8, -4):  # magic, method, CRC, uncompressed size
            damaged = bytearray(stored)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                decompress(bytes(damaged), limit=100)
        for invalid in (raw, zlib.compress(raw), stored + stored, stored + gzip.compress(b"", mtime=0),
                        stored + b"\x00", stored + b"\n", stored + b"garbage"):
            with self.subTest(length=len(invalid)), self.assertRaises(ValueError):
                decompress(invalid, limit=100)

    def test_only_bytes_and_bounded_integer_limits(self):
        for operation, data in ((compress, b""), (decompress, gzip.compress(b"", mtime=0))):
            for limit in (False, True, -1, 50.0, None, sys.maxsize):
                with self.subTest(limit=limit), self.assertRaises(ValueError):
                    operation(data, limit=limit)
            for invalid in (None, "bytes", bytearray(data)):
                with self.subTest(kind=type(invalid)), self.assertRaises(ValueError):
                    operation(invalid, limit=50)
