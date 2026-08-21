# dl4 design — spec to implementation

This document maps the target-selection brief onto the code, and states the honest
limitations so the downstream audit's pre-flight is never surprised.

## Module map

```
discovery/
  crypto.py       pure-Python Keccak-256 (selectors, event topics, EIP-1967 slots)
  config.py       TOML loaders + typed registries (chains, programs, watchlist, policy)
  client.py       ReadOnlyClient: Etherscan V2 + Blockscout routing, allowlist, cache
  proxies.py      proxy resolution across EIP-1167/1967/1822/beacon/zeppelinos/Blockscout
  bytecode.py     canonicalization (metadata strip), codehash, similarity, diff, templates
  store.py        SQLite: snapshots, events, queue, instrumentation, registers, KG cache
  economics.py    the four-check economic gate (numbers, not adjectives)
  duplicate.py    duplicate-risk pricing (the third EV term)
  exclusions.py   hard exclusions (known-good templates, open competitions)
  selectors.py    the six selectors, in descending EV order
  ranking.py      EV = P(bug) × P(nobody-first) × ceiling ; net EV gates promotion
  dossier.py      the downstream handoff artifact (markdown + JSON)
  monitor.py      the standing monitor (snapshot + diff) — the primary instrument
  sweep.py        the cold sweep (watchlist proposals, not an audit queue)
  registers.py    the rebuttal + dormant-path feedback loops
  pipeline.py     orchestration (gate → selectors → exclude → price → confirm → rank)
  cli.py          command-line interface
```

## Data-source routing (measured, not assumed)

One Etherscan V2 key serves many chains from `https://api.etherscan.io/v2/api` keyed
by `chainid`. On the key used to build this, the **free plan** returned data for
chains **1, 100, 137, 42161, 59144, 5000, 81457** and refused **10, 56, 8453, 43114**
with "upgrade your plan". `chains.toml` records this per chain (`etherscan_v2`), and
the client falls back to that chain's **Blockscout** instance where Etherscan is
gated.

Blockscout specifics that shaped the client:
* Newer Blockscout dropped the Etherscan-compatible `proxy` module, but REST v2
  (`/api/v2/smart-contracts/{addr}`) returns `deployed_bytecode`, verified source,
  and **auto-resolved proxy implementations** (`proxy_type`, `implementations`), and
  the compat `account` module still returns balances. These are un-throttled GETs.
* The Blockscout JSON-RPC endpoint (`/api/eth-rpc`) is aggressively rate-limited
  (HTTP 429) and the pro key is not honored there, so the client prefers REST v2 for
  bytecode/source/proxy and compat `account` for balances on Blockscout chains, and
  treats raw storage-slot reads there as best-effort. Etherscan chains use storage
  slots directly.

## Read-only enforcement

`ALLOWED_RPC_METHODS` / `ALLOWED_ES_ACTIONS` in `client.py` are the whole safety
story: routing helpers check the method/action against the allowlist and raise
`ReadOnlyViolation` otherwise. There is no code path that constructs a signed
transaction. `eth_call` is allowed as a simulation (it cannot persist state).

## The economic gate

`economics.evaluate()` returns a `GateResult` with the four numbers and an ordered
list of checks, short-circuiting at the first failure (cheapest first: venue →
ceiling → value → scope). Live value is summed by `sum_live_value()` from declared
`value_calls`:
* `native` — `eth_getBalance`;
* `erc20` — `balanceOf(holder)` via `eth_call`;
* `view_uint` — a 0-arg view (e.g. `getTotalPooledEther()`, `totalAssets()`).

USD conversion uses `prices.toml` (a stamped lead). When no summable source is
declared, the gate falls back to the config `tvl_hint` **explicitly labelled as a
lead, not summed** — mirroring the brief's "a TVL figure from an aggregator is a
lead, not a number."

## Selectors — mechanism and honest limitation

1. **divergence.** The brief's strongest signal is "compile the audited commit and
   diff its runtime bytecode against what's deployed." That needs `solc`/`foundry`,
   which is **not assumed present**. So this implements the two fallbacks the brief
   itself allows and *says which it used*: (A) diff the deployed implementation
   against a supplied **reference** bytecode — the pre-upgrade implementation, which
   *was* the audited code, captured by the monitor at upgrade time — classifying the
   delta (a value-path change outranks an event change); (B) when no reference is
   available, report **verification status** as a weak proxy (an unverified
   implementation is code reviewed by nobody visibly). A reproducible-build mode is
   the natural extension when a compiler is available.
