# dl4 candidates — contract inventory

_generated 2026-08-21T11:47:57Z · all contracts resolved live, read-only_

Every watchlist candidate with its full contract set (entry/proxy, implementation, admin, and related system contracts), plus the economic-gate numbers and current status.

## Summary

| candidate | chain | status | entry | implementation | program | live value |
|-----------|-------|--------|-------|----------------|---------|-----------|
| Lido stETH (`lido-steth-eth`) | ethereum (1) | PROMOTED (queue #3) | `0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84` | `0x028271e30a695c0527a0c50ca30603fed004cdb0` | immunefi | $40,275,015,492 |
| Aave V3 Pool (`aave-v3-pool-eth`) | ethereum (1) | PROMOTED (queue #2) | `0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2` | `0x728a138a4823392c2efa55e028d434f526fe03cf` | immunefi | $20,000,000,000 (lead) |
| Aave V3 Pool (`aave-v3-pool-arb`) | arbitrum (42161) | PROMOTED (queue #1) | `0x794a61358D6845594F94dc1DB02A252b5b4814aD` | `0xf05fd3cc911b4c5e36e53c00354f645e22922c9a` | immunefi | $800,000,000 (lead) |
| Multicall3 (`multicall3-eth`) | ethereum (1) | EXCLUDED | `0xcA11bde05977b3631167028862bE2a173976CA11` | `—` | none | $0 |
| Multicall3 (`multicall3-arb`) | arbitrum (42161) | EXCLUDED | `0xcA11bde05977b3631167028862bE2a173976CA11` | `—` | none | $0 |
| WETH9 (`weth9-eth`) | ethereum (1) | EXCLUDED | `0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2` | `—` | none | $0 |

---

## Lido stETH — `lido-steth-eth`  ·  ethereum (chain 1)

- **Status**: PROMOTED (queue #3)
- **Kind / group**: proxy / lido-steth
- **Program**: immunefi (`lido`) https://immunefi.com/bug-bounty/lido/ · ceiling realistic $300,000 (max $2,000,000, floor low) · cost $1,500
- **Live value**: $40,275,015,492 (summed on-chain) · scope in_scope
    - view_uint: 9589289.402962064 ETH = $40,275,015,492 [`0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84.getTotalPooledEther()`]
- **Duplicate risk**: MODERATE duplicate risk (0.45): some coverage; a finding may be contested but is not crowded.
- **Selectors (configured)**: freshness, divergence, config_drift
- **Value model** (hypothesis): Rebasing LST. Backing = total pooled ether the protocol controls (buffered + staked). Share price = pooledEther / totalShares; holder value tracks it.

### Contracts

| role | address | name | verified | proxy → impl | explorer |
|------|---------|------|----------|--------------|----------|
| entry/proxy | `0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84` | AppProxyUpgradeable | yes | blockscout:auto → `0x028271e30a695c0527a0c50ca30603fed004cdb0` (Lido) | [explorer](https://etherscan.io/address/0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84) |
| implementation | `0x028271e30a695c0527a0c50ca30603fed004cdb0` | Lido | yes | (impl) | [explorer](https://etherscan.io/address/0x028271e30a695c0527a0c50ca30603fed004cdb0) |

### Prior art
- [audit] Lido audits register (OpenZeppelin, ChainSecurity, MixBytes, Statemind, Sigma Prime, ...) https://github.com/lidofinance/audits
- [audit] Lido formal verification (Certora) https://github.com/lidofinance/audits
- [audit] Lido V2 upgrade audits https://github.com/lidofinance/audits

---

## Aave V3 Pool — `aave-v3-pool-eth`  ·  ethereum (chain 1)

- **Status**: PROMOTED (queue #2)
- **Kind / group**: proxy / aave-v3-pool
- **Program**: immunefi (`aave-v3`) https://immunefi.com/bug-bounty/aavev3/ · ceiling realistic $150,000 (max $1,000,000, floor low) · cost $1,500
- **Live value**: $20,000,000,000 (LEAD — not summed) · scope in_scope
    - tvl_hint:   = $20,000,000,000 [`defillama:aave-v3 (lead only)`]
- **Duplicate risk**: MODERATE duplicate risk (0.45): some coverage; a finding may be contested but is not crowded.
- **Selectors (configured)**: freshness, divergence, config_drift
- **Value model** (hypothesis): Upgradeable lending pool behind a TransparentProxy. Value is indirect (held in per-reserve aTokens/underlying), so TVL is a lead, not a summable pool balance; confirm reserves downstream.

### Contracts

| role | address | name | verified | proxy → impl | explorer |
|------|---------|------|----------|--------------|----------|
| entry/proxy | `0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2` | InitializableImmutableAdminUpgradeabilityProxy | yes | eip1967 → `0x728a138a4823392c2efa55e028d434f526fe03cf` (PoolInstance) | [explorer](https://etherscan.io/address/0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2) |
| implementation | `0x728a138a4823392c2efa55e028d434f526fe03cf` | PoolInstance | yes | (impl) | [explorer](https://etherscan.io/address/0x728a138a4823392c2efa55e028d434f526fe03cf) |
| PoolAddressesProvider | `0x2f39d218133afab8f2b819b1066c7e434ad94e9e` | PoolAddressesProvider | yes |  | [explorer](https://etherscan.io/address/0x2f39d218133afab8f2b819b1066c7e434ad94e9e) |
| PoolConfigurator | `0x64b761d848206f447fe2dd461b0c635ec39ebb27` | InitializableImmutableAdminUpgradeabilityProxy | yes | eip1967 → `0xff42ce30054dce7dc7c1282a9a497aa58eabce99` (PoolConfiguratorInstance) | [explorer](https://etherscan.io/address/0x64b761d848206f447fe2dd461b0c635ec39ebb27) |
| PoolConfigurator implementation | `0xff42ce30054dce7dc7c1282a9a497aa58eabce99` | PoolConfiguratorInstance | yes |  | [explorer](https://etherscan.io/address/0xff42ce30054dce7dc7c1282a9a497aa58eabce99) |
| ACLManager | `0xc2aacf6553d20d1e9d78e365aaba8032af9c85b0` | ACLManager | yes |  | [explorer](https://etherscan.io/address/0xc2aacf6553d20d1e9d78e365aaba8032af9c85b0) |
| PriceOracle | `0x54586be62e3c3580375ae3723c145253060ca0c2` | AaveOracle | yes |  | [explorer](https://etherscan.io/address/0x54586be62e3c3580375ae3723c145253060ca0c2) |
| PoolDataProvider | `0x0a16f2fcc0d44fae41cc54e079281d84a363becd` | AaveProtocolDataProvider | yes |  | [explorer](https://etherscan.io/address/0x0a16f2fcc0d44fae41cc54e079281d84a363becd) |
| ACLAdmin | `0x5300a1a15135ea4dc7ad5a167152c01efc9b192a` | Executor | yes |  | [explorer](https://etherscan.io/address/0x5300a1a15135ea4dc7ad5a167152c01efc9b192a) |

### Prior art
- [audit] Aave V3 audits (SigmaPrime, ABDK, OpenZeppelin, PeckShield, Trail of Bits) https://github.com/aave/aave-v3-core/tree/master/audits
- [audit] Aave V3 formal verification (Certora) https://github.com/aave/aave-v3-core/tree/master/certora
- [audit] Aave V3.1 / V3.2 update audits https://github.com/bgd-labs/aave-v3-origin

---

## Aave V3 Pool — `aave-v3-pool-arb`  ·  arbitrum (chain 42161)

- **Status**: PROMOTED (queue #1)
- **Kind / group**: proxy / aave-v3-pool
- **Program**: immunefi (`aave-v3`) https://immunefi.com/bug-bounty/aavev3/ · ceiling realistic $150,000 (max $1,000,000, floor low) · cost $1,500
- **Live value**: $800,000,000 (LEAD — not summed) · scope in_scope
    - tvl_hint:   = $800,000,000 [`defillama:aave-v3 arbitrum (lead only)`]
- **Duplicate risk**: LOW duplicate risk (0.15): few eyes here --- a correct finding is likely still unclaimed.
- **Selectors (configured)**: freshness, config_drift
- **Value model** (hypothesis): Same Aave V3 Pool implementation on Arbitrum; compare impl bytecode + admin/params against the mainnet instance (config-drift).

### Contracts

| role | address | name | verified | proxy → impl | explorer |
|------|---------|------|----------|--------------|----------|
| entry/proxy | `0x794a61358D6845594F94dc1DB02A252b5b4814aD` | InitializableImmutableAdminUpgradeabilityProxy | yes | eip1967 → `0xf05fd3cc911b4c5e36e53c00354f645e22922c9a` (L2PoolInstance) | [explorer](https://arbiscan.io/address/0x794a61358D6845594F94dc1DB02A252b5b4814aD) |
| implementation | `0xf05fd3cc911b4c5e36e53c00354f645e22922c9a` | L2PoolInstance | yes | (impl) | [explorer](https://arbiscan.io/address/0xf05fd3cc911b4c5e36e53c00354f645e22922c9a) |
| PoolAddressesProvider | `0xa97684ead0e402dc232d5a977953df7ecbab3cdb` | PoolAddressesProvider | yes |  | [explorer](https://arbiscan.io/address/0xa97684ead0e402dc232d5a977953df7ecbab3cdb) |
| PoolConfigurator | `0x8145edddf43f50276641b55bd3ad95944510021e` | InitializableImmutableAdminUpgradeabilityProxy | yes | eip1967 → `0xff42ce30054dce7dc7c1282a9a497aa58eabce99` (PoolConfiguratorInstance) | [explorer](https://arbiscan.io/address/0x8145edddf43f50276641b55bd3ad95944510021e) |
| PoolConfigurator implementation | `0xff42ce30054dce7dc7c1282a9a497aa58eabce99` | PoolConfiguratorInstance | yes |  | [explorer](https://arbiscan.io/address/0xff42ce30054dce7dc7c1282a9a497aa58eabce99) |
| ACLManager | `0xa72636cbcaa8f5ff95b2cc47f3cdee83f3294a0b` | ACLManager | yes |  | [explorer](https://arbiscan.io/address/0xa72636cbcaa8f5ff95b2cc47f3cdee83f3294a0b) |
| PriceOracle | `0xb56c2f0b653b2e0b10c9b928c8580ac5df02c7c7` | AaveOracle | yes |  | [explorer](https://arbiscan.io/address/0xb56c2f0b653b2e0b10c9b928c8580ac5df02c7c7) |
| PoolDataProvider | `0x243aa95cac2a25651eda86e80bee66114413c43b` | AaveProtocolDataProvider | yes |  | [explorer](https://arbiscan.io/address/0x243aa95cac2a25651eda86e80bee66114413c43b) |
| ACLAdmin | `0xff1137243698caa18ee364cc966cf0e02a4e6327` | Executor | yes |  | [explorer](https://arbiscan.io/address/0xff1137243698caa18ee364cc966cf0e02a4e6327) |

### Prior art
- [audit] Aave V3 audits (shared codebase) https://github.com/aave/aave-v3-core/tree/master/audits

---

## Multicall3 — `multicall3-eth`  ·  ethereum (chain 1)

- **Status**: EXCLUDED: byte-identical to known-good template: Multicall3 (deployed identically across chains) (canonical codehash 0x51abac3e901750a3...)
- **Kind / group**: contract / multicall3
- **Program**: none (`none`)  · ceiling realistic $0 (max $0, floor none) · cost $1,500
- **Live value**: $0 (summed on-chain) · scope unconfirmed
- **Duplicate risk**: LOW duplicate risk (0.0): few eyes here --- a correct finding is likely still unclaimed.
- **Selectors (configured)**: config_drift
- **Value model** (hypothesis): Stateless aggregator; holds no value, governs nothing. Present as a config-drift negative control and known-good-template exclusion demonstration.

### Contracts

| role | address | name | verified | proxy → impl | explorer |
|------|---------|------|----------|--------------|----------|
| entry | `0xcA11bde05977b3631167028862bE2a173976CA11` | Multicall3 | yes |  | [explorer](https://etherscan.io/address/0xcA11bde05977b3631167028862bE2a173976CA11) |

---

## Multicall3 — `multicall3-arb`  ·  arbitrum (chain 42161)

- **Status**: EXCLUDED: byte-identical to known-good template: Multicall3 (deployed identically across chains) (canonical codehash 0x51abac3e901750a3...)
- **Kind / group**: contract / multicall3
- **Program**: none (`none`)  · ceiling realistic $0 (max $0, floor none) · cost $1,500
- **Live value**: $0 (summed on-chain) · scope unconfirmed
- **Duplicate risk**: LOW duplicate risk (0.0): few eyes here --- a correct finding is likely still unclaimed.
- **Selectors (configured)**: config_drift
- **Value model** (hypothesis): Multicall3 on Arbitrum --- expected byte-identical to mainnet.

### Contracts

| role | address | name | verified | proxy → impl | explorer |
|------|---------|------|----------|--------------|----------|
| entry | `0xcA11bde05977b3631167028862bE2a173976CA11` | Multicall3 | yes |  | [explorer](https://arbiscan.io/address/0xcA11bde05977b3631167028862bE2a173976CA11) |

---

## WETH9 — `weth9-eth`  ·  ethereum (chain 1)

- **Status**: EXCLUDED: byte-identical to known-good template: WETH9 (canonical wrapped ether) (canonical codehash 0x2ed19494e7def0c0...)
- **Kind / group**: contract / weth9
- **Program**: none (`none`)  · ceiling realistic $0 (max $0, floor none) · cost $1,500
- **Live value**: $0 (summed on-chain) · scope unconfirmed
- **Duplicate risk**: LOW duplicate risk (0.0): few eyes here --- a correct finding is likely still unclaimed.
- **Selectors (configured)**: divergence
- **Value model** (hypothesis): Canonical wrapped ETH. Contract's own native balance == total wrapped supply (directly summable). Included to exercise exclusion + gate paths.

### Contracts

| role | address | name | verified | proxy → impl | explorer |
|------|---------|------|----------|--------------|----------|
| entry | `0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2` | WETH9 | yes |  | [explorer](https://etherscan.io/address/0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2) |
