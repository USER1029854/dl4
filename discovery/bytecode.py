"""Bytecode canonicalization, hashing, disassembly, similarity, template detection.

These are the mechanical primitives behind the strongest selectors (divergence,
fork-propagation, config-drift, known-good exclusion). Everything here is pure
and deterministic --- no network, fully unit-testable.

Key ideas:
  * Solidity appends CBOR metadata (a compiler/source fingerprint) to runtime
    bytecode. It differs across otherwise-identical builds, so we strip it before
    comparing.  `canonical()` returns metadata-stripped bytes.
  * Similarity is computed over the OPCODE stream with PUSH immediates removed, so
    embedded constants/addresses don't dominate and small logic deltas surface.
  * Delta classification weights changes that touch value opcodes (CALL/DELEGATECALL/
    SSTORE/...) above changes that only touch LOG* opcodes --- a change in a value
    path outranks a change in an event signature.
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from .crypto import keccak256

# opcodes we care about for delta classification
_VALUE_OPS = {0xF1: "CALL", 0xF2: "CALLCODE", 0xF4: "DELEGATECALL", 0xFA: "STATICCALL",
              0xF0: "CREATE", 0xF5: "CREATE2", 0x55: "SSTORE", 0xFF: "SELFDESTRUCT"}
_LOG_OPS = {0xA0: "LOG0", 0xA1: "LOG1", 0xA2: "LOG2", 0xA3: "LOG3", 0xA4: "LOG4"}

# EIP-1167 minimal proxy runtime templates (impl address is the 20 wildcard bytes)
_EIP1167_PREFIX = bytes.fromhex("363d3d373d3d3d363d73")
_EIP1167_SUFFIX = bytes.fromhex("5af43d82803e903d91602b57fd5bf3")
# common optimized variant (Solady/0age-style) prefix
_EIP1167_PREFIX_V2 = bytes.fromhex("3d3d3d3d363d3d37363d73")


def to_bytes(code) -> bytes:
    if isinstance(code, (bytes, bytearray)):
        return bytes(code)
    s = str(code)
    if s.startswith("0x") or s.startswith("0X"):
        s = s[2:]
    if not s:
        return b""
    if len(s) % 2:
        s = "0" + s
    try:
        return bytes.fromhex(s)
    except ValueError:
        return b""


def strip_metadata(code) -> bytes:
    """Remove the trailing Solidity CBOR metadata blob if present.

    Layout: <runtime> <cbor> <2-byte big-endian length of cbor>. The CBOR map
    starts with 0xa1..0xa9. We validate before stripping so we never truncate
    contracts that lack metadata.
    """
    b = to_bytes(code)
    if len(b) < 4:
        return b
    meta_len = int.from_bytes(b[-2:], "big")
    total = meta_len + 2
    if 4 <= total <= len(b):
        start = len(b) - total
        first = b[start]
        # CBOR major type 5 (map): 0xa0..0xbf; solc uses small maps 0xa1..0xa9
        if 0xA1 <= first <= 0xBF:
            return b[:start]
    return b


def canonical(code) -> bytes:
    """Canonical form for comparison: metadata stripped."""
    return strip_metadata(code)


def codehash(code) -> str:
    """keccak256 of the raw runtime bytecode (EXTCODEHASH-equivalent)."""
    return "0x" + keccak256(to_bytes(code)).hex()


def canonical_codehash(code) -> str:
    """keccak256 of the metadata-stripped bytecode."""
    return "0x" + keccak256(canonical(code)).hex()


def eip1167_implementation(code) -> str | None:
    """If `code` is an EIP-1167 minimal proxy, return the embedded implementation."""
    b = to_bytes(code)
    for prefix in (_EIP1167_PREFIX, _EIP1167_PREFIX_V2):
        i = b.find(prefix)
        if i != -1 and len(b) >= i + len(prefix) + 20:
            impl = b[i + len(prefix): i + len(prefix) + 20]
            # sanity: suffix should follow shortly after
            tail = b[i + len(prefix) + 20:]
            if _EIP1167_SUFFIX in tail[:16] or len(b) <= 60:
                return "0x" + impl.hex()
    return None


def disassemble(code) -> list[int]:
    """Return the opcode byte stream with PUSH immediates removed.

    Walking PUSHn (0x60..0x7f) lets us skip N immediate bytes so that embedded
    constants and addresses do not swamp structural comparisons.
    """
    b = to_bytes(code)
    ops: list[int] = []
    i, n = 0, len(b)
    while i < n:
        op = b[i]
        ops.append(op)
        if 0x60 <= op <= 0x7F:  # PUSH1..PUSH32
            i += 1 + (op - 0x5F)
        else:
            i += 1
    return ops


def _op_bytes(code) -> bytes:
    return bytes(disassemble(code))


def similarity(a, b) -> float:
    """Structural similarity in [0,1] over the opcode stream (metadata stripped)."""
    oa, ob = _op_bytes(canonical(a)), _op_bytes(canonical(b))
    if not oa and not ob:
        return 1.0
    if not oa or not ob:
        return 0.0
    return SequenceMatcher(None, oa, ob, autojunk=False).ratio()


def shingle_set(code, k: int = 4) -> frozenset:
    """k-opcode shingles for scalable Jaccard similarity across a population."""
    ops = disassemble(canonical(code))
    if len(ops) < k:
        return frozenset([tuple(ops)]) if ops else frozenset()
    return frozenset(tuple(ops[i:i + k]) for i in range(len(ops) - k + 1))


def jaccard(a, b, k: int = 4) -> float:
    sa, sb = shingle_set(a, k), shingle_set(b, k)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


@dataclass
class Delta:
    similarity: float
    changed_opcodes: int
    value_op_delta: int      # value opcodes inside changed regions
    log_op_delta: int        # LOG opcodes inside changed regions
    total_a: int
    total_b: int

    @property
    def touches_value_path(self) -> bool:
        return self.value_op_delta > 0

    @property
    def location(self) -> str:
        if self.value_op_delta > 0:
            return "value-path"
        if self.log_op_delta > 0 and self.value_op_delta == 0:
            return "event/log-only"
        return "other"

    @property
    def weight(self) -> float:
        """Rank weight: size of delta, amplified when it touches a value path."""
        base = self.changed_opcodes
        return base * (3.0 if self.value_op_delta > 0 else (0.5 if self.location == "event/log-only" else 1.0))


def diff(a, b) -> Delta:
    """Locate and classify the delta between two runtime bytecodes."""
    oa, ob = disassemble(canonical(a)), disassemble(canonical(b))
    sm = SequenceMatcher(None, oa, ob, autojunk=False)
    changed = 0
    value_delta = 0
    log_delta = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        seg_a = oa[i1:i2]
        seg_b = ob[j1:j2]
        changed += max(i2 - i1, j2 - j1)
        for seg in (seg_a, seg_b):
            for op in seg:
                if op in _VALUE_OPS:
                    value_delta += 1
                elif op in _LOG_OPS:
                    log_delta += 1
    return Delta(similarity=sm.ratio(), changed_opcodes=changed,
                 value_op_delta=value_delta, log_op_delta=log_delta,
                 total_a=len(oa), total_b=len(ob))


def is_empty(code) -> bool:
    b = to_bytes(code)
    return len(b) == 0
