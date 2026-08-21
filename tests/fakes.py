"""Offline test doubles --- no network."""
from __future__ import annotations

ZERO = "0x" + "0" * 64


class FakeClient:
    def __init__(self, codes=None, storage=None, calls=None, balances=None, sources=None):
        self.codes = {(c, a.lower()): v for (c, a), v in (codes or {}).items()}
        self.storage = {(c, a.lower(), s.lower()): v for (c, a, s), v in (storage or {}).items()}
        self.calls = {(c, a.lower(), d.lower()): v for (c, a, d), v in (calls or {}).items()}
        self.balances = {(c, a.lower()): v for (c, a), v in (balances or {}).items()}
        self.sources = {(c, a.lower()): v for (c, a), v in (sources or {}).items()}
        self.stats = {"http": 0, "cache": 0, "errors": 0}

    def get_code(self, chain, address, ttl=None):
        return self.codes.get((chain, address.lower()), "0x")

    def get_storage_at(self, chain, address, slot, ttl=None):
        return self.storage.get((chain, address.lower(), slot.lower()), ZERO)

    def eth_call(self, chain, to, data, ttl=None):
        return self.calls.get((chain, to.lower(), data.lower()), "0x")

    def get_balance(self, chain, address, ttl=None):
        return self.balances.get((chain, address.lower()), 0)

    def get_source(self, chain, address, ttl=None):
        return self.sources.get((chain, address.lower()),
                                {"verified": False, "name": "", "implementation": "",
                                 "proxy": False, "raw": {}})
