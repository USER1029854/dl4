"""Expected-value ranking.

    EV  ~=  P(a live, unfound bug exists)      # moved by which selector fired, how hard
          x P(nobody else reports it first)    # moved by duplicate risk
          x realistic payout                   # moved by program selection
          ( x P(the audit finds it) )          # the downstream term; constant here

We deliberately let a hard-firing mechanical selector outrank a larger target
chosen only because it holds money: P(bug) is driven by selector strength, so an
unreviewed delta in a value path (strength ~0.8) beats a $20B pool with no anomaly
signal (base rate ~0.05), exactly as the spec requires. Cost is reported so the
queue is worked by EV, and net EV (EV - cost) breaks ties and gates promotion.
"""
from __future__ import annotations

from dataclasses import dataclass

BASE_P_BUG = 0.05
STRENGTH_GAIN = 0.6
P_BUG_CAP = 0.9


@dataclass
class EV:
    ev_usd: float
    ev_net_usd: float
    p_bug: float
    p_nobody_first: float
    ceiling_usd: float
    cost_usd: float
    dominant_selector: str
    dominant_strength: float
    basis: str


def expected_value(gate, dup_risk, signals) -> EV:
    if signals:
        dom = max(signals, key=lambda s: s.strength)
        max_strength = dom.strength
        dom_sel = dom.selector
    else:
        max_strength = 0.0
        dom_sel = "(none)"
    p_bug = min(P_BUG_CAP, BASE_P_BUG + STRENGTH_GAIN * max_strength)
    p_nobody = max(0.0, 1.0 - dup_risk.score)
    ceiling = gate.ceiling_realistic_usd
    ev = p_bug * p_nobody * ceiling
    ev_net = ev - gate.cost_usd
    basis = (f"EV ${ev:,.0f} = P(bug) {p_bug:.2f} x P(no-dup) {p_nobody:.2f} x "
             f"ceiling ${ceiling:,.0f}; dominant={dom_sel}@{max_strength:.2f}; "
             f"cost ${gate.cost_usd:,.0f}; net ${ev_net:,.0f}")
    return EV(ev_usd=round(ev, 2), ev_net_usd=round(ev_net, 2), p_bug=round(p_bug, 3),
              p_nobody_first=round(p_nobody, 3), ceiling_usd=ceiling, cost_usd=gate.cost_usd,
              dominant_selector=dom_sel, dominant_strength=max_strength, basis=basis)
