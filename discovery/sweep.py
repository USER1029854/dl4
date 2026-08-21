"""Cold sweep --- secondary, and used to REFRESH the watchlist, not to fill an audit
queue directly.

Population-scale passes find protocols worth ADDING to the monitor and catch the
funded-but-uncovered residue. Output is watchlist PROPOSALS, ranked by a cheap
value/coverage signal, that a human (or a later step) promotes into the monitor.
Treating sweep output as an audit queue is the mistake this stage is designed to
avoid.

A real cold sweep joins a value source (recent large-balance contracts, new
verified deployments) against a coverage source. Here it takes a candidate list
(addresses discovered by whatever means --- new-verification feeds, large-transfer
logs, a chain's recent contract creations) and scores each for watchlist-worthiness:
verified? holds value? not a known-good clone? no audit prior-art?
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import bytecode as bc
from .config import Config


@dataclass
class SweepProposal:
    chain: int
    address: str
    score: float
    name: str = ""
    verified: bool = False
    value_hint_usd: float = 0.0
    reasons: list = field(default_factory=list)

    def as_dict(self):
        return self.__dict__.copy()


def evaluate_candidate(cfg: Config, client, store, chain: int, address: str,
                       known_good: dict | None = None) -> SweepProposal:
    p = SweepProposal(chain=chain, address=address)
    try:
        code = client.get_code(chain, address)
    except Exception:
        code = "0x"
    if bc.is_empty(code):
        p.reasons.append("no code")
        return p
    kg = known_good if known_good is not None else store.known_good_all()
    if bc.canonical_codehash(code) in kg:
        p.reasons.append("known-good clone (skip)")
        return p
    try:
        src = client.get_source(chain, address)
        p.verified = bool(src.get("verified"))
        p.name = src.get("name", "")
    except Exception:
        pass
    try:
        bal = client.get_balance(chain, address)
        ch = cfg.chains.by_id(chain)
        price = cfg.price_usd(ch.symbol) if ch else None
        if price:
            p.value_hint_usd = bal / 1e18 * price
    except Exception:
        pass

    score = 0.0
    if p.value_hint_usd >= cfg.policy.min_live_value_usd:
        score += 0.5
        p.reasons.append(f"holds ~${p.value_hint_usd:,.0f} native value")
    if p.verified:
        score += 0.2
        p.reasons.append("verified source (auditable)")
    else:
        score += 0.1
        p.reasons.append("unverified (raises cost, but unreviewed)")
    p.score = round(min(1.0, score), 3)
    return p


def cold_sweep(cfg: Config, client, store, candidates: list[dict]) -> list[SweepProposal]:
    kg = store.known_good_all()
    props = [evaluate_candidate(cfg, client, store, c["chain"], c["address"], kg)
             for c in candidates]
    props = [p for p in props if p.score > 0 and "known-good clone (skip)" not in p.reasons]
    props.sort(key=lambda x: x.score, reverse=True)
    return props