2. **fork_propagation.** Fully implemented and incident-driven: for each entry in
   `incidents.toml` it fetches the vulnerable reference bytecode, measures structural
   similarity (`bytecode.similarity`, opcode-stream, PUSH-immediates removed) against
   each candidate, and flags similar candidates whose bytecode **lacks every declared
   fix selector**. Meant to run as an alerting job; the seed feed is empty (schema
   only) because a live incident is time-sensitive external data.
3. **freshness.** The monitor snapshots each target's implementation address, canonical
   codehash, and admin, and diffs against the last pass. A change emits an event that
   the pipeline turns into a freshness signal (strength 0.8) inside the configured
   window. First pass is a baseline (no false positives).
4. **acknowledged.** Reads `acknowledged.toml`; a finding is "hot" when the target's
   current canonical codehash differs from the `acknowledged_codehash` (the deployment
   drifted since acknowledgement → re-check severity).
5. **unaudited_value.** Fires when a gate-passing target has live value but zero audit
   entries in its prior art.
6. **config_drift.** For a `group` of instances across chains, compares implementation
   canonical codehashes and admins. With a strict majority it flags the outliers; on a
   tie (no canonical baseline) it flags every variant. Live-verified: Multicall3 is
   byte-identical across chains (no drift); the Aave V3 Pool implementation genuinely
   differs between mainnet and Arbitrum (drift flagged).

## Bytecode canonicalization

`bytecode.canonical()` strips the trailing Solidity CBOR metadata (validated by the
`0xa1..0xbf` map marker and the 2-byte length) so builds that differ only in a source
hash compare equal. Similarity runs over the **opcode stream with PUSH immediates
removed**, so embedded constants/addresses don't swamp structural comparison; `diff()`
locates changed regions and counts value opcodes (CALL/DELEGATECALL/SSTORE/…) vs LOG
opcodes to weight a value-path change above an event-signature change. Immutable-blanking
is not yet done (it needs the immutable-references map from compiler output); noted as a
known gap that can slightly depress similarity for contracts using immutables.

## Ranking and promotion

`ranking.expected_value()` computes `P(bug) = min(0.9, 0.05 + 0.6 · max_selector_strength)`,
`P(nobody-first) = 1 − duplicate_score`, `EV = P(bug) · P(nobody-first) · realistic_ceiling`,
and `net = EV − cost`. The pipeline promotes only positive-net-EV targets (or any with a
selector firing), ranks by net EV, and caps the queue (`--max-queue`, default 25) — the
brief's "keep the queue short."

## Instrumentation schema

`instrumentation` rows: `selector, dup_risk, cost_est_usd, ev_usd` at promotion; then
`actual_cost_usd, anomaly_found, cleared_gate, submitted, paid, duplicate, payout_usd`
backfilled by `outcome`. `selector_stats()` aggregates per selector. This is the base-rate
engine the brief asks to run "two competing hypotheses" through — measured on your targets
with your audit prompt.

## Extending

* **Add a monitored target:** a `[[target]]` block in `watchlist.toml` (address, chain,
  `program`, `selectors`, a one-line `value_model`, and either `value_calls` or a
  `tvl_hint`).
* **Add a program:** a `[[program]]` in `programs.toml` with `venue`, `max_bounty_usd`,
  `severity_floor`, `as_of`, and optional explicit `scope` addresses per chain.
* **Wire an incident:** a `[[incident]]` in `incidents.toml` with the vulnerable
  reference, `fix_selectors`, and candidates — then `run` alerts on unfixed forks.

## Known limitations (stated so the pre-flight isn't surprised)

* `divergence` is reference/verification-based, not reproducible-build-based, until a
  compiler is wired in.
* Live-value summing is exact only where a `value_call` is declared; indirect value
  (e.g. Aave's per-reserve holdings) is carried as a labelled lead for the audit to
  confirm.
* Blockscout storage-slot reads are throttled; role/param drift on Blockscout-only
  chains degrades to bytecode/admin comparison.
* Program figures, incidents, competitions, acknowledged findings, and prices are
  operator/alert-fed; the code flags staleness but cannot invent freshness.
