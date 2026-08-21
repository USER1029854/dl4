"""Read-only multi-source chain client.

Everything in the discovery stage is read-only. This client enforces that as a
hard invariant, not a convention: only methods on an explicit allowlist are ever
issued. Any attempt to route a state-changing JSON-RPC method (eth_sendTransaction,
eth_sendRawTransaction, ...) raises ReadOnlyViolation before a byte leaves the
process. eth_call is permitted because it is an EVM *simulation* that cannot
mutate live state.

Routing per chain (see config/chains.toml):
  1. a private JSON-RPC URL from the chain's rpc_env, if set (tried first, best-effort);
  2. Etherscan V2 (single multichain endpoint) when the plan covers the chain;
  3. the chain's Blockscout instance otherwise (JSON-RPC at /api/eth-rpc, source at /api/v2).

Secret hygiene: API keys are read from the environment, never logged, never
written to the cache key, never included in exceptions.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import requests  # noqa
    _HAVE_REQUESTS = True
except Exception:  # pragma: no cover
    import urllib.request
    _HAVE_REQUESTS = False

from .config import Chain, ChainRegistry

ETHERSCAN_V2 = "https://api.etherscan.io/v2/api"

# Hard read-only allowlists. Anything not listed is refused.
ALLOWED_RPC_METHODS = frozenset({
    "eth_call", "eth_getCode", "eth_getStorageAt", "eth_getBalance",
    "eth_blockNumber", "eth_chainId", "eth_getLogs", "eth_getBlockByNumber",
    "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_gasPrice",
    "eth_getTransactionCount", "net_version", "web3_clientVersion",
})
ALLOWED_ES_ACTIONS = frozenset({
    # proxy module (JSON-RPC style, read-only subset)
    "eth_call", "eth_getCode", "eth_getStorageAt", "eth_blockNumber",
    "eth_getBlockByNumber", "eth_getTransactionByHash", "eth_getTransactionReceipt",
    "eth_gasPrice", "eth_getTransactionCount",
    # account module
    "balance", "balancemulti", "txlist", "tokentx",
    # contract module
    "getsourcecode", "getabi", "getcontractcreation",
    # logs module
    "getLogs",
})


class ReadOnlyViolation(RuntimeError):
    """Raised when a caller attempts anything outside the read-only allowlist."""


class ClientError(RuntimeError):
    pass


@dataclass
class _RateLimiter:
    min_interval: float
    _last: float = 0.0
    _lock: threading.Lock = None  # type: ignore

    def __post_init__(self):
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            dt = time.monotonic() - self._last
            if dt < self.min_interval:
                time.sleep(self.min_interval - dt)
            self._last = time.monotonic()


class _Cache:
    """Tiny sqlite request cache. Keys never contain secrets."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, ts REAL, body TEXT)"
        )
        self._db.commit()
        self._lock = threading.Lock()

    def get(self, key: str, ttl: float) -> str | None:
        if ttl <= 0:
            return None
        with self._lock:
            row = self._db.execute("SELECT ts, body FROM cache WHERE k=?", (key,)).fetchone()
        if not row:
            return None
        if time.time() - row[0] > ttl:
            return None
        return row[1]

    def put(self, key: str, body: str):
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO cache (k, ts, body) VALUES (?,?,?)",
                (key, time.time(), body),
            )
            self._db.commit()


def _cache_key(*parts: Any) -> str:
    blob = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


