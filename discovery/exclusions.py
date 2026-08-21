"""Hard exclusions --- candidates that die outright. Seconds to apply, engagements saved.

Covered here (the ones not already handled by the economic gate):
  * Byte-identical to a known-good template (unmodified V2 pair, stock OZ, standard
    minimal proxy). We maintain a canonical-codehash set built from reference
    deployments and check against it first.
  * Currently inside an OPEN competition scope (config/competitions.toml).

Not here (handled elsewhere, by design):
  * ceiling-below-cost / no-program / no-live-value  -> the economic gate.
  * recently & thoroughly covered                    -> priced by duplicate.py, not killed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from . import bytecode as bc
from .config import Config, Target


@dataclass
class ExclusionResult:
    excluded: bool = False
    reasons: list = field(default_factory=list)   # hard kills
    flags: list = field(default_factory=list)     # notes, not kills

    def as_dict(self) -> dict:
        return {"excluded": self.excluded, "reasons": self.reasons, "flags": self.flags}


def build_known_good_set(cfg: Config, client, store) -> dict[str, str]:
    """Compute + cache canonical codehashes of known-good reference deployments."""
    for ref in cfg.known_good.get("reference", []):
        try:
            code = client.get_code(ref["chain"], ref["address"])
            ch = bc.canonical_codehash(code)
            if not store.known_good_get(ch):
                store.known_good_put(ch, ref.get("label", ref["address"]))
        except Exception:
            continue
    return store.known_good_all()


def _competition_active(cfg: Config, target: Target, today: date) -> dict | None:
    comps = cfg.known_good  # placeholder to keep signature; real data loaded below
    from .config import _load_toml
    data = _load_toml("competitions.toml")
    for comp in data.get("competition", []):
        ends = comp.get("ends", "")
        try:
            if ends and datetime.strptime(ends, "%Y-%m-%d").date() < today:
                continue
        except ValueError:
            pass
        addrs = [a.lower() for a in comp.get("addresses", [])]
        if target.address.lower() in addrs:
            return comp
        proto = comp.get("protocol", "").lower()
        if proto and proto in target.protocol.lower():
            return comp
    return None


def check_exclusions(cfg: Config, client, store, target: Target,
                     code: str | None = None, known_good: dict | None = None,
                     today: date | None = None) -> ExclusionResult:
    today = today or date.today()
    res = ExclusionResult()
    if code is None:
        try:
            code = client.get_code(target.chain, target.address)
        except Exception:
            code = "0x"

    # empty / EOA
    if bc.is_empty(code):
        res.excluded = True
        res.reasons.append("no code at address (EOA or self-destructed)")
        return res

    # minimal proxy clone: the shell is known-good; the implementation is the target
    impl = bc.eip1167_implementation(code)
    if impl:
        res.flags.append(f"EIP-1167 minimal-proxy clone -> evaluate implementation {impl}, not the shell")

    # known-good template by canonical codehash
    kg = known_good if known_good is not None else store.known_good_all()
    ch = bc.canonical_codehash(code)
    if ch in kg:
        res.excluded = True
        res.reasons.append(f"byte-identical to known-good template: {kg[ch]} (canonical codehash {ch[:18]}...)")
        return res

    # open competition
    comp = _competition_active(cfg, target, today)
    if comp:
        res.excluded = True
        res.reasons.append(
            f"inside OPEN competition scope ({comp.get('platform','?')}: {comp.get('protocol','')}, "
            f"ends {comp.get('ends','?')}) --- revisit after close")
        return res

    return res
