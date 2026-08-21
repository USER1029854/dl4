"""Pipeline orchestration.

Order (each stage cheaper than the next, expensive work gated behind cheap checks):

    known-good set -> per target: exclusions -> economic gate -> selectors ->
    duplicate pricing -> pre-promotion confirmation -> EV -> dossier ->
    rank + cap -> queue + instrumentation log.

The economic gate and hard exclusions run first so we never spend selector work on
a target that can't pay or is a known clone. config_drift and fork_propagation are
computed once across groups/incidents and attached to the relevant targets.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import bytecode as bc
from . import dossier as dsr
from . import exclusions as exc
from . import proxies
from . import selectors as sel
from .config import Config, Target
from .duplicate import price as price_dup
from .economics import evaluate as gate_eval
from .ranking import expected_value


@dataclass
class PipelineResult:
    promoted: list = field(default_factory=list)   # queue entries (dict)
    rejects: list = field(default_factory=list)
    dropped: int = 0
    stats: dict = field(default_factory=dict)


def _map_event_to_signal(cfg, ev) -> sel.Signal:
    selector = ev["selector"]
    if selector == "config_drift":
        summary = (f"admin/role changed: {(ev['old'] or '-')[:16]} -> {(ev['new'] or '-')[:16]} "
                   f"--- cross-deployment/role drift")
        strength = 0.5
    else:
        selector = "freshness"
        summary = (f"FRESH {ev['kind']} change: {(ev['old'] or '-')[:16]} -> {(ev['new'] or '-')[:16]} "
                   f"--- unreviewed value path on live money, inside pre-coverage window")
        strength = 0.8
    return sel.Signal(selector=selector, target_key=ev["target_key"], strength=strength,
                      summary=summary, computed={k: ev[k] for k in ("kind", "old", "new")})


def _dedupe(signals: list) -> list:
    seen = {}
    for s in signals:
        k = (s.selector, s.summary[:40])
        if k not in seen or s.strength > seen[k].strength:
            seen[k] = s
    return list(seen.values())


def run_pipeline(cfg: Config, client, store, targets: list[Target] | None = None,
                 write_dossiers: bool = True, out_dir: str = "output",
                 max_queue: int = 25, consume_events: bool = True) -> PipelineResult:
    targets = targets if targets is not None else cfg.targets
    result = PipelineResult()

    # ---- cheap, shared precomputation --------------------------------------
    known_good = exc.build_known_good_set(cfg, client, store)

    signals_by_target: dict[str, list] = {}

    def add_sig(s):
        signals_by_target.setdefault(s.target_key, []).append(s)

    # config drift, computed once per group
    for grp, insts in cfg.targets_by_group.items():
        if len(insts) >= 2:
            for s in sel.selector_config_drift(cfg, client, store, insts):
                add_sig(s)

    # fork propagation, incident-driven (alerting job feed)
    for s in sel.selector_fork_propagation(cfg, client, store):
        add_sig(s)

    # monitor events (freshness / role drift)
    pending = store.pending_events()
    consumed_ids = []
    for ev in pending:
        d = dict(ev)
        add_sig(_map_event_to_signal(cfg, d))
        consumed_ids.append(d["id"])

    # ---- per-target processing ---------------------------------------------
    for t in targets:
        try:
            code = client.get_code(t.chain, t.address)
        except Exception as e:
            result.rejects.append({"protocol": t.protocol, "address": t.address,
                                   "chain": t.chain, "reason": f"unreadable: {str(e)[:60]}"})
            continue

        # 1. hard exclusions (cheapest kill)
        ex = exc.check_exclusions(cfg, client, store, t, code=code, known_good=known_good)
        if ex.excluded:
            result.rejects.append({"protocol": t.protocol, "address": t.address,
                                   "chain": t.chain, "reason": "; ".join(ex.reasons)})
            continue

        # verification (for cost + confirmation)
        proxy = proxies.resolve(client, t.chain, t.address, code=code)
        impl_addr = proxy.implementation if (proxy.is_proxy and proxy.implementation) else t.address
        try:
            src_t = client.get_source(t.chain, t.address)
        except Exception:
            src_t = {"verified": False, "name": ""}
        impl_src = src_t
        if impl_addr != t.address:
            try:
                impl_src = client.get_source(t.chain, impl_addr)
            except Exception:
                impl_src = {"verified": False, "name": ""}
        unverified = not bool(impl_src.get("verified"))

        # 2. economic gate
        gate = gate_eval(cfg, client, t, unverified=unverified)
        if not gate.passed:
            result.rejects.append({"protocol": t.protocol, "address": t.address,
                                   "chain": t.chain, "reason": gate.reject_reason})
            continue

        # 3. selectors (analytical; group/event/incident ones already attached)
        sigs = list(signals_by_target.get(t.key, []))
        sigs += sel.selector_divergence(cfg, client, store, t, code=code)
        sigs += sel.selector_unaudited_value(cfg, t, gate)
        sigs += sel.selector_acknowledged(cfg, client, store, t, code=code)
        sigs = _dedupe(sigs)

        # 4. duplicate risk (with accumulated deployed-age)
        cur_hash = bc.canonical_codehash(client.get_code(t.chain, impl_addr)) if impl_addr != t.address else bc.canonical_codehash(code)
        dep_days = store.deployed_days(t.key, cur_hash)
        fork_of_reviewed = any(p.kind == "incident" for p in t.prior_art)
        dup = price_dup(cfg, t, deployed_days=int(dep_days) if dep_days else None,
                        fork_of_reviewed=fork_of_reviewed)

        # 5. pre-promotion confirmation (mechanical)
        ch = cfg.chains.by_id(t.chain)
        confirmation = {
            "contract_matches_claim": f"source name '{impl_src.get('name') or src_t.get('name') or '?'}'",
            "live_value_confirmed": (f"${gate.live_value_usd:,.0f} "
                                     + ("(summed on-chain)" if not gate.value_is_lead else "(LEAD; confirm downstream)")),
            "code_readable": ("verified source" if not unverified
                              else "unverified --- decompile (bytecode present); +surcharge in cost"),
            "chain_forkable": f"yes ({ch.name} via {'etherscan-v2' if ch.etherscan_v2 else 'blockscout'})" if ch else "unknown",
            "proxy_resolved": (f"{proxy.method} -> {impl_addr}" if proxy.is_proxy else "not a proxy"),
        }

        # 6. expected value
        ev = expected_value(gate, dup, sigs)

        # promotion decision: gate passed, not excluded, positive net EV
        if ev.ev_net_usd <= 0 and not sigs:
            result.rejects.append({"protocol": t.protocol, "address": t.address,
                                   "chain": t.chain,
                                   "reason": f"negative net EV (${ev.ev_net_usd:,.0f}); no selector fired"})
            continue

        # 7. dossier
        verification = [{
            "address": t.address, "role": "entry" + ("/proxy" if proxy.is_proxy else ""),
            "verified": bool(src_t.get("verified")), "decompilable": not bc.is_empty(code),
            "name": src_t.get("name", "")}]
        if impl_addr != t.address:
            icode = client.get_code(t.chain, impl_addr)
            verification.append({
                "address": impl_addr, "role": "implementation",
                "verified": bool(impl_src.get("verified")), "decompilable": not bc.is_empty(icode),
                "name": impl_src.get("name", "")})

        dossier = dsr.Dossier(
            target_key=t.key, protocol=t.protocol, chain=t.chain, address=t.address,
            kind=t.kind, value_model_hypothesis=t.value_model,
            proxy=proxy.as_dict(), gate=gate.as_dict(),
            signals=[s.as_dict() for s in sigs], duplicate_risk=dup.as_dict(),
            verification=verification, confirmation=confirmation,
            prior_art=[{"kind": p.kind, "label": p.label, "url": p.url} for p in t.prior_art],
            ev=ev.__dict__, cost_estimate_usd=gate.cost_usd, ranking_basis=ev.basis,
            generated_at=dsr.now_iso(),
        )

        dominant = ev.dominant_selector
        result.promoted.append({
            "target_key": t.key, "protocol": t.protocol, "selector": dominant,
            "ev_usd": ev.ev_usd, "ev_net_usd": ev.ev_net_usd, "dup_risk": dup.score,
            "cost_usd": gate.cost_usd, "dossier": dossier.as_dict(),
        })

    # ---- rank + cap ---------------------------------------------------------
    result.promoted.sort(key=lambda e: e["ev_net_usd"], reverse=True)
    if len(result.promoted) > max_queue:
        result.dropped = len(result.promoted) - max_queue
        result.promoted = result.promoted[:max_queue]

    store.clear_queue()
    for i, e in enumerate(result.promoted, start=1):
        e["rank"] = i
        store.log_promotion(e["target_key"], e["protocol"], e["selector"],
                            e["dup_risk"], e["cost_usd"], e["ev_usd"])
        store.upsert_queue(e["target_key"], i, e["ev_usd"], e["selector"],
                           e["cost_usd"], e["dup_risk"], e["dossier"])

    if consume_events and consumed_ids:
        store.consume_events(consumed_ids)

    # ---- write outputs ------------------------------------------------------
    if write_dossiers:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        doss = out / "dossiers"
        doss.mkdir(exist_ok=True)
        for stale in doss.glob("*.md"):  # avoid stale files from prior runs' rankings
            stale.unlink()
        meta = {"generated_at": dsr.now_iso(), "promoted": len(result.promoted),
                "rejected": len(result.rejects), "rejects": result.rejects,
                "http": client.stats.get("http"), "cache": client.stats.get("cache")}
        (out / "queue.md").write_text(dsr.render_queue_markdown(result.promoted, meta))
        (out / "queue.json").write_text(json.dumps(
            {"meta": meta, "queue": result.promoted}, indent=2, default=str))
        for e in result.promoted:
            d = dsr.Dossier(**e["dossier"])
            safe = e["target_key"].replace(":", "_")
            (out / "dossiers" / f"{e['rank']:02d}_{safe}.md").write_text(dsr.render_markdown(d))

    result.stats = dict(client.stats)
    result.stats.update({"promoted": len(result.promoted), "rejected": len(result.rejects),
                         "dropped": result.dropped})
    return result
