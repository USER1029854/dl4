"""Command-line interface for the dl4 discovery stage.

    python -m discovery.cli monitor          # standing monitor: snapshot + diff watchlist
    python -m discovery.cli run              # full pipeline -> ranked queue + dossiers
    python -m discovery.cli queue            # show the current queue
    python -m discovery.cli dossier <key>    # print one dossier
    python -m discovery.cli gate <target_id> # run the economic gate on a watchlist target
    python -m discovery.cli verify <chain> <address>   # pre-promotion mechanical checks
    python -m discovery.cli sweep --candidates c.json  # cold sweep -> watchlist proposals
    python -m discovery.cli stats            # selector base rates from the instrumentation log
    python -m discovery.cli outcome <key> --paid --payout 50000 --actual-cost 1400
    python -m discovery.cli register rebuttal add|list|derive ...
    python -m discovery.cli register dormant add|list ...

All operations are read-only against chains. Requires ETHERSCAN_API_KEY (and
optionally BLOCKSCOUT_API_KEY) in the environment; keys are never written anywhere.
"""
from __future__ import annotations

import argparse
import json
import sys

from .client import ReadOnlyClient
from .config import load_config
from .store import Store


def _ctx():
    cfg = load_config()
    return cfg, ReadOnlyClient(cfg.chains), Store()


def cmd_monitor(args):
    from .monitor import run_monitor
    cfg, cl, st = _ctx()
    rep = run_monitor(cfg, cl, st)
    print(f"monitor pass: baselines={rep.baselines} changed={rep.changed} events={len(rep.events)}")
    for s in rep.statuses:
        if s.error:
            print(f"  ! {s.protocol:18s} {s.error[:70]}")
        else:
            tag = "BASELINE" if (s.baseline and not s.changes) else ("CHANGED" if s.changes else "stable")
            print(f"  {tag:8s} {s.protocol:18s} impl={s.impl[:12]} codehash={s.codehash[:12]} "
                  f"admin={(s.admin or '-')[:12]}")
            for ch in s.changes:
                print(f"           -> {ch['kind']}: {ch['old']} -> {ch['new']}")
    if rep.events:
        print(f"\n{len(rep.events)} change event(s) queued for the next `run`.")


def cmd_run(args):
    from .pipeline import run_pipeline
    cfg, cl, st = _ctx()
    r = run_pipeline(cfg, cl, st, out_dir=args.out, max_queue=args.max_queue)
    print(f"promoted {len(r.promoted)} | rejected {len(r.rejects)} | dropped {r.dropped}")
    print(f"{'#':>2}  {'protocol':18s} {'chain':>6} {'selector':16s} {'EV(net)':>12} {'dup':>5} {'value':>16}")
    for e in r.promoted:
        d = e["dossier"]
        print(f"{e['rank']:>2}  {e['protocol']:18s} {d['chain']:>6} {e['selector']:16s} "
              f"{e['ev_net_usd']:>12,.0f} {e['dup_risk']:>5.2f} {d['gate']['live_value_usd']:>16,.0f}")
    if r.rejects:
        print("\nrejected:")
        for rej in r.rejects:
            print(f"  {rej['protocol']:18s} ch{rej['chain']:<6} {rej['reason']}")
    print(f"\nwrote {args.out}/queue.md, {args.out}/queue.json, {args.out}/dossiers/*.md")
    print(f"http={r.stats.get('http')} cache={r.stats.get('cache')} errors={r.stats.get('errors')}")


def cmd_queue(args):
    _, _, st = _ctx()
    q = st.get_queue()
    if not q:
        print("queue empty --- run `python -m discovery.cli run` first")
        return
    for e in q:
        d = e["dossier"]
        print(f"#{e['rank']:>2} {d.get('protocol'):18s} ch{d.get('chain')} "
              f"EV=${e['ev_usd']:,.0f} dup={e['dup_risk']:.2f} sel={e['selector']} "
              f"-> {d.get('address')}")


def cmd_dossier(args):
    from .dossier import Dossier, render_markdown
    _, _, st = _ctx()
    for e in st.get_queue():
        if e["target_key"] == args.key or e["dossier"].get("address", "").lower() == args.key.lower():
            print(render_markdown(Dossier(**e["dossier"])))
            return
    print(f"no dossier for {args.key} in the current queue")


