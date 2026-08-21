"""The economic gate --- four checks, applied before anything else, cheapest first.

A target must clear all four to enter the queue:
  1. There is a way to get paid        (a live program / competition / paying venue)
  2. The ceiling exceeds your cost      (realistic payout > audit cost)
  3. There is live value now            (summed balances, not an aggregator's TVL)
  4. It is in program scope             (relevant contracts inside scope)

Every answer is emitted as a NUMBER, not an adjective. Live value is summed from
on-chain reads at evaluation time; a config `tvl_hint` is used only as a labelled
lead when no summable source is declared.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config, Target
from .crypto import selector

SEL_BALANCEOF = selector("balanceOf(address)")  # 0x70a08231

# venues we treat as demonstrably paying; others still count if pays_history=True
PAYING_VENUES = {"immunefi", "cantina", "code4rena", "hackenproof", "self"}


@dataclass
class GateCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class GateResult:
    target_key: str
    passed: bool = False
    reject_reason: str = ""
    # the four numbers
    venue: str = "none"
    program_id: str = "none"
    program_url: str = ""
    pays_history: bool = False
    ceiling_max_usd: float = 0.0
    ceiling_realistic_usd: float = 0.0
    severity_floor: str = "none"
    live_value_usd: float = 0.0
    value_is_lead: bool = False
    value_breakdown: list = field(default_factory=list)
    scope_status: str = "unconfirmed"
    scope_url: str = ""
    cost_usd: float = 0.0
    program_stale: bool = False
    checks: list = field(default_factory=list)

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        d["checks"] = [c.__dict__ for c in self.checks]
        return d


def _parse_uint(res) -> int | None:
    if res is None:
        return None
    if isinstance(res, int):
        return res
    s = str(res)
    try:
        return int(s, 16) if s.startswith("0x") else int(s)
    except ValueError:
        return None


def sum_live_value(cfg: Config, client, target: Target) -> tuple[float, bool, list]:
    """Return (usd_total, is_lead, breakdown). Sums declared value_calls live."""
    breakdown: list[dict] = []
    total = 0.0
    if target.value_calls:
        for vc in target.value_calls:
            entry = {"method": vc.method, "symbol": vc.symbol, "ok": False,
                     "amount": None, "usd": None, "source": ""}
            try:
                if vc.method == "native":
                    wei = client.get_balance(target.chain, target.address)
                    amt = wei / (10 ** vc.decimals)
                    entry["source"] = f"balance({target.address})"
                elif vc.method == "erc20":
                    holder = vc.holder or target.address
                    data = SEL_BALANCEOF + holder.lower().replace("0x", "").rjust(64, "0")
                    raw = _parse_uint(client.eth_call(target.chain, vc.token, data))
                    amt = (raw or 0) / (10 ** vc.decimals)
                    entry["source"] = f"{vc.token}.balanceOf({holder})"
                elif vc.method == "view_uint":
                    data = selector(vc.signature)
                    raw = _parse_uint(client.eth_call(target.chain, target.address, data))
                    amt = (raw or 0) / (10 ** vc.decimals)
                    entry["source"] = f"{target.address}.{vc.signature}"
                else:
                    breakdown.append(entry)
                    continue
                entry["amount"] = amt
                price = cfg.price_usd(vc.symbol)
                if price is not None:
                    usd = amt * price
                    entry["usd"] = usd
                    total += usd
                entry["ok"] = True
            except Exception as exc:
                entry["error"] = str(exc)[:80]
            breakdown.append(entry)
        return total, False, breakdown
    # no summable source declared: fall back to the labelled lead
    if target.tvl_hint_usd:
        return target.tvl_hint_usd, True, [
            {"method": "tvl_hint", "usd": target.tvl_hint_usd,
             "source": target.tvl_hint_source or "config hint (lead only)", "ok": True}]
    return 0.0, True, []


def evaluate(cfg: Config, client, target: Target, unverified: bool = False) -> GateResult:
    prog = cfg.programs.get(target.program)
    r = GateResult(target_key=target.key)
    r.program_id = prog.id
    r.venue = prog.venue
    r.program_url = prog.url
    r.pays_history = prog.pays_history
    r.scope_url = prog.scope_url
    r.severity_floor = prog.severity_floor
    r.ceiling_max_usd = prog.max_bounty_usd
    r.ceiling_realistic_usd = prog.max_bounty_usd * cfg.policy.realistic_ceiling_fraction
    r.cost_usd = cfg.policy.audit_cost_usd + (cfg.policy.unverified_surcharge_usd if unverified else 0)

    # staleness downgrades scope confidence
    age = prog.age_days()
    r.program_stale = age is not None and age > cfg.policy.program_staleness_days

    # ---- 1. way to get paid --------------------------------------------------
    can_pay = prog.venue != "none" and (prog.venue in PAYING_VENUES or prog.pays_history)
    r.checks.append(GateCheck(
        "payment_venue", can_pay,
        f"venue={prog.venue} pays_history={prog.pays_history}"))
    if not can_pay:
        r.reject_reason = "no payment venue (disclosure obligation, not income)"
        return r

    # ---- 2. ceiling exceeds cost --------------------------------------------
    ceil_ok = r.ceiling_realistic_usd >= r.cost_usd and prog.severity_floor != "none"
    r.checks.append(GateCheck(
        "ceiling_gt_cost", ceil_ok,
        f"realistic_ceiling=${r.ceiling_realistic_usd:,.0f} vs cost=${r.cost_usd:,.0f} "
        f"(max=${r.ceiling_max_usd:,.0f}, floor={prog.severity_floor})"))
    if not ceil_ok:
        r.reject_reason = "ceiling below cost (negative-EV regardless of breakage)"
        return r

    # ---- 3. live value now --------------------------------------------------
    value, is_lead, breakdown = sum_live_value(cfg, client, target)
    r.live_value_usd = value
    r.value_is_lead = is_lead
    r.value_breakdown = breakdown
    value_ok = value >= cfg.policy.min_live_value_usd
    r.checks.append(GateCheck(
        "live_value", value_ok,
        f"${value:,.0f}{' (LEAD, not summed)' if is_lead else ' (summed live)'} "
        f">= min ${cfg.policy.min_live_value_usd:,.0f}"))
    if not value_ok:
        r.reject_reason = "no live value (fails downstream reachability gate)"
        return r

    # ---- 4. in scope --------------------------------------------------------
    scope = prog.in_scope(target.chain, target.address)
    if r.program_stale and scope == "in_scope":
        scope = "unconfirmed"  # stale entry: don't trust cached scope
    r.scope_status = scope
    scope_ok = scope != "out_of_scope"
    r.checks.append(GateCheck(
        "in_scope", scope_ok,
        f"scope={scope}{' (program entry stale; re-read scope_url)' if r.program_stale else ''}"))
    if not scope_ok:
        r.reject_reason = "out of program scope (unpaid work)"
        return r

    r.passed = True
    return r