class ReadOnlyClient:
    def __init__(self, chains: ChainRegistry, cache_path: str | Path | None = None,
                 timeout: float = 30.0, cache_ttl: float = 300.0):
        self.chains = chains
        self.timeout = timeout
        self.cache_ttl = cache_ttl
        state = Path(os.environ.get("DL4_STATE_DIR", "state"))
        self._cache = _Cache(Path(cache_path) if cache_path else state / "http_cache.sqlite")
        self._rl = {
            "etherscan": _RateLimiter(0.25),
            "blockscout": _RateLimiter(0.20),
            "rpc": _RateLimiter(0.10),
        }
        self._session = requests.Session() if _HAVE_REQUESTS else None
        self.stats = {"http": 0, "cache": 0, "errors": 0}

    # ----- secrets (never logged / cached) ----------------------------------
    @staticmethod
    def _es_key() -> str:
        return os.environ.get("ETHERSCAN_API_KEY", "")

    @staticmethod
    def _bs_key() -> str:
        return os.environ.get("BLOCKSCOUT_API_KEY", "")

    # ----- low-level HTTP ---------------------------------------------------
    def _http_get(self, url: str, params: dict, bucket: str) -> str:
        self._rl[bucket].wait()
        self.stats["http"] += 1
        last = None
        for attempt in range(4):
            try:
                if self._session is not None:
                    r = self._session.get(url, params=params, timeout=self.timeout)
                    if r.status_code == 200:
                        return r.text
                    last = ClientError(f"HTTP {r.status_code}")
                else:  # pragma: no cover - urllib fallback
                    import urllib.parse
                    import urllib.request
                    full = url + "?" + urllib.parse.urlencode(params)
                    with urllib.request.urlopen(full, timeout=self.timeout) as resp:
                        return resp.read().decode()
            except Exception as exc:  # network error
                last = exc
            time.sleep(2 ** attempt * 0.5)
        self.stats["errors"] += 1
        raise ClientError(f"GET failed after retries: {last}")

    def _http_post_json(self, url: str, payload: dict, bucket: str) -> str:
        self._rl[bucket].wait()
        self.stats["http"] += 1
        last = None
        for attempt in range(4):
            try:
                if self._session is not None:
                    r = self._session.post(url, json=payload, timeout=self.timeout)
                    if r.status_code == 200:
                        return r.text
                    last = ClientError(f"HTTP {r.status_code}")
                else:  # pragma: no cover
                    import urllib.request
                    data = json.dumps(payload).encode()
                    req = urllib.request.Request(
                        url, data=data, headers={"Content-Type": "application/json"})
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        return resp.read().decode()
            except Exception as exc:
                last = exc
            time.sleep(2 ** attempt * 0.5)
        self.stats["errors"] += 1
        raise ClientError(f"POST failed after retries: {last}")

    # ----- Etherscan V2 transport -------------------------------------------
    def _etherscan(self, chain_id: int, module: str, action: str, params: dict,
                   ttl: float | None = None) -> Any:
        if action not in ALLOWED_ES_ACTIONS:
            raise ReadOnlyViolation(f"etherscan action not allowed: {action}")
        q = {"chainid": chain_id, "module": module, "action": action, **params}
        ck = _cache_key("es", chain_id, module, action, params)
        ttl = self.cache_ttl if ttl is None else ttl
        cached = self._cache.get(ck, ttl)
        if cached is not None:
            self.stats["cache"] += 1
            body = cached
        else:
            body = self._http_get(ETHERSCAN_V2, {**q, "apikey": self._es_key()}, "etherscan")
            self._cache.put(ck, body)
        data = json.loads(body)
        # proxy module returns {jsonrpc,result} or {error}; others {status,message,result}
        if "error" in data and data.get("error"):
            raise ClientError(f"etherscan error: {data['error'].get('message','?')}")
        if "jsonrpc" in data:
            return data.get("result")
        if str(data.get("status")) == "1":
            return data.get("result")
        # status 0: NOTOK or empty result; surface message for callers to interpret
        raise ClientError(f"etherscan NOTOK: {str(data.get('result') or data.get('message'))[:120]}")

    # ----- Blockscout transports --------------------------------------------
    def _blockscout_rpc(self, chain: Chain, method: str, params: list, ttl: float | None = None) -> Any:
        if method not in ALLOWED_RPC_METHODS:
            raise ReadOnlyViolation(f"rpc method not allowed: {method}")
        if not chain.blockscout:
            raise ClientError(f"no blockscout host for chain {chain.name}")
        url = chain.blockscout.rstrip("/") + "/api/eth-rpc"
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        ck = _cache_key("bs-rpc", chain.id, method, params)
        ttl = self.cache_ttl if ttl is None else ttl
        cached = self._cache.get(ck, ttl)
        if cached is not None:
            self.stats["cache"] += 1
            body = cached
        else:
            body = self._http_post_json(url, payload, "blockscout")
            self._cache.put(ck, body)
        data = json.loads(body)
        if data.get("error"):
            raise ClientError(f"blockscout rpc error: {data['error']}")
        return data.get("result")

    def _blockscout_rest(self, chain: Chain, path: str, ttl: float | None = None) -> Any:
        if not chain.blockscout:
            raise ClientError(f"no blockscout host for chain {chain.name}")
        url = chain.blockscout.rstrip("/") + "/api/v2/" + path.lstrip("/")
        ck = _cache_key("bs-rest", chain.id, path)
        ttl = 24 * 3600 if ttl is None else ttl  # source metadata is ~stable
        cached = self._cache.get(ck, ttl)
        if cached is not None:
            self.stats["cache"] += 1
            body = cached
        else:
            params = {}
            if self._bs_key():
                params["apikey"] = self._bs_key()
            body = self._http_get(url, params, "blockscout")
            self._cache.put(ck, body)
        return json.loads(body)

    def _blockscout_compat(self, chain: Chain, module: str, action: str, params: dict,
                           ttl: float | None = None) -> Any:
        """Etherscan-compatible GET endpoint on a Blockscout host (un-throttled).

        Newer Blockscout dropped the `proxy` module but keeps `account`/`contract`/
        `logs`. Used for balances where the JSON-RPC endpoint is rate-limited.
        """
        if action not in ALLOWED_ES_ACTIONS:
            raise ReadOnlyViolation(f"blockscout action not allowed: {action}")
        if not chain.blockscout:
            raise ClientError(f"no blockscout host for chain {chain.name}")
        url = chain.blockscout.rstrip("/") + "/api"
        q = {"module": module, "action": action, **params}
        ck = _cache_key("bs-compat", chain.id, module, action, params)
        ttl = self.cache_ttl if ttl is None else ttl
        cached = self._cache.get(ck, ttl)
        if cached is not None:
            self.stats["cache"] += 1
            body = cached
        else:
            if self._bs_key():
                q["apikey"] = self._bs_key()
            body = self._http_get(url, q, "blockscout")
            self._cache.put(ck, body)
        data = json.loads(body)
        if str(data.get("status")) == "1":
            return data.get("result")
        raise ClientError(f"blockscout compat NOTOK: {str(data.get('message'))[:80]}")

    # ----- private RPC (best-effort) ----------------------------------------
    def _private_rpc(self, chain: Chain, method: str, params: list) -> Any:
        if method not in ALLOWED_RPC_METHODS:
            raise ReadOnlyViolation(f"rpc method not allowed: {method}")
        url = chain.rpc_url
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        body = self._http_post_json(url, payload, "rpc")
        data = json.loads(body)
        if data.get("error"):
            raise ClientError(f"rpc error: {data['error']}")
        return data.get("result")

    # ----- unified read-only surface ----------------------------------------
    def _chain(self, chain_ref: int | str) -> Chain:
        ch = self.chains.resolve(chain_ref)
        if ch is None:
            raise ClientError(f"unknown chain: {chain_ref}")
        return ch

    def _rpc(self, chain_ref: int | str, method: str, params: list,
             es: tuple[str, str, dict] | None = None, ttl: float | None = None) -> Any:
        """Issue a read-only call, routing across the chain's available sources.

        `es` optionally provides the (module, action, params) form for Etherscan V2
        when it differs from the raw JSON-RPC shape.
        """
        if method not in ALLOWED_RPC_METHODS:
            raise ReadOnlyViolation(f"rpc method not allowed: {method}")
        ch = self._chain(chain_ref)
        errors = []
        # 1. private rpc, if configured
        if ch.rpc_url:
            try:
                return self._private_rpc(ch, method, params)
            except Exception as exc:
                errors.append(f"privrpc:{exc}")
        # 2. etherscan v2, if plan-covered
        if ch.etherscan_v2 and es is not None:
            try:
                return self._etherscan(ch.id, es[0], es[1], es[2], ttl=ttl)
            except Exception as exc:
                errors.append(f"es:{exc}")
        # 3. blockscout json-rpc
        if ch.blockscout:
            try:
                return self._blockscout_rpc(ch, method, params, ttl=ttl)
            except Exception as exc:
                errors.append(f"bs:{exc}")
        raise ClientError(f"no source succeeded for {method} on {ch.name}: {'; '.join(errors)}")

    # ---- concrete read methods ---------------------------------------------
    def get_code(self, chain_ref, address: str, ttl: float | None = None) -> str:
        ch = self._chain(chain_ref)
        # Blockscout-only chains: prefer the un-throttled REST v2 deployed_bytecode.
        if not ch.etherscan_v2 and ch.blockscout:
            try:
                r = self._blockscout_rest(ch, f"smart-contracts/{address}")
                dc = r.get("deployed_bytecode")
                if dc:
                    return dc if dc.startswith("0x") else "0x" + dc
            except Exception:
                pass
        return self._rpc(
            chain_ref, "eth_getCode", [address, "latest"],
            es=("proxy", "eth_getCode", {"address": address, "tag": "latest"}), ttl=ttl,
        ) or "0x"

    def get_storage_at(self, chain_ref, address: str, slot: str, ttl: float | None = None) -> str:
        return self._rpc(
            chain_ref, "eth_getStorageAt", [address, slot, "latest"],
            es=("proxy", "eth_getStorageAt", {"address": address, "position": slot, "tag": "latest"}),
            ttl=ttl,
        )

    def eth_call(self, chain_ref, to: str, data: str, ttl: float | None = None) -> str:
        return self._rpc(
            chain_ref, "eth_call", [{"to": to, "data": data}, "latest"],
            es=("proxy", "eth_call", {"to": to, "data": data, "tag": "latest"}), ttl=ttl,
        )

    def get_balance(self, chain_ref, address: str, ttl: float | None = None) -> int:
        ch = self._chain(chain_ref)
        # etherscan/blockscout account/balance returns a decimal string (un-throttled GET)
        if ch.etherscan_v2:
            try:
                res = self._etherscan(ch.id, "account", "balance",
                                      {"address": address, "tag": "latest"}, ttl=ttl)
                return int(res)
            except Exception:
                pass
        elif ch.blockscout:
            try:
                res = self._blockscout_compat(ch, "account", "balance",
                                              {"address": address, "tag": "latest"}, ttl=ttl)
                return int(res)
            except Exception:
                pass
        res = self._rpc(chain_ref, "eth_getBalance", [address, "latest"])
        return int(res, 16) if isinstance(res, str) and res.startswith("0x") else int(res)

    def block_number(self, chain_ref, ttl: float | None = 15) -> int:
        res = self._rpc(chain_ref, "eth_blockNumber", [],
                        es=("proxy", "eth_blockNumber", {}), ttl=ttl)
        return int(res, 16) if isinstance(res, str) else int(res)

    def get_logs(self, chain_ref, address: str, from_block, to_block, topic0: str | None = None,
                 ttl: float | None = None) -> list:
        ch = self._chain(chain_ref)
        params = {"address": address, "fromBlock": from_block, "toBlock": to_block}
        if topic0:
            params["topic0"] = topic0
        if ch.etherscan_v2:
            try:
                res = self._etherscan(ch.id, "logs", "getLogs", params, ttl=ttl)
                return res or []
            except ClientError as exc:
                if "No records" in str(exc) or "NOTOK" in str(exc):
                    return []
        # blockscout json-rpc eth_getLogs
        flt = {"address": address,
               "fromBlock": from_block if isinstance(from_block, str) else hex(from_block),
               "toBlock": to_block if isinstance(to_block, str) else hex(to_block)}
        if topic0:
            flt["topics"] = [topic0]
        try:
            return self._blockscout_rpc(ch, "eth_getLogs", [flt], ttl=ttl) or []
        except Exception:
            return []

    def get_source(self, chain_ref, address: str, ttl: float | None = None) -> dict:
        """Return a normalized dict: {verified, name, compiler, source, abi, raw}."""
        ch = self._chain(chain_ref)
        if ch.etherscan_v2:
            try:
                res = self._etherscan(ch.id, "contract", "getsourcecode",
                                      {"address": address}, ttl=ttl if ttl is not None else 24 * 3600)
                if isinstance(res, list) and res:
                    r = res[0]
                    verified = bool(r.get("SourceCode"))
                    return {
                        "verified": verified,
                        "name": r.get("ContractName", ""),
                        "compiler": r.get("CompilerVersion", ""),
                        "optimization": r.get("OptimizationUsed", ""),
                        "runs": r.get("Runs", ""),
                        "proxy": r.get("Proxy", "0") == "1",
                        "implementation": r.get("Implementation", ""),
                        "source": r.get("SourceCode", ""),
                        "abi": r.get("ABI", ""),
                        "raw": r,
                    }
            except Exception:
                pass
        # blockscout REST fallback
        try:
            r = self._blockscout_rest(ch, f"smart-contracts/{address}")
            impls = r.get("implementations") or []
            impl0 = ""
            if impls:
                impl0 = impls[0].get("address_hash") or impls[0].get("address") or ""
            return {
                "verified": bool(r.get("is_verified")),
                "name": r.get("name", ""),
                "compiler": r.get("compiler_version", ""),
                "optimization": str(r.get("optimization_enabled", "")),
                "runs": str(r.get("optimization_runs", "")),
                "proxy": bool(r.get("proxy_type") or r.get("minimal_proxy_address_hash") or impls),
                "proxy_type": r.get("proxy_type", ""),
                "implementation": impl0,
                "source": r.get("source_code", ""),
                "abi": json.dumps(r.get("abi")) if r.get("abi") else "",
                "raw": r,
            }
        except Exception:
            return {"verified": False, "name": "", "compiler": "", "source": "", "abi": "", "raw": {}}
