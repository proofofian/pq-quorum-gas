# pq-quorum-gas

How many post-quantum signatures fit in one Ethereum transaction?

Multisigs, bridge committees, oracle councils and DAO executors all check a quorum: k valid signatures from a set of n signers, inside one transaction. Published post-quantum benchmarks report the gas of a single verification. This repository measures the next question up: what a whole k-of-n check costs under the Osaka rules, where every transaction is capped at 2^24 = 16,777,216 gas (EIP-7825) and calldata-heavy transactions pay a floor price (EIP-7623).

Everything runs on a local Anvil chain. No testnet, faucet or real funds are involved.

## Findings

1. **With Falcon on ZKNOX's main branch, 12 signers is the most one transaction holds.** Measured on chain: 12 signatures used 16,259,039 gas; 13 needed 17,626,998 and the chain refused it. A 13-of-19 quorum, the shape of Wormhole's guardian set, cannot be checked in one transaction.
2. **The same 13-signature check with ECDSA costs 137,556 gas.** Falcon on the main branch is 128 times that.
3. **Optimised Solidity verifiers bring a 13-signature quorum back under the cap, but not far under.** Projected from published verification costs: Falcon-512 on ZKNOX's fastest branch fits 34 signers per transaction, ETHDilithium 27, ML-DSA-44 exactly 13, ML-DSA-65 10 and ML-DSA-87 6.
4. **With precompiles, calldata sets the price instead of computation.** Every proposed precompile pays the EIP-7623 floor for a 13-signature quorum. The Falcon precompile (EIP-8052) brings the check to 2.8 times ECDSA. ML-DSA-44 under EIP-8051 is still 87 times ECDSA, because it carries a 20,512-byte expanded key per signer. That is worse than optimised Solidity Falcon without any precompile. Under EIP-8355, which takes the standard 1,312-byte key, the figure is 14 times.
5. **The quorum contract's own overhead is negligible.** The loop, index check, key lookup and external call add 3,684 gas per signer, about 0.3% of one Falcon verification.

![Transaction gas against quorum size](docs/quorum_gas.png)

Solid lines are measured, dashed are projected from published verifier costs, dotted are projected from proposed precompiles. The Falcon-1024 and EIP-8051 lines overlap because their costs are within 0.4% of each other.

## Results for a 13-signature quorum

| Scheme | Basis | Verify gas | Gas for 13 | x ECDSA | Floor binds | Max per tx |
|---|---|---:|---:|---:|:---:|---:|
| ECDSA secp256k1 (ecrecover) | measured | 3,000 | 137,525 | 1.0 | no | 2,028 |
| ETHFALCON-512, ZKNOX main | measured | 1,333,506 | 17,611,226 | 128.1 | no | 12 |
| Falcon-512 NIST, ZKNOX main | published | 3,770,636 | 49,327,300 | 358.7 | no | 4 |
| Falcon-512 NIST, ZKNOX falcon8 | published | 447,047 | 6,391,875 | 46.5 | no | 34 |
| Falcon-1024 NIST, ZKNOX | published | 845,839 | 12,008,811 | 87.3 | no | 18 |
| ML-DSA-44, ZKNOX packed | published | 933,224 | 16,242,716 | 118.1 | no | 13 |
| ETHDilithium, ZKNOX packed | published | 568,851 | 7,986,143 | 58.1 | no | 27 |
| ML-DSA-65, ZKNOX packed | published | 1,113,813 | 21,563,005 | 156.8 | no | 10 |
| ML-DSA-87, ZKNOX packed | published | 1,520,873 | 32,006,269 | 232.7 | no | 6 |
| Falcon-512 precompile (EIP-8052) | proposed | 3,000 | 388,029 | 2.8 | yes | 598 |
| ML-DSA-44 precompile (EIP-8051) | proposed | 4,500 | 11,966,349 | 87.0 | yes | 18 |
| ML-DSA-44 precompile (EIP-8355) | proposed | 6,506 | 1,982,349 | 14.4 | yes | 111 |

"Gas for 13" is model output for every row, so the two measured rows read slightly differently from the raw receipts above. Sources for every published and proposed figure are in [pqgas/schemes.json](pqgas/schemes.json).

## How it works

```mermaid
flowchart LR
  A[compile.mjs<br/>solc 0.8.25] --> B[Anvil, Osaka rules<br/>tx cap on]
  B --> C[measure.py<br/>real quorum transactions]
  C --> D[results/measured.json]
  D --> E[pqgas model<br/>calibrated on measurements]
  F[schemes.json<br/>published and proposed costs] --> E
  E --> G[table and chart]
```

