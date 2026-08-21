"""Proxy resolution across the common standards.

A dossier must resolve every proxy to its implementation, because the
implementation is the code that actually needs auditing and the slot that points
to it is exactly what the freshness selector watches. We try, in order:

  1. EIP-1167 minimal proxy   (implementation embedded in bytecode)
  2. EIP-1967 logic slot      (transparent / UUPS proxies)
  3. EIP-1967 beacon slot     (-> beacon.implementation())
  4. EIP-1822 PROXIABLE slot  (older UUPS)
  5. OpenZeppelin/zeppelinos legacy slot (e.g. USDC's FiatTokenProxy)
  6. Blockscout's own proxy detection (REST v2) as a network fallback

All reads are storage reads / eth_call simulations --- strictly read-only.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .bytecode import eip1167_implementation
from .crypto import eip1967_slot, keccak_hex, selector

# slot constants, derived (not hardcoded) so they are provably correct
SLOT_EIP1967_IMPL = eip1967_slot("eip1967.proxy.implementation")
SLOT_EIP1967_BEACON = eip1967_slot("eip1967.proxy.beacon")
SLOT_EIP1967_ADMIN = eip1967_slot("eip1967.proxy.admin")
SLOT_EIP1822 = keccak_hex(b"PROXIABLE")
SLOT_ZEPPELINOS = keccak_hex(b"org.zeppelinos.proxy.implementation")

SEL_IMPLEMENTATION = selector("implementation()")  # 0x5c60da1b
SEL_CHILD_IMPL = selector("childImplementation()")

_ZERO = "0x" + "0" * 64


@dataclass
class ProxyResolution:
    address: str
    is_proxy: bool = False
    method: str = "none"           # eip1167|eip1967|beacon|eip1822|zeppelinos|blockscout|none
    implementation: str = ""
    admin: str = ""
    beacon: str = ""
    slots: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "address": self.address, "is_proxy": self.is_proxy, "method": self.method,
            "implementation": self.implementation, "admin": self.admin,
            "beacon": self.beacon, "slots": self.slots,
        }


def _slot_addr(word: str | None) -> str:
    """Extract a right-aligned 20-byte address from a 32-byte storage word."""
    if not word:
        return ""
    h = word[2:] if word.startswith("0x") else word
    h = h.rjust(64, "0")
    addr = h[-40:]
    if int(addr, 16) == 0:
        return ""
    return "0x" + addr


def resolve(client, chain_ref, address: str, code: str | None = None,
            fresh: bool = False) -> ProxyResolution:
    """Resolve a possible proxy. `code` may be passed to avoid a re-fetch."""
    res = ProxyResolution(address=address)
    ttl = 0 if fresh else None

    # 1. EIP-1167 minimal proxy (from bytecode)
    if code is None:
        try:
            code = client.get_code(chain_ref, address)
        except Exception:
            code = "0x"
    impl = eip1167_implementation(code)
    if impl:
        res.is_proxy = True
        res.method = "eip1167"
        res.implementation = impl
        return res

    # 2-5. storage-slot based standards
    def read(slot):
        try:
            return client.get_storage_at(chain_ref, address, slot, ttl=ttl)
        except Exception:
            return None

    impl_word = read(SLOT_EIP1967_IMPL)
    res.slots["eip1967.impl"] = impl_word
    a = _slot_addr(impl_word)
    if a:
        res.is_proxy = True
        res.method = "eip1967"
        res.implementation = a
        admin_word = read(SLOT_EIP1967_ADMIN)
        res.slots["eip1967.admin"] = admin_word
        res.admin = _slot_addr(admin_word)
        return res

    beacon_word = read(SLOT_EIP1967_BEACON)
    res.slots["eip1967.beacon"] = beacon_word
    beacon = _slot_addr(beacon_word)
    if beacon:
        res.is_proxy = True
        res.method = "beacon"
        res.beacon = beacon
        try:
            r = client.eth_call(chain_ref, beacon, SEL_IMPLEMENTATION, ttl=ttl)
            res.implementation = _slot_addr(r)
        except Exception:
            pass
        return res

    prox_word = read(SLOT_EIP1822)
    res.slots["eip1822"] = prox_word
    a = _slot_addr(prox_word)
    if a:
        res.is_proxy = True
        res.method = "eip1822"
        res.implementation = a
        return res

    zep_word = read(SLOT_ZEPPELINOS)
    res.slots["zeppelinos"] = zep_word
    a = _slot_addr(zep_word)
    if a:
        res.is_proxy = True
        res.method = "zeppelinos"
        res.implementation = a
        return res

    # 6. Blockscout's own proxy detection (works where storage reads are throttled)
    try:
        src = client.get_source(chain_ref, address)
        if src.get("proxy") and src.get("implementation"):
            res.is_proxy = True
            res.method = "blockscout:" + (src.get("proxy_type") or "auto")
            res.implementation = src["implementation"]
            return res
    except Exception:
        pass

    return res
