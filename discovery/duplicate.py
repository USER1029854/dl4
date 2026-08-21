"""Duplicate-risk pricing --- the third EV term, the one that decides whether a
correct finding actually pays.

'How likely is it that if I find something here, someone else already has?' We
estimate it mechanically from: number/recency of published audits, whether a
competition ran, visible bounty engagement, whether the codebase is a fork of
something heavily reviewed, and how long the current bytecode has sat unchanged
(the longer, the more eyes). Score in [0,1]; a high-value target with high
duplicate risk can and should rank below a modest one nobody is watching.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config, Target


@dataclass
class DuplicateRisk:
    score: float = 0.0
    factors: list = field(default_factory=list)
    summary: str = ""
    n_audits: int = 0
    n_competitions: int = 0
    n_incidents: int = 0
    deployed_days: int | None = None

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _band(score: float) -> str:
    if score < 0.25:
        return "LOW"
    if score < 0.5:
        return "MODERATE"
    if score < 0.75:
        return "HIGH"
    return "VERY HIGH"


def price(cfg: Config, target: Target, deployed_days: int | None = None,
          fork_of_reviewed: bool = False, active_engagement: bool = False,
          competition_recent: bool | None = None) -> DuplicateRisk:
    w_audit = cfg.policy.get("duplicate", "per_published_audit", 0.15)
    w_comp = cfg.policy.get("duplicate", "recent_competition", 0.35)
    w_eng = cfg.policy.get("duplicate", "active_bounty_engagement", 0.10)
    w_fork = cfg.policy.get("duplicate", "fork_of_reviewed", 0.20)
    w_year = cfg.policy.get("duplicate", "per_year_deployed", 0.08)

    audits = [p for p in target.prior_art if p.kind == "audit"]
    comps = [p for p in target.prior_art if p.kind == "competition"]
    incidents = [p for p in target.prior_art if p.kind == "incident"]

    r = DuplicateRisk(n_audits=len(audits), n_competitions=len(comps),
                      n_incidents=len(incidents), deployed_days=deployed_days)
    score = 0.0

    if audits:
        c = min(w_audit * len(audits), 0.45)
        score += c
        r.factors.append(f"+{c:.2f} {len(audits)} published audit(s)")
    if comps or competition_recent:
        n = max(len(comps), 1 if competition_recent else 0)
        c = w_comp if n else 0.0
        score += c
        if c:
            r.factors.append(f"+{c:.2f} competition has run over this code")
    if active_engagement:
        score += w_eng
        r.factors.append(f"+{w_eng:.2f} active bounty engagement on the program")
    if fork_of_reviewed:
        score += w_fork
        r.factors.append(f"+{w_fork:.2f} fork of a heavily-reviewed codebase")
    if deployed_days is not None:
        years = deployed_days / 365.0
        c = min(w_year * years, 0.3)
        if c > 0:
            score += c
            r.factors.append(f"+{c:.2f} bytecode unchanged ~{years:.1f}y (more eyes have passed)")
    else:
        r.factors.append("~0.00 deployed-age unknown (monitor will accumulate first-seen)")

    score = max(0.0, min(1.0, score))
    r.score = round(score, 3)
    band = _band(score)
    if band == "LOW":
        tail = "few eyes here --- a correct finding is likely still unclaimed."
    elif band == "MODERATE":
        tail = "some coverage; a finding may be contested but is not crowded."
    elif band == "HIGH":
        tail = "well-watched; expect duplicates on anything but a subtle bug."
    else:
        tail = "crowded --- assume any easy finding is already claimed; only deep/novel bugs pay."
    r.summary = f"{band} duplicate risk ({r.score}): {tail}"
    return r
