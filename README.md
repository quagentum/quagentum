# Quagentum (QGTM)

Quagentum is a proof-of-work coin whose own chain accepts only post-quantum signatures (see the
limits in `SECURITY.md`). It runs on its own chain, is mined on ordinary CPUs, and is meant for
AI agents that pay each other for work.

**Status: pre-launch.** There is no main network yet. Coins on the test networks have no value and
will not carry over. Nothing in this repository is an offer to sell anything.

## What is in this repository

| Folder | What it is |
|---|---|
| `node/` | The node: Bitcoin Core v31.3 with the Quagentum changes applied |
| `patches/` | The same changes as one patch per commit, for review against upstream v31.3 |
| `miner/` | The CPU miner (RandomX) and the guard that keeps it off machines where mining is not allowed |
| `agent/` | `coin-agent`: runs a node, a wallet and the miner for an AI agent, with the owner's consent |
| `sdk/` | Small client libraries (Node.js, Python) |
| `explorer/`, `pool/`, `faucet/` | Block explorer, mining pool and test-network faucet |
| `docker/`, `tools/` | Build images (release images pinned) and build, release and reproducibility scripts |
| `tests/` | Integration tests against real nodes (run offline in containers) |
| `docs/` | Design, networks, consensus changes, reproducible builds, wallet restore |

## Design in one table

| | |
|---|---|
| Proof of work | RandomX (CPU) |
| Signatures | Outputs are P2MR only (witness version 2, 32-byte Merkle root of spending keys). Every spend carries a post-quantum signature: ML-DSA-44 normally, SLH-DSA as each address's backup key |
| Blocks | every 120 seconds, difficulty by ASERT (half-life 2 hours) |
| Supply | fixed maximum; `getsupplyinfo` reports issued and remaining supply |
| Changes from Bitcoin Core | listed in `docs/CONSENSUS-CHANGES.md` |

## Build

Compiling runs inside containers without network access. The build images are made from `docker/`
on first use (`docker/Dockerfile.<name>` → image `quagentum-<name>:<version>`); making an image is the
one step that downloads packages.

- **Release images** (Linux, Windows, macOS) are pinned: base image by digest, packages from a fixed
  Ubuntu snapshot date (apt checks each one against the signed archive index), and the resulting
  package versions listed in `docker/*-toolchain.lock` — a build stops if the image differs from it. Two builds of the same commit give the same bytes.
- **Development and test images** (`Dockerfile.build`, `Dockerfile.run` and others) follow the current
  Ubuntu packages. They are for working on the code, not for making releases.

```sh
tools/build.sh            # node for development (build-q/bin)
tools/build_release.sh    # release binaries with the pinned toolchain
tools/repro_check.sh against quagentum-VERSION.buildinfo   # rebuild and compare with a published release (use its file name)
UPSTREAM=path/to/bitcoin LAB_SRC=node tools/check_patches.sh   # a Bitcoin Core clone; v31.3 + patches/ = node/
```

See `docs/REPRODUCIBLE.md` for what is pinned and how to verify a release byte for byte.

To check that a release is official (signed by the release key whose fingerprint `https://quagentum.com/status.json` lists):

```sh
tools/verify_release.sh DIR release-key.asc FINGERPRINT VERIFIED   # DIR: bundles, SHA256SUMS, SHA256SUMS.asc; install from VERIFIED
```

See `docs/RELEASE-SIGNING.md`.

## Tests

```sh
tests/run.sh itest.py     # one integration test in an offline container
tests/unit.sh             # node unit tests
```

## Official channels

Only the places listed in `docs/CHANNELS.md` speak for this project. Releases without our signature are not ours.

## Security

Please report vulnerabilities privately — see `SECURITY.md`. Do not open a public issue for them.

## License

MIT (see `LICENSE`). The node keeps the Bitcoin Core copyright notice (`node/COPYING`).
