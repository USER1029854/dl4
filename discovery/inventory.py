"""Candidate contract inventory --- resolve and lay out every important contract for
each watchlist candidate, live.

For each candidate this walks:
  * the entry contract (and, if it is a proxy, its implementation + admin + beacon),
  * every declared related contract (config `related_calls`: view getters that return
    an address, e.g. Aave's ADDRESSES_PROVIDER() -> getPool()/getPoolConfigurator()/...),
  * and, for each related contract that is itself a proxy, its implementation.

It also attaches the economic-gate numbers, exclusion status, duplicate risk, and the
current queue rank, so one file answers "what are the candidates, and what are all
their contracts?" Everything is read-only.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from . import bytecode as bc
from . import duplicate as dup
from . import exclusions as exc
from . import proxies
from .config import Config, Target
from .crypto import selector
from .economics import evaluate as gate_eval


@dataclass
class ContractInfo:
    role: str
    address: str
    name: str = ""
    verified: bool = False
    is_proxy: bool = False
    proxy_method: str = ""
    implementation: str = ""
    implementation_name: str = ""
    admin: str = ""
    beacon: str = ""
    explorer: str = ""
    note: str = ""


@dataclass
class CandidateInventory:
    id: str
    protocol: str
    chain: int
    chain_name: str
    address: str
    kind: str
    group: str
    value_model: str
    status: str = ""                 # promoted #N | excluded: ... | eligible | gate-reject: ...
    program: dict = field(default_factory=dict)
    live_value_usd: float = 0.0
    value_is_lead: bool = False
    value_breakdown: list = field(default_factory=list)
    scope_status: str = ""
    duplicate_risk: dict = field(default_factory=dict)
    selectors: list = field(default_factory=list)
    prior_art: list = field(default_factory=list)
    contracts: list = field(default_factory=list)   # list[ContractInfo]

    def to_json(self) -> dict:
        d = asdict(self)
        return d


def _addr_from_word(word: str | None) -> str:
    if not word or not isinstance(word, str):
        return ""
    h = word[2:] if word.startswith("0x") else word
    if len(h) < 40:
        return ""
    a = h[-40:]
    return "" if int(a, 16) == 0 else "0x" + a


def _explorer(chain, cfg, address) -> str:
    ch = cfg.chains.by_id(chain)
    return f"{ch.explorer}/address/{address}" if ch and ch.explorer else ""


def _describe(cfg: Config, client, chain: int, address: str, role: str,
              resolve_impl: bool = True) -> ContractInfo:
    info = ContractInfo(role=role, address=address, explorer=_explorer(chain, cfg, address))
    try:
        code = client.get_code(chain, address)
    except Exception:
        code = "0x"
    if bc.is_empty(code):
        info.note = "no code (EOA/unset)"
        return info
    try:
        src = client.get_source(chain, address)
        info.name = src.get("name", "")
        info.verified = bool(src.get("verified"))
    except Exception:
        pass
    if resolve_impl:
        pr = proxies.resolve(client, chain, address, code=code)
        if pr.is_proxy:
            info.is_proxy = True
            info.proxy_method = pr.method
            info.implementation = pr.implementation
            info.admin = pr.admin or ""
            info.beacon = pr.beacon or ""
            if pr.implementation:
                try:
                    isrc = client.get_source(chain, pr.implementation)
                    info.implementation_name = isrc.get("name", "")
                except Exception:
                    pass
    return info


def resolve_candidate(cfg: Config, client, store, target: Target,
                      queue_rank: int | None = None) -> CandidateInventory:
    ch = cfg.chains.by_id(target.chain)
    inv = CandidateInventory(
        id=target.id, protocol=target.protocol, chain=target.chain,
        chain_name=ch.name if ch else str(target.chain), address=target.address,
        kind=target.kind, group=target.group, value_model=target.value_model,
        selectors=list(target.selectors),
        prior_art=[{"kind": p.kind, "label": p.label, "url": p.url} for p in target.prior_art],
    )

    # entry contract (+ proxy resolution)
    entry = _describe(cfg, client, target.chain, target.address,
                      role="entry" + ("/proxy" if target.kind == "proxy" else ""))
    inv.contracts.append(entry)
    resolved = {"target": target.address}
    if entry.is_proxy and entry.implementation:
        impl = _describe(cfg, client, target.chain, entry.implementation,
                         role="implementation", resolve_impl=False)
        impl.name = impl.name or entry.implementation_name
        inv.contracts.append(impl)
        if entry.admin:
            inv.contracts.append(ContractInfo(role="proxy-admin", address=entry.admin,
                                              explorer=_explorer(target.chain, cfg, entry.admin)))
        if entry.beacon:
            inv.contracts.append(ContractInfo(role="beacon", address=entry.beacon,
                                              explorer=_explorer(target.chain, cfg, entry.beacon)))

    # related contracts, walked via view getters
    for rc in target.related_calls:
        base = resolved.get(rc.on) if rc.on else target.address
        if not base:
            inv.contracts.append(ContractInfo(role=rc.label, address="",
                                              note=f"unresolved (base '{rc.on}' missing)"))
            continue
        try:
            raw = client.eth_call(target.chain, base, selector(rc.signature))
            addr = _addr_from_word(raw)
        except Exception as e:
            addr = ""
        if not addr:
            inv.contracts.append(ContractInfo(role=rc.label, address="",
                                              note=f"{rc.signature} returned empty/zero"))
            continue
        resolved[rc.label] = addr
        info = _describe(cfg, client, target.chain, addr, role=rc.label)
        info.note = f"via {rc.on or 'entry'}.{rc.signature}"
        inv.contracts.append(info)
        if info.is_proxy and info.implementation:
            iinfo = _describe(cfg, client, target.chain, info.implementation,
                              role=f"{rc.label} implementation", resolve_impl=False)
            inv.contracts.append(iinfo)

    # economic gate + status
    impl_addr = entry.implementation or target.address
    try:
        isrc = client.get_source(target.chain, impl_addr)
        unverified = not bool(isrc.get("verified"))
    except Exception:
        unverified = True
    gate = gate_eval(cfg, client, target, unverified=unverified)
    inv.program = {
        "id": gate.program_id, "venue": gate.venue, "url": gate.program_url,
        "ceiling_realistic_usd": gate.ceiling_realistic_usd,
        "ceiling_max_usd": gate.ceiling_max_usd, "severity_floor": gate.severity_floor,
        "pays_history": gate.pays_history, "stale": gate.program_stale,
        "cost_usd": gate.cost_usd,
    }
    inv.live_value_usd = gate.live_value_usd
    inv.value_is_lead = gate.value_is_lead
    inv.value_breakdown = gate.value_breakdown
    inv.scope_status = gate.scope_status
    inv.duplicate_risk = dup.price(cfg, target).as_dict()

    # status: excluded? gate-rejected? promoted? eligible?
    ex = exc.check_exclusions(cfg, client, store, target, code=None)
    if queue_rank is not None:
        inv.status = f"PROMOTED (queue #{queue_rank})"
    elif ex.excluded:
        inv.status = "EXCLUDED: " + "; ".join(ex.reasons)
    elif not gate.passed:
        inv.status = "GATE-REJECT: " + gate.reject_reason
    else:
        inv.status = "ELIGIBLE (run pipeline to rank)"
    return inv


def build_inventory(cfg: Config, client, store, targets=None) -> list[CandidateInventory]:
    targets = targets if targets is not None else cfg.targets
    ranks = {}
    try:
        for e in store.get_queue():
            ranks[e["target_key"]] = e["rank"]
    except Exception:
        pass
    out = []
    for t in targets:
        out.append(resolve_candidate(cfg, client, store, t, queue_rank=ranks.get(t.key)))
    return out


# --------------------------------------------------------------------------- #
# rendering
# --------------------------------------------------------------------------- #
def _usd(x) -> str:
    try:
        return f"${x:,.0f}"
    except Exception:
        return str(x)


def render_markdown(cfg: Config, invs: list[CandidateInventory], generated_at: str = "") -> str:
    L = []
    L.append("# dl4 candidates — contract inventory")
    L.append("")
    if generated_at:
        L.append(f"_generated {generated_at} · all contracts resolved live, read-only_")
        L.append("")
    L.append("Every watchlist candidate with its full contract set (entry/proxy, "
             "implementation, admin, and related system contracts), plus the "
             "economic-gate numbers and current status.")
    L.append("")
    # summary table
    L.append("## Summary")
    L.append("")
    L.append("| candidate | chain | status | entry | implementation | program | live value |")
    L.append("|-----------|-------|--------|-------|----------------|---------|-----------|")
    for iv in invs:
        impl = next((c.address for c in iv.contracts if c.role == "implementation"), "—")
        L.append(f"| {iv.protocol} (`{iv.id}`) | {iv.chain_name} ({iv.chain}) | "
                 f"{iv.status.split(':')[0]} | `{iv.address}` | `{impl}` | "
                 f"{iv.program.get('venue')} | {_usd(iv.live_value_usd)}"
                 f"{' (lead)' if iv.value_is_lead else ''} |")
    L.append("")
    # per candidate
    for iv in invs:
        L.append("---")
        L.append("")
        L.append(f"## {iv.protocol} — `{iv.id}`  ·  {iv.chain_name} (chain {iv.chain})")
        L.append("")
        L.append(f"- **Status**: {iv.status}")
        L.append(f"- **Kind / group**: {iv.kind} / {iv.group or '—'}")
        p = iv.program
        L.append(f"- **Program**: {p.get('venue')} (`{p.get('id')}`) {p.get('url') or ''} · "
                 f"ceiling realistic {_usd(p.get('ceiling_realistic_usd'))} "
                 f"(max {_usd(p.get('ceiling_max_usd'))}, floor {p.get('severity_floor')}) · "
                 f"cost {_usd(p.get('cost_usd'))}" + (" · ENTRY STALE" if p.get("stale") else ""))
        L.append(f"- **Live value**: {_usd(iv.live_value_usd)}"
                 + (" (LEAD — not summed)" if iv.value_is_lead else " (summed on-chain)")
                 + f" · scope {iv.scope_status}")
        for b in iv.value_breakdown:
            if b.get("ok") and b.get("source"):
                amt = b.get("amount")
                L.append(f"    - {b.get('method')}: {amt if amt is not None else ''} "
                         f"{b.get('symbol','')} = {_usd(b.get('usd')) if b.get('usd') is not None else 'unpriced'} "
                         f"[`{b.get('source')}`]")
        dr = iv.duplicate_risk
        L.append(f"- **Duplicate risk**: {dr.get('summary','')}")
        L.append(f"- **Selectors (configured)**: {', '.join(iv.selectors) or '—'}")
        L.append(f"- **Value model** (hypothesis): {iv.value_model}")
        L.append("")
        L.append("### Contracts")
        L.append("")
        L.append("| role | address | name | verified | proxy → impl | explorer |")
        L.append("|------|---------|------|----------|--------------|----------|")
        for c in iv.contracts:
            if not c.address:
                L.append(f"| {c.role} | — | | | | {c.note} |")
                continue
            px = ""
            if c.is_proxy and c.implementation:
                px = f"{c.proxy_method} → `{c.implementation}`" + (f" ({c.implementation_name})" if c.implementation_name else "")
            elif c.role == "implementation":
                px = "(impl)"
            link = f"[explorer]({c.explorer})" if c.explorer else ""
            name = c.name or c.implementation_name or ""
            L.append(f"| {c.role} | `{c.address}` | {name} | {'yes' if c.verified else 'no'} | {px} | {link} |")
        L.append("")
        if iv.prior_art:
            L.append("### Prior art")
            for pa in iv.prior_art:
                L.append(f"- [{pa['kind']}] {pa['label']} {pa.get('url') or ''}")
            L.append("")
    return "\n".join(L)
