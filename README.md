# dl4 — audit target selection (discovery stage)

The **upstream half of a two-stage smart-contract audit pipeline.** This stage does
not look for bugs. It decides *what gets audited*: it selects addresses where a bug,
if it exists, would be worth finding and would still be unclaimed when found. Its
output is a **ranked queue with a dossier per entry**; downstream, each promoted
target receives an expensive full audit, so the quality of this queue sets the
ceiling on everything the audit can earn.

Everything here is **strictly read-only** — query state, read code, read events and
history. No transaction is ever sent; no state-changing function is called against
live state. The read-only client enforces this as a hard invariant (see below).

## The question it answers

For any candidate, the expected value of auditing it is roughly:

```
EV ≈ P(a live, unfound bug exists) × P(the audit finds it) × P(nobody reports it first) × payout
```

The downstream audit moves only the second term. This stage moves the first, the
third, and — through program selection — the fourth. Every selector and filter is
framed as a claim about one of those terms; the ranker computes the EV explicitly.

## Read-only guarantee

`discovery/client.py` only ever issues methods on an explicit allowlist
(`eth_call`, `eth_getCode`, `eth_getStorageAt`, `eth_getBalance`, `eth_getLogs`,
verified-source and balance reads). Any attempt to route a state-changing method
(`eth_sendTransaction`, `eth_sendRawTransaction`, …) raises `ReadOnlyViolation`
before a byte leaves the process. `eth_call` is permitted because it is an EVM
*simulation* that cannot mutate live state. All execution belongs downstream, on a
fork.

## Setup

```bash
pip install -r requirements.txt          # only dependency: requests
export ETHERSCAN_API_KEY=...              # Etherscan V2 (multichain) key
export BLOCKSCOUT_API_KEY=...             # optional; Blockscout fallback
```

Keys are read from the environment and **never written to any file, cache, log, or
commit** (the cache key strips the api key; `.gitignore` blocks state/secrets).

## Quickstart

```bash
python -m discovery.cli monitor          # standing monitor: snapshot + diff the watchlist
python -m discovery.cli run              # full pipeline -> ranked queue + dossiers in output/
python -m discovery.cli queue            # show the current queue
python -m discovery.cli candidates       # write output/candidates.{md,json}: every candidate + ALL its contracts
python -m discovery.cli dossier <key>    # print one dossier (target_key or address)
python -m discovery.cli gate <target_id> # run the 4-check economic gate on a target
python -m discovery.cli verify 8453 0x…  # pre-promotion mechanical checks on any address
python -m discovery.cli stats            # selector base rates from the instrumentation log
python -m discovery.cli outcome <key> --paid --payout 42000 --actual-cost 1450
python -m discovery.cli register rebuttal add --shape … --guard … --target …
python -m discovery.cli register rebuttal derive
```

A worked example queue and dossiers (generated live from mainnet/Arbitrum) are in
[`docs/examples/`](docs/examples/).

### Candidate contract inventory

`candidates` writes one clear reference — [`docs/examples/candidates.md`](docs/examples/candidates.md)
— listing **every watchlist candidate with all of its contracts resolved live**:
the entry/proxy, its implementation (with verified name), admin/beacon, and the
protocol's related system contracts walked via view getters. For Aave that means the
Pool, PoolAddressesProvider, PoolConfigurator (+ its implementation), ACLManager,
AaveOracle, AaveProtocolDataProvider, and the ACLAdmin/Executor — each with an
explorer link — alongside the economic-gate numbers, duplicate risk, and status
(promoted / excluded / gate-rejected). Related contracts are declared per target as
`[[target.related_calls]]` in `watchlist.toml` (a getter signature and optional `on`
= which resolved address to call it against), so the walk extends to any protocol.

## The economic gate (applied first, cheapest check first)

A target must clear all four to enter the queue. Each answer is a **number**, not an
adjective (`discovery/economics.py`):

1. **There is a way to get paid** — a live program/competition/paying venue.
2. **The ceiling exceeds your cost** — realistic payout > audit cost. Many small
   programs cap criticals below the cost of finding one.
3. **There is live value now** — balances **summed on-chain at evaluation time**, not
   an aggregator's TVL. (A config `tvl_hint` is used only as a labelled *lead*.)
4. **It is in program scope** — relevant contracts inside the scope document.

## Two modes

* **Standing monitor** (primary, `discovery/monitor.py`) — a narrow, curated
  watchlist run continuously, alerting on **state changes** (an upgrade lands, an
  admin moves, a fresh implementation appears on live money). The windows that pay
  are hours-to-days wide; latency is the third EV term, and a monitor optimizes
  latency. First pass establishes baselines; later passes emit change events.
* **Cold sweep** (secondary, `discovery/sweep.py`) — population-scale passes whose
  output is **watchlist proposals**, not an audit queue. Used to refresh the monitor
  and catch the funded-but-uncovered residue.

## Selectors, in descending order of expected value (`discovery/selectors.py`)

Each is **mechanical** — it computes a signal from on-chain/bytecode facts, it does
not read code and form an impression (that is a downstream audit step).

