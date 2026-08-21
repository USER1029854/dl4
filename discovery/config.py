"""Configuration loading and typed registries.

All operator-maintained data lives in ./config/*.toml and is loaded here into
frozen dataclasses. Nothing in config is treated as ground truth: program
figures carry `as_of`/`verified` and the economic gate re-prices them; balances
are always summed live.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cached_property
from pathlib import Path
from typing import Any


def config_dir() -> Path:
    env = os.environ.get("DL4_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "config"


def _load_toml(name: str) -> dict[str, Any]:
    path = config_dir() / name
    if not path.exists():
        return {}
    with open(path, "rb") as fh:
        return tomllib.load(fh)


# --------------------------------------------------------------------------- #
# Chains
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Chain:
    id: int
    name: str
    etherscan_v2: bool = False
    blockscout: str = ""
    explorer: str = ""
    symbol: str = "ETH"
    rpc_env: str = ""

    @property
    def rpc_url(self) -> str:
        return os.environ.get(self.rpc_env, "") if self.rpc_env else ""


class ChainRegistry:
    def __init__(self, chains: list[Chain]):
        self._by_id = {c.id: c for c in chains}
        self._by_name = {c.name.lower(): c for c in chains}

    def by_id(self, chain_id: int) -> Chain | None:
        return self._by_id.get(int(chain_id))

    def by_name(self, name: str) -> Chain | None:
        return self._by_name.get(str(name).lower())

    def resolve(self, ref: int | str) -> Chain | None:
        if isinstance(ref, int) or str(ref).isdigit():
            return self.by_id(int(ref))
        return self.by_name(str(ref))

    def all(self) -> list[Chain]:
        return list(self._by_id.values())


# --------------------------------------------------------------------------- #
# Programs (economic gate)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Program:
    id: str
    protocol: str = ""
    venue: str = "none"
    url: str = ""
    scope_url: str = ""
    max_bounty_usd: float = 0.0
    severity_floor: str = "none"
    pays_history: bool = False
    verified: bool = False
    as_of: str = ""
    scope: dict[str, list[str]] = field(default_factory=dict)

    def in_scope(self, chain_id: int, address: str) -> str:
        """Return 'in_scope' | 'out_of_scope' | 'unconfirmed'."""
        addrs = self.scope.get(str(chain_id))
        if addrs is None or len(addrs) == 0:
            return "unconfirmed"
        want = address.lower()
        return "in_scope" if any(a.lower() == want for a in addrs) else "out_of_scope"

    def age_days(self, today: date | None = None) -> int | None:
        if not self.as_of:
            return None
        try:
            d = datetime.strptime(self.as_of, "%Y-%m-%d").date()
        except ValueError:
            return None
        return ((today or date.today()) - d).days


class ProgramRegistry:
    NONE = Program(id="none", protocol="(no program)", venue="none")

    def __init__(self, programs: list[Program]):
        self._by_id = {p.id: p for p in programs}

    def get(self, program_id: str | None) -> Program:
        if not program_id or program_id == "none":
            return self.NONE
        return self._by_id.get(program_id, self.NONE)

    def all(self) -> list[Program]:
        return list(self._by_id.values())


# --------------------------------------------------------------------------- #
# Watchlist targets
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ValueCall:
    method: str                # native | erc20 | view_uint
    symbol: str = "ETH"
    decimals: int = 18
    signature: str = ""        # view_uint
    token: str = ""            # erc20 token address
    holder: str = ""           # erc20 holder (defaults to target address)


@dataclass(frozen=True)
class PriorArt:
    kind: str                  # audit | competition | incident
    label: str = ""
    url: str = ""
    date: str = ""


@dataclass(frozen=True)
class RelatedCall:
    """A view getter that returns a related contract's address.

    `on` optionally names an earlier related-call label to call the getter on that
    resolved address instead of the target (e.g. call getPool() on the resolved
    PoolAddressesProvider). This is how a candidate's full contract set is walked.
    """
    label: str
    signature: str
    on: str = ""


@dataclass(frozen=True)
class Target:
    id: str
    protocol: str
    chain: int
    address: str
    program: str = "none"
    kind: str = "contract"
    group: str = ""
    value_model: str = ""
    selectors: tuple[str, ...] = ()
    tvl_hint_usd: float = 0.0
    tvl_hint_source: str = ""
    value_calls: tuple[ValueCall, ...] = ()
    prior_art: tuple[PriorArt, ...] = ()
    related_calls: tuple[RelatedCall, ...] = ()

    @property
    def key(self) -> str:
        return f"{self.chain}:{self.address.lower()}"


def _target_from_toml(t: dict[str, Any]) -> Target:
    vcs = tuple(
        ValueCall(
            method=v.get("method", "native"),
            symbol=v.get("symbol", "ETH"),
            decimals=int(v.get("decimals", 18)),
            signature=v.get("signature", ""),
            token=v.get("token", ""),
            holder=v.get("holder", ""),
        )
        for v in t.get("value_calls", [])
    )
    pa = tuple(
        PriorArt(kind=p.get("kind", "audit"), label=p.get("label", ""),
                 url=p.get("url", ""), date=p.get("date", ""))
        for p in t.get("prior_art", [])
    )
    rc = tuple(
        RelatedCall(label=r["label"], signature=r["signature"], on=r.get("on", ""))
        for r in t.get("related_calls", [])
    )
    return Target(
        id=t["id"], protocol=t["protocol"], chain=int(t["chain"]),
        address=t["address"], program=t.get("program", "none"),
        kind=t.get("kind", "contract"), group=t.get("group", ""),
        value_model=t.get("value_model", ""),
        selectors=tuple(t.get("selectors", [])),
        tvl_hint_usd=float(t.get("tvl_hint_usd", 0.0)),
        tvl_hint_source=t.get("tvl_hint_source", ""),
        value_calls=vcs, prior_art=pa, related_calls=rc,
    )


# --------------------------------------------------------------------------- #
# Policy / prices
# --------------------------------------------------------------------------- #
class Policy:
    def __init__(self, data: dict[str, Any]):
        self._d = data

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self._d.get(section, {}).get(key, default)

    @property
    def audit_cost_usd(self) -> float:
        return float(self.get("cost", "audit_cost_usd", 1500))

    @property
    def unverified_surcharge_usd(self) -> float:
        return float(self.get("cost", "unverified_surcharge_usd", 1200))

    @property
    def min_live_value_usd(self) -> float:
        return float(self.get("gate", "min_live_value_usd", 250_000))

    @property
    def realistic_ceiling_fraction(self) -> float:
        return float(self.get("gate", "realistic_ceiling_fraction", 0.15))

    @property
    def program_staleness_days(self) -> int:
        return int(self.get("gate", "program_staleness_days", 45))

    @property
    def freshness_window_days(self) -> int:
        return int(self.get("freshness", "window_days", 14))


# --------------------------------------------------------------------------- #
# Bundle
# --------------------------------------------------------------------------- #
@dataclass
class Config:
    chains: ChainRegistry
    programs: ProgramRegistry
    targets: list[Target]
    prices: dict[str, float]
    prices_as_of: str
    policy: Policy
    known_good: dict[str, Any]

    @cached_property
    def targets_by_group(self) -> dict[str, list[Target]]:
        out: dict[str, list[Target]] = {}
        for t in self.targets:
            if t.group:
                out.setdefault(t.group, []).append(t)
        return out

    def price_usd(self, symbol: str) -> float | None:
        return self.prices.get(symbol.upper()) if self.prices else None


def load_config() -> Config:
    chains = [Chain(**c) for c in _load_toml("chains.toml").get("chain", [])]
    programs = []
    for p in _load_toml("programs.toml").get("program", []):
        scope = {str(k): list(v) for k, v in (p.get("scope") or {}).items()}
        programs.append(Program(
            id=p["id"], protocol=p.get("protocol", ""), venue=p.get("venue", "none"),
            url=p.get("url", ""), scope_url=p.get("scope_url", ""),
            max_bounty_usd=float(p.get("max_bounty_usd", 0)),
            severity_floor=p.get("severity_floor", "none"),
            pays_history=bool(p.get("pays_history", False)),
            verified=bool(p.get("verified", False)), as_of=p.get("as_of", ""),
            scope=scope,
        ))
    targets = [_target_from_toml(t) for t in _load_toml("watchlist.toml").get("target", [])]
    prices_raw = _load_toml("prices.toml")
    prices = {k.upper(): float(v) for k, v in (prices_raw.get("usd") or {}).items()}
    policy = Policy(_load_toml("policy.toml"))
    known_good = _load_toml("known_good.toml")
    return Config(
        chains=ChainRegistry(chains),
        programs=ProgramRegistry(programs),
        targets=targets,
        prices=prices,
        prices_as_of=prices_raw.get("as_of", ""),
        policy=policy,
        known_good=known_good,
    )