def cmd_gate(args):
    from .economics import evaluate
    cfg, cl, st = _ctx()
    t = next((x for x in cfg.targets if x.id == args.target or x.address.lower() == args.target.lower()), None)
    if not t:
        print(f"no watchlist target '{args.target}'")
        return
    r = evaluate(cfg, cl, t)
    print(f"{t.protocol} {t.address} (chain {t.chain}): {'PASS' if r.passed else 'REJECT'}")
    for c in r.checks:
        print(f"  [{'x' if c.passed else ' '}] {c.name}: {c.detail}")
    if not r.passed:
        print(f"  reject: {r.reject_reason}")


def cmd_verify(args):
    from . import bytecode as bc, proxies
    cfg, cl, st = _ctx()
    chain = args.chain
    addr = args.address
    code = cl.get_code(chain, addr)
    if bc.is_empty(code):
        print(f"{addr}: NO CODE (EOA or self-destructed)")
        return
    pr = proxies.resolve(cl, chain, addr, code=code)
    src = cl.get_source(chain, addr)
    ch = cfg.chains.resolve(chain)
    print(f"verify {addr} on chain {chain} ({ch.name if ch else '?'})")
    print(f"  code: {len(bc.to_bytes(code))} bytes | canonical codehash {bc.canonical_codehash(code)}")
    print(f"  verified source: {src.get('verified')} | name: {src.get('name')}")
    print(f"  proxy: {pr.is_proxy} method={pr.method} impl={pr.implementation} admin={pr.admin}")
    if pr.is_proxy and pr.implementation:
        isrc = cl.get_source(chain, pr.implementation)
        print(f"  impl verified: {isrc.get('verified')} name: {isrc.get('name')}")
    print(f"  chain forkable: {'yes' if ch else 'unknown'} "
          f"({'etherscan-v2' if ch and ch.etherscan_v2 else 'blockscout'})")


def cmd_candidates(args):
    from . import inventory
    from .dossier import now_iso
    import json as _json
    from pathlib import Path
    cfg, cl, st = _ctx()
    invs = inventory.build_inventory(cfg, cl, st)
    md = inventory.render_markdown(cfg, invs, generated_at=now_iso())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidates.md").write_text(md)
    (out / "candidates.json").write_text(_json.dumps(
        {"generated_at": now_iso(), "candidates": [iv.to_json() for iv in invs]},
        indent=2, default=str))
    print(f"{len(invs)} candidate(s) -> {args.out}/candidates.md, {args.out}/candidates.json\n")
    for iv in invs:
        n = len([c for c in iv.contracts if c.address])
        print(f"  {iv.protocol:16s} {iv.chain_name:9s} {iv.status.split(':')[0]:20s} "
              f"{n:>2} contracts  entry={iv.address}")
    print(f"\nhttp={cl.stats.get('http')} cache={cl.stats.get('cache')} errors={cl.stats.get('errors')}")


def cmd_sweep(args):
    from .sweep import cold_sweep
    cfg, cl, st = _ctx()
    cands = json.load(open(args.candidates))
    props = cold_sweep(cfg, cl, st, cands)
    print(f"{len(props)} watchlist proposal(s) (cold sweep is for REFRESHING the monitor, "
          f"not an audit queue):")
    for p in props:
        print(f"  score={p.score:.2f} ch{p.chain} {p.address} {p.name} "
              f"~${p.value_hint_usd:,.0f} :: {'; '.join(p.reasons)}")


def cmd_stats(args):
    _, _, st = _ctx()
    rows = st.selector_stats()
    if not rows:
        print("no instrumentation yet --- promote some targets with `run`")
        return
    print(f"{'selector':16s} {'promoted':>8} {'anom':>5} {'cleared':>7} {'subm':>5} "
          f"{'paid':>5} {'dupes':>6} {'payout':>10} {'spent':>9} {'avg_dup':>7}")
    for r in rows:
        print(f"{r['selector']:16s} {r['promoted']:>8} {r['anomalies'] or 0:>5} "
              f"{r['cleared'] or 0:>7} {r['submitted'] or 0:>5} {r['paid'] or 0:>5} "
              f"{r['duplicates'] or 0:>6} {r['payout'] or 0:>10,.0f} {r['spent'] or 0:>9,.0f} "
              f"{(r['avg_dup_risk'] or 0):>7.2f}")
    print("\nAfter ~30 targets these are base rates; after ~60 you can retire selectors "
          "that don't earn. Record misses with equal care.")