| # | selector | EV term | what it computes |
|---|----------|---------|------------------|
| 1 | `divergence` | P(bug) | deployed implementation bytecode vs an audited reference (diff located + classified: a value-path change outranks an event change). Falls back to verification status when no reference is available, and says which method it used. |
| 2 | `fork_propagation` | P(bug)+latency | on a new incident, scan candidates for bytecode-similar code **missing the fix**. Incident-fed alerting job — the window is hours. |
| 3 | `freshness` | latency | watch proxy implementation slots / codehashes; a fresh upgrade is an unreviewed value path on live money, inside the pre-coverage window. |
| 4 | `acknowledged` | P(bug) | documented valid-but-unfixed findings; hot when the deployment has **drifted since acknowledgement** (re-severity). |
| 5 | `unaudited_value` | P(bug) | value above the floor with no published audit. |
| 6 | `config_drift` | P(bug) | implementation bytecode / admin / params differing across a system's deployments — something source review cannot see by construction. |

## Hard exclusions (`discovery/exclusions.py`)

* **Byte-identical to a known-good template** — canonical-codehash match against a set
  built live from reference deployments (V2 pair, Multicall3, WETH9, …) plus EIP-1167
  minimal-proxy detection. Auditing a known-good clone is spending budget on a solved
  problem.
* **Inside an OPEN competition scope** — you'd compete with hundreds on a fixed pool;
  note it and revisit after close (`config/competitions.toml`).

## Duplicate-risk pricing (`discovery/duplicate.py`)

The third EV term, made explicit. Estimated from published-audit count/recency,
whether a competition ran, visible bounty engagement, fork-of-reviewed status, and
how long the current bytecode has sat unchanged (more time → more eyes). Score in
`[0,1]`; **a high-value target with high duplicate risk ranks below a modest one
nobody is watching.** In the shipped example, Aave-on-Arbitrum outranks the far
larger mainnet Aave and Lido precisely because it fired a selector *and* carries
lower duplicate risk.

## Ranking (`discovery/ranking.py`)

`EV_usd = P(bug) × P(nobody-first) × realistic_ceiling`, where `P(bug)` is driven by
the strongest selector that fired. A hard-firing mechanical selector (an unreviewed
delta in a value path) therefore outranks a $20B pool with no anomaly signal. Cost is
reported so the queue is worked by EV; net EV gates promotion and the queue is capped
short (a stage that promotes forty targets a week has deferred the decision, not made
it).

## Instrument from the first run (`discovery/store.py`)

Every promotion is logged with its selector, duplicate-risk, and cost estimate; the
`outcome` command backfills the downstream truth (actual cost, anomaly found, cleared
the gate, submitted, paid, duplicate). `stats` turns that into per-selector base
rates — after ~30 targets you have base rates, after ~60 you can retire the selectors
that are ceremony. Misses are recorded with equal care.

## The two feedback loops (`discovery/registers.py`)

The only parts that compound in a way competitors can't copy, because they're derived
from data only you hold:

* **Rebuttal register** — near-misses that keep dying to one specific guard. When the
  same shape recurs across unrelated targets, `register rebuttal derive` surfaces it
  as a candidate new selector (an unnamed vulnerability class).
* **Dormant-path register** — live code behind a switch. When the monitor sees the
  switch flip, that's a promotion trigger with a pre-written audit attached.

## Configuration (`config/*.toml`, human-editable, zero-dep via `tomllib`)

| file | purpose |
|------|---------|
| `chains.toml` | chain registry + data-source routing (Etherscan V2 vs Blockscout) |
| `watchlist.toml` | the standing monitor's curated targets (the primary instrument) |
| `programs.toml` | bounty-program registry (the economic-gate numbers) — `as_of`/`verified` stamped |
| `policy.toml` | cost model, gate thresholds, duplicate weights |
| `prices.toml` | operator-maintained USD prices (a lead, re-read downstream) |
| `known_good.toml` | known-good template references for the exclusion set |
| `incidents.toml` | incident feed for `fork_propagation` (alerting job) |
| `acknowledged.toml` | acknowledged-but-unfixed findings register |
| `competitions.toml` | open-competition calendar for the exclusion |

Program figures are **operator-maintained leads**, never ground truth: each carries
`as_of` and `verified`, the gate flags stale entries and downgrades their scope to
"unconfirmed," and live value is always summed rather than trusted from config.

## Data sources

One Etherscan V2 key covers many chains from a single endpoint (JSON-RPC proxy,
verified source, balances, logs). Where a chain is behind a paid Etherscan plan
(e.g. Base, Optimism on the free tier), the client falls back to that chain's
**Blockscout** instance (bytecode, source, auto-resolved proxies, balances) so
coverage degrades gracefully instead of failing. Public RPCs are best-effort only.

## Testing

```bash
python -m tests.run_all      # dependency-free runner
pytest tests/                # also works if pytest is installed
```

31 offline tests cover keccak vectors, bytecode canonicalization/similarity/diff
classification, proxy-slot resolution, the store, the economic gate, duplicate
pricing, the EV-discrimination rule, and the exclusions.

## What is mechanical vs. operator-fed vs. downstream

* **Mechanical & live here:** proxy resolution, bytecode canonicalization/similarity/
  diff, config-drift, freshness, known-good exclusion, balance summing, the gate math,
  duplicate scoring, EV ranking, instrumentation.
* **Operator/alert-fed (config):** program numbers, incident feed, competition
  calendar, acknowledged findings, prices. Structured so an alerting job or human keeps
  them fresh; the code prices and flags them, never trusts them blindly.
* **Downstream (not here):** actually finding the bug, on a fork. This stage only makes
  the audit's pre-flight cheap by handing it a premise that holds.

See [`docs/DESIGN.md`](docs/DESIGN.md) for the full spec-to-implementation mapping and
the honest limitations (e.g. `divergence` without a local `solc`).
