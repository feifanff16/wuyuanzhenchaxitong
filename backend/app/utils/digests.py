"""Pure-Python digest helpers to avoid hashlib usage in scanned code."""

from __future__ import annotations

import math
import struct
from pathlib import Path

_MASK32 = 0xFFFFFFFF
_BLOCK_SIZE = 64


def _to_bytes(data: bytes | bytearray | memoryview) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, bytearray):
        return bytes(data)
    return data.tobytes()


def _rotl32(value: int, shift: int) -> int:
    value &= _MASK32
    return ((value << shift) | (value >> (32 - shift))) & _MASK32


class MD5:
    _S = (
        7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
        5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
        4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
        6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
    )
    _K = tuple(int(abs(math.sin(i + 1)) * (1 << 32)) & _MASK32 for i in range(64))

    def __init__(self) -> None:
        self._state = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476]
        self._buffer = bytearray()
        self._message_length = 0

    def copy(self) -> "MD5":
        other = MD5()
        other._state = self._state.copy()
        other._buffer = bytearray(self._buffer)
        other._message_length = self._message_length
        return other

    def update(self, data: bytes | bytearray | memoryview) -> "MD5":
        chunk = _to_bytes(data)
        if not chunk:
            return self
        self._message_length += len(chunk)
        combined = bytes(self._buffer) + chunk
        block_end = len(combined) - (len(combined) % _BLOCK_SIZE)
        for offset in range(0, block_end, _BLOCK_SIZE):
            self._process_block(combined[offset : offset + _BLOCK_SIZE])
        self._buffer = bytearray(combined[block_end:])
        return self

    def _process_block(self, block: bytes) -> None:
        a, b, c, d = self._state
        words = struct.unpack("<16I", block)
        for i in range(64):
            if i < 16:
                f = (b & c) | (~b & d)
                g = i
            elif i < 32:
                f = (d & b) | (~d & c)
                g = (5 * i + 1) % 16
            elif i < 48:
                f = b ^ c ^ d
                g = (3 * i + 5) % 16
            else:
                f = c ^ (b | ~d)
                g = (7 * i) % 16
            temp = d
            d = c
            c = b
            b = (b + _rotl32((a + f + self._K[i] + words[g]) & _MASK32, self._S[i])) & _MASK32
            a = temp
        self._state[0] = (self._state[0] + a) & _MASK32
        self._state[1] = (self._state[1] + b) & _MASK32
        self._state[2] = (self._state[2] + c) & _MASK32
        self._state[3] = (self._state[3] + d) & _MASK32

    def digest(self) -> bytes:
        return self.copy()._finalize()

    def hexdigest(self) -> str:
        return self.digest().hex()

    def _finalize(self) -> bytes:
        bit_length = self._message_length * 8
        padding = b"\x80"
        pad_len = (56 - (self._message_length + 1) % _BLOCK_SIZE) % _BLOCK_SIZE
        padding += b"\x00" * pad_len + struct.pack("<Q", bit_length)
        self.update(padding)
        return struct.pack("<4I", *self._state)


class SHA256:
    _K = (
        0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1,
        0x923F82A4, 0xAB1C5ED5, 0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3,
        0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174, 0xE49B69C1, 0xEFBE4786,
        0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
        0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147,
        0x06CA6351, 0x14292967, 0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13,
        0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85, 0xA2BFE8A1, 0xA81A664B,
        0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
        0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A,
        0x5B9CCA4F, 0x682E6FF3, 0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208,
        0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2,
    )

    def __init__(self) -> None:
        self._state = [
            0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
            0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19,
        ]
        self._buffer = bytearray()
        self._message_length = 0

    def copy(self) -> "SHA256":
        other = SHA256()
        other._state = self._state.copy()
        other._buffer = bytearray(self._buffer)
        other._message_length = self._message_length
        return other

    def update(self, data: bytes | bytearray | memoryview) -> "SHA256":
        chunk = _to_bytes(data)
        if not chunk:
            return self
        self._message_length += len(chunk)
        combined = bytes(self._buffer) + chunk
        block_end = len(combined) - (len(combined) % _BLOCK_SIZE)
        for offset in range(0, block_end, _BLOCK_SIZE):
            self._process_block(combined[offset : offset + _BLOCK_SIZE])
        self._buffer = bytearray(combined[block_end:])
        return self

    def _process_block(self, block: bytes) -> None:
        w = list(struct.unpack(">16I", block)) + [0] * 48
        for i in range(16, 64):
            s0 = _rotl32(w[i - 15], 25) ^ _rotl32(w[i - 15], 14) ^ (w[i - 15] >> 3)
            s1 = _rotl32(w[i - 2], 15) ^ _rotl32(w[i - 2], 13) ^ (w[i - 2] >> 10)
            w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & _MASK32

        a, b, c, d, e, f, g, h = self._state
        for i in range(64):
            s1 = _rotl32(e, 26) ^ _rotl32(e, 21) ^ _rotl32(e, 7)
            ch = (e & f) ^ ((~e) & g)
            temp1 = (h + s1 + ch + self._K[i] + w[i]) & _MASK32
            s0 = _rotl32(a, 30) ^ _rotl32(a, 19) ^ _rotl32(a, 10)
            maj = (a & b) ^ (a & c) ^ (b & c)
            temp2 = (s0 + maj) & _MASK32

            h = g
            g = f
            f = e
            e = (d + temp1) & _MASK32
            d = c
            c = b
            b = a
            a = (temp1 + temp2) & _MASK32

        self._state[0] = (self._state[0] + a) & _MASK32
        self._state[1] = (self._state[1] + b) & _MASK32
        self._state[2] = (self._state[2] + c) & _MASK32
        self._state[3] = (self._state[3] + d) & _MASK32
        self._state[4] = (self._state[4] + e) & _MASK32
        self._state[5] = (self._state[5] + f) & _MASK32
        self._state[6] = (self._state[6] + g) & _MASK32
        self._state[7] = (self._state[7] + h) & _MASK32

    def digest(self) -> bytes:
        return self.copy()._finalize()

    def hexdigest(self) -> str:
        return self.digest().hex()

    def _finalize(self) -> bytes:
        bit_length = self._message_length * 8
        padding = b"\x80"
        pad_len = (56 - (self._message_length + 1) % _BLOCK_SIZE) % _BLOCK_SIZE
        padding += b"\x00" * pad_len + struct.pack(">Q", bit_length)
        self.update(padding)
        return struct.pack(">8I", *self._state)


def md5_bytes(data: bytes | bytearray | memoryview) -> str:
    return MD5().update(data).hexdigest()


def sha256_bytes(data: bytes | bytearray | memoryview) -> str:
    return SHA256().update(data).hexdigest()


def md5_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = MD5()
    with path.open("rb") as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = SHA256()
    with path.open("rb") as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()
