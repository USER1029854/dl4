"""The dossier --- the artifact handed downstream.

The audit prompt opens with a pre-flight that verifies the premise it was handed.
This makes that pre-flight cheap by handing it a premise that holds: addresses with
proxies resolved, the four economic-gate numbers, which selector fired and what it
computed, the duplicate-risk line, verification/decompilability per contract, prior
art with links, a one-line value-model hypothesis, and an estimated cost.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Dossier:
    target_key: str
    protocol: str
    chain: int
    address: str
    kind: str
    value_model_hypothesis: str
    proxy: dict                    # resolution: is_proxy, method, implementation, admin
    gate: dict                     # economic-gate numbers
    signals: list                  # [{selector, strength, summary, computed}]
    duplicate_risk: dict           # {score, summary, factors}
    verification: list             # per-contract: {address, role, verified, decompilable}
    confirmation: dict             # pre-promotion mechanical checks
    prior_art: list                # [{kind, label, url}]
    ev: dict                       # ranking numbers + basis
    cost_estimate_usd: float
    ranking_basis: str
    generated_at: str = ""

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        return d


def _fmt_usd(x) -> str:
    try:
        return f"${x:,.0f}"
    except Exception:
        return str(x)


def render_markdown(d: Dossier) -> str:
    g = d.gate
    L = []
    L.append(f"## {d.protocol} --- `{d.address}` (chain {d.chain})")
    L.append("")
    L.append(f"- **Value-model hypothesis** (for the audit to confirm/correct): {d.value_model_hypothesis}")
    p = d.proxy
    if p.get("is_proxy"):
        L.append(f"- **Proxy**: {p.get('method')} -> implementation `{p.get('implementation')}`"
                 + (f", admin `{p.get('admin')}`" if p.get("admin") else ""))
    else:
        L.append("- **Proxy**: not a proxy (implementation == address)")
    L.append("")
    L.append("### Economic gate (numbers, not adjectives)")
    L.append(f"- **Payment venue**: {g.get('venue')} ({g.get('program_id')}) "
             f"{g.get('program_url') or ''} | pays_history={g.get('pays_history')}"
             + (" | ENTRY STALE - re-read scope" if g.get("program_stale") else ""))
    L.append(f"- **Ceiling**: realistic {_fmt_usd(g.get('ceiling_realistic_usd'))} "
             f"(program max {_fmt_usd(g.get('ceiling_max_usd'))}, floor {g.get('severity_floor')})")
    val = _fmt_usd(g.get("live_value_usd"))
    L.append(f"- **Live value**: {val} "
             + ("(LEAD - not summed on-chain)" if g.get("value_is_lead") else "(summed on-chain now)"))
    for b in g.get("value_breakdown", []):
        if b.get("ok") and b.get("source"):
            amt = b.get("amount")
            L.append(f"    - {b.get('method')}: {amt if amt is not None else ''} {b.get('symbol','')} "
                     f"= {_fmt_usd(b.get('usd')) if b.get('usd') is not None else 'unpriced'}  "
                     f"[`{b.get('source')}`]")
    L.append(f"- **Scope**: {g.get('scope_status')} ({g.get('scope_url') or 'n/a'})")
    L.append("")
    L.append("### Selector(s) that fired")
    if d.signals:
        for s in sorted(d.signals, key=lambda x: x["strength"], reverse=True):
            L.append(f"- **{s['selector']}** (strength {s['strength']:.2f}): {s['summary']}")
    else:
        L.append("- (no mechanical selector fired; promoted on economic merit only --- low P(bug))")
    L.append("")
    L.append(f"### Duplicate risk\n- {d.duplicate_risk.get('summary')}")
    for f in d.duplicate_risk.get("factors", []):
        L.append(f"    - {f}")
    L.append("")
    L.append("### Verification / decompilability")
    for v in d.verification:
        L.append(f"- `{v['address']}` ({v['role']}): "
                 f"verified={v['verified']}, decompilable={v['decompilable']}"
                 + (f", name={v.get('name')}" if v.get("name") else ""))
    L.append("")
    L.append("### Pre-promotion confirmation")
    for k, v in d.confirmation.items():
        L.append(f"- {k}: {v}")
    L.append("")
    if d.prior_art:
        L.append("### Prior art")
        for pa in d.prior_art:
            L.append(f"- [{pa.get('kind')}] {pa.get('label')} {pa.get('url') or ''}")
        L.append("")
    L.append("### Ranking")
    L.append(f"- **Cost estimate**: {_fmt_usd(d.cost_estimate_usd)}")
    L.append(f"- **Basis**: {d.ranking_basis}")
    L.append("")
    return "\n".join(L)


def render_queue_markdown(entries: list[dict], meta: dict) -> str:
    L = []
    L.append("# dl4 discovery queue")
    L.append("")
    L.append(f"_generated {meta.get('generated_at','')} | promoted {meta.get('promoted',0)} "
             f"| rejected {meta.get('rejected',0)} | http {meta.get('http',0)} "
             f"cache {meta.get('cache',0)}_")
    L.append("")
    L.append("Ranked by expected value. A hard-firing mechanical selector outranks a "
             "larger target chosen only for holding money.")
    L.append("")
    L.append("| # | target | chain | selector | EV (net) | dup | value | ceiling |")
    L.append("|---|--------|-------|----------|----------|-----|-------|---------|")
    for e in entries:
        d = e["dossier"]
        L.append(f"| {e['rank']} | {d['protocol']} | {d['chain']} | "
                 f"{e['selector']} | {_fmt_usd(e['ev_usd'])} ({_fmt_usd(d['ev'].get('ev_net_usd'))}) | "
                 f"{e['dup_risk']:.2f} | {_fmt_usd(d['gate'].get('live_value_usd'))} | "
                 f"{_fmt_usd(d['gate'].get('ceiling_realistic_usd'))} |")
    L.append("")
    if meta.get("rejects"):
        L.append("## Rejected (with reason)")
        for r in meta["rejects"]:
            L.append(f"- **{r['protocol']}** `{r['address']}` (chain {r['chain']}): {r['reason']}")
        L.append("")
    return "\n".join(L)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
