# Security Policy — Quagentum (QGTM)

## Status

Quagentum is pre-launch. There is no main network and coins on the test networks have
no value. We still want every vulnerability reported privately, because the main network
will start from the same code.

## Report privately — never in a public issue

Use **GitHub private vulnerability reporting** on this repository
(the «Security» tab → «Report a vulnerability»). It is the only channel; reports sent anywhere
else may not reach us. Never put details of a vulnerability in a public issue.

Messages that claim to be from us are genuine only when they come through the official
channels listed in `docs/CHANNELS.md`.

Please include: affected version or commit, the network (test or main), steps to
reproduce, the impact you expect, and whether you have told anyone else.

Do not test against other people's nodes, wallets or funds. A local regtest node or the
`labreg` test chain is enough to show almost every issue.

## What we promise

| Step | Target |
|---|---|
| Acknowledge your report | within 72 hours |
| First assessment (severity, affected versions) | within 7 days |
| Fix released — critical | as fast as safely possible, target 14 days |
| Fix released — high | target 30 days |
| Fix released — medium / low | next regular release |
| Public disclosure | after a fixed release has been out for at least 14 days, agreed with you |

We will credit you in the release notes unless you ask us not to.
We will not take legal action against good-faith research that follows this policy.

## Severity

| Level | Examples |
|---|---|
| Critical | consensus split or chain halt; creating coins outside the issuance schedule; spending coins without the owner's post-quantum signature; remote code execution in the node |
| High | remote crash of nodes on the network; double spend in the agent exchange or AIC payment path; leaking wallet secrets; bypassing the post-quantum-only spend rule |
| Medium | denial of service needing sustained resources; mempool or relay policy bypass; wrong balances shown to users without loss of funds |
| Low | hardening issues, information leaks without direct impact |

## Rewards

There is no paid bounty before the main network starts. Reports are credited in the release
notes. If a paid program starts later, it will be announced here first, with its amounts.

## In scope

- Node software (our fork of Bitcoin Core with RandomX and post-quantum signatures)
- Post-quantum signature integration (ML-DSA, SLH-DSA) and the P2MR output rules
- The agent miner and agent wallet
- The QGTM ↔ AIC exchange contract and its settlement code
- Release files and their signatures

## Out of scope

- Nothing here limits where you report: a bug in code we took unchanged from Bitcoin Core, RandomX
  or XMRig also comes to us through the channel above. Coordinating with that project is our job.
- Third-party exchanges, pools or wallets we do not run
- Social engineering, physical attacks, spam, and volumetric denial of service

## Known limits we already publish

- The Bitcoin side of the hashlock swap is not quantum-safe; the screen says so.
- There has been no paid external audit yet.
- The SLH-DSA spending path (a backup key in every address; ML-DSA-44 is the normal one) uses the
  slhdsa-c library unmodified. Its authors currently call it work in progress and do not yet recommend
  relying on it in production. Its status will be reviewed again before the main network starts.