1. **Contracts.** [src/Quorum.sol](src/Quorum.sol) holds two quorum checkers that differ only in the signature scheme. `EcdsaQuorum` uses `ecrecover`. `Erc7913Quorum` calls any ERC-7913 verifier, here ZKNOX's ETHFALCON. Both store the signer set on chain, require strictly increasing signer indices so no signer counts twice, and consume a nonce on success.
2. **Measurement.** [bench/measure.py](bench/measure.py) starts Anvil with the Osaka hardfork and the transaction cap switched on, then confirms the chain rejects a transaction above the cap. It deploys the pinned verifier (ZKNoxHQ/ETHFALCON at commit 5d60fa1, built with that repository's main-branch compiler settings) and sends one real transaction per quorum size. ECDSA keys are throwaway keys derived from fixed strings. Falcon uses ZKNOX's own test vector 0, and each signer slot holds a separate key pointer, so every verification reads a cold key as distinct keys would.
3. **Model.** [pqgas/model.py](pqgas/model.py) prices a transaction as 21,000 + max(4 T + X, 10 T), where T counts calldata tokens and X is execution. Execution and tokens are each fitted as a straight line in k from the measured rows. The fit reproduces all 22 measured transactions to within 0.05%, and it predicts the on-chain cutoff at 12 Falcon signers exactly. Other schemes are priced by replacing the verification cost and signature size with their published or proposed values.

## Run it

Needs Python 3.10+, Node 18+, and Foundry (for `anvil` and `cast`).

```
git clone --recurse-submodules https://github.com/proofofian/pq-quorum-gas
cd pq-quorum-gas
cd bench && npm install && cd ..
node bench/compile.mjs
python bench/measure.py              # about a minute; rewrites results/measured.json
python -m pqgas --json results/projections.json --plot docs/quorum_gas.png
python -m unittest discover -s tests -t .
```

`python -m pqgas --k 19` prices a different quorum size.

## What a web version could look like

These are concept mockups of a web front end for this benchmark; the repository itself runs from the command line. The gas figures in them come from the calibrated model and the measured transactions, and match `python -m pqgas`.

Calculator: pick a scheme and a quorum size, and see whether the check fits under the transaction cap.

<img src="docs/ui-calculator.png" alt="Concept mockup: calculator showing a 13-signer ETHFALCON quorum at 1.05 times the transaction cap" width="820">

Compare: every scheme at one quorum size, sorted by gas, against the cap.

<img src="docs/ui-compare.png" alt="Concept mockup: twelve schemes compared for a 13-signer quorum, eight fit and four do not" width="820">

On-chain evidence: the measured Falcon transactions, with the 13th signer refused by the chain.

<img src="docs/ui-evidence.png" alt="Concept mockup: bar chart of measured Falcon quorum gas, with 13 and 14 signers over the cap" width="820">

## Limits

- **Projections are only as good as their inputs.** The published rows take each verifier's execution gas from its authors' README, measured on their branches with their compiler settings, and add this repository's measured per-signer overhead. The proposed rows use draft EIP prices that may change.
- **Signature encodings without a measurement are priced as all-nonzero bytes.** That is an upper bound on their calldata. The measured Falcon signature is 1,064 bytes but only 3,614 tokens, since its 14-bit coefficients sit in 16-bit slots.
- **Key placement follows each source.** Some verifiers take the key from calldata and some read it from storage. A design that stores keys differently will shift the calldata and execution columns.
- **Signatures are checked one by one.** Aggregation (as in the Ethereum Foundation's leanMultisig work), STARK-wrapped batches and optimistic checking change the picture entirely and are out of scope.
- **Splitting a quorum over several transactions** is possible for the schemes that do not fit, but it needs approvals stored between transactions, which adds storage writes and a window between partial and full approval.

## Related work

- ZKNOX's [ETHFALCON](https://github.com/ZKNoxHQ/ETHFALCON) and [ETHDILITHIUM](https://github.com/ZKNoxHQ/ETHDILITHIUM) are the verifiers measured and cited here. Both are MIT licensed and marked by their authors as unaudited and not for production.
- The Ethereum Foundation's post-quantum hub is [pq.ethereum.org](https://pq.ethereum.org/).
- arXiv:2611.08108 studies post-quantum signatures and the calldata floor for IoT data on Ethereum. This repository looks at quorum checks under the transaction cap instead.

## Status

A prototype. The contracts are benchmark code only: not audited, not for holding value.

## Author

Ian Staley. MIT License.
