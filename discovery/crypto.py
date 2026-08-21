"""Ethereum Keccak-256 (pure Python, no dependencies).

Python's hashlib ships FIPS SHA3, which uses a different domain-separation byte
than the Keccak variant Ethereum adopted, so it cannot compute function selectors
or event topics. This module implements Keccak-f[1600] and the sponge with the
Ethereum padding (0x01 .. 0x80). It is used for:
  - 4-byte function selectors:      selector("transfer(address,uint256)")
  - 32-byte event topics:           event_topic("Upgraded(address)")
  - EIP-1967 storage-slot checks:   keccak(b"eip1967.proxy.implementation") - 1
Correctness is pinned by known-answer vectors in tests/test_crypto.py.
"""
from __future__ import annotations

_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROTC = [1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 2, 14,
         27, 41, 56, 8, 25, 43, 62, 18, 39, 61, 20, 44]
_PILN = [10, 7, 11, 17, 18, 3, 5, 16, 8, 21, 24, 4,
         15, 23, 19, 13, 12, 2, 20, 14, 22, 9, 6, 1]
_MASK = 0xFFFFFFFFFFFFFFFF


def _rol(x: int, n: int) -> int:
    return ((x << n) | (x >> (64 - n))) & _MASK


def _keccak_f(st: list[int]) -> None:
    for rnd in range(24):
        # Theta
        bc = [st[i] ^ st[i + 5] ^ st[i + 10] ^ st[i + 15] ^ st[i + 20] for i in range(5)]
        for i in range(5):
            t = bc[(i + 4) % 5] ^ _rol(bc[(i + 1) % 5], 1)
            for j in range(0, 25, 5):
                st[j + i] ^= t
        # Rho + Pi
        t = st[1]
        for i in range(24):
            j = _PILN[i]
            bc0 = st[j]
            st[j] = _rol(t, _ROTC[i])
            t = bc0
        # Chi
        for j in range(0, 25, 5):
            row = st[j:j + 5]
            for i in range(5):
                st[j + i] ^= (~row[(i + 1) % 5]) & row[(i + 2) % 5]
        # Iota
        st[0] ^= _RC[rnd]


def keccak256(data: bytes) -> bytes:
    """Return the 32-byte Keccak-256 digest of ``data``."""
    rate = 136  # bytes; keccak-256 capacity 512, rate 1088 bits
    st = [0] * 25
    pad_len = rate - (len(data) % rate)
    padding = bytearray(pad_len)
    padding[0] |= 0x01
    padding[-1] |= 0x80
    msg = bytes(data) + bytes(padding)
    for off in range(0, len(msg), rate):
        for i in range(17):  # rate // 8
            st[i] ^= int.from_bytes(msg[off + i * 8: off + i * 8 + 8], "little")
        _keccak_f(st)
    return b"".join(st[i].to_bytes(8, "little") for i in range(4))[:32]


def keccak_hex(data: bytes) -> str:
    """Keccak-256 as a 0x-prefixed hex string."""
    return "0x" + keccak256(data).hex()


def selector(signature: str) -> str:
    """4-byte function selector for a canonical signature, e.g. 'transfer(address,uint256)'."""
    return "0x" + keccak256(signature.encode()).hex()[:8]


def event_topic(signature: str) -> str:
    """32-byte event topic0 for a canonical event signature, e.g. 'Upgraded(address)'."""
    return "0x" + keccak256(signature.encode()).hex()


def eip1967_slot(label: str) -> str:
    """Derive an EIP-1967 style slot: keccak256(label) - 1, as 0x-hex (32 bytes)."""
    v = int.from_bytes(keccak256(label.encode()), "big") - 1
    return "0x" + v.to_bytes(32, "big").hex()