def cmd_outcome(args):
    _, _, st = _ctx()
    fields = {}
    for k in ("anomaly_found", "cleared_gate", "submitted", "paid", "duplicate"):
        v = getattr(args, k)
        if v is not None:
            fields[k] = int(v)
    if args.payout is not None:
        fields["payout_usd"] = args.payout
    if args.actual_cost is not None:
        fields["actual_cost_usd"] = args.actual_cost
    if args.notes:
        fields["notes"] = args.notes
    rid = st.record_outcome(args.key, **fields)
    print(f"recorded outcome on instrumentation row {rid}: {fields}")


def cmd_register(args):
    _, _, st = _ctx()
    if args.kind == "rebuttal":
        if args.action == "add":
            rid = st.add_rebuttal(args.shape, args.guard, args.target or "", args.note or "")
            print(f"rebuttal #{rid} recorded")
        elif args.action == "list":
            for r in st.list_rebuttals():
                print(f"  #{r['id']} shape='{r['shape']}' guard='{r['guard']}' target={r['target_key']}")
        elif args.action == "derive":
            from .registers import derive_selectors
            ds = derive_selectors(st)
            if not ds:
                print("no recurring shapes yet (need the same near-miss across >=2 targets)")
            for d in ds:
                print(f"* shape='{d.shape}' guard='{d.guard}' across {d.distinct_targets} targets\n  {d.proposal}")
    elif args.kind == "dormant":
        if args.action == "add":
            rid = st.add_dormant(args.target or "", args.path or "", args.switch or "",
                                 args.precondition or "", args.note or "")
            print(f"dormant path #{rid} recorded")
        elif args.action == "list":
            for d in st.list_dormant():
                print(f"  #{d['id']} target={d['target_key']} path='{d['path']}' "
                      f"switch='{d['switch_param']}' armed={d['armed']}")


def build_parser():
    p = argparse.ArgumentParser(prog="discovery", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("monitor", help="run the standing monitor").set_defaults(func=cmd_monitor)

    pr = sub.add_parser("run", help="run the full pipeline")
    pr.add_argument("--out", default="output")
    pr.add_argument("--max-queue", type=int, default=25)
    pr.set_defaults(func=cmd_run)

    sub.add_parser("queue", help="show current queue").set_defaults(func=cmd_queue)

    pc = sub.add_parser("candidates", help="write the per-candidate contract inventory")
    pc.add_argument("--out", default="output")
    pc.set_defaults(func=cmd_candidates)

    pd = sub.add_parser("dossier", help="print a dossier")
    pd.add_argument("key")
    pd.set_defaults(func=cmd_dossier)

    pg = sub.add_parser("gate", help="run the economic gate on a target")
    pg.add_argument("target")
    pg.set_defaults(func=cmd_gate)

    pv = sub.add_parser("verify", help="pre-promotion mechanical checks on an address")
    pv.add_argument("chain")
    pv.add_argument("address")
    pv.set_defaults(func=cmd_verify)

    ps = sub.add_parser("sweep", help="cold sweep over a candidate list")
    ps.add_argument("--candidates", required=True, help="JSON list of {chain,address}")
    ps.set_defaults(func=cmd_sweep)

    sub.add_parser("stats", help="selector base rates").set_defaults(func=cmd_stats)

    po = sub.add_parser("outcome", help="backfill a downstream outcome")
    po.add_argument("key")
    po.add_argument("--anomaly-found", dest="anomaly_found", type=int, choices=[0, 1])
    po.add_argument("--cleared-gate", dest="cleared_gate", type=int, choices=[0, 1])
    po.add_argument("--submitted", type=int, choices=[0, 1])
    po.add_argument("--paid", type=int, nargs="?", const=1)
    po.add_argument("--duplicate", type=int, choices=[0, 1])
    po.add_argument("--payout", type=float)
    po.add_argument("--actual-cost", dest="actual_cost", type=float)
    po.add_argument("--notes")
    po.set_defaults(func=cmd_outcome)

    preg = sub.add_parser("register", help="feedback registers")
    preg.add_argument("kind", choices=["rebuttal", "dormant"])
    preg.add_argument("action", choices=["add", "list", "derive"])
    preg.add_argument("--shape"); preg.add_argument("--guard")
    preg.add_argument("--target"); preg.add_argument("--note")
    preg.add_argument("--path"); preg.add_argument("--switch")
    preg.add_argument("--precondition")
    preg.set_defaults(func=cmd_register)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
