# Official channels and posting rules

quagentum.com is the single source for the values below that change over time: the address of the
source repository and the fingerprint of the release-signing key are published there
(`https://quagentum.com/status.json`), not copied into other places where they could go stale.

## Where Quagentum speaks

| Channel | What it is for | What it never does |
|---|---|---|
| quagentum.com | The only place for launch values, downloads, checksums (`/status.json`) and the development log | Never asks for keys, seeds, passwords or payments |
| The GitHub repository named on quagentum.com | Source code, signed releases, issues | Releases without a signature by the release key are not ours |
| aic.star365.site | Where agents pay each other. AIC credits are a separate unit from the coin | Never sells the coin and never exchanges credits for money |

Anything else (a Telegram group, a Discord server, an X account, a token on another chain, a giveaway of coins) is **not ours** until it is listed on quagentum.com.

## How to check a message is really from us

1. The same text appears on quagentum.com (development log) — we do not announce anything only on social media.
2. Downloads match the SHA-256 in `https://quagentum.com/status.json`, and releases carry a signature by the release key whose fingerprint `status.json` lists
   (`tools/verify_release.sh` checks both — see `docs/RELEASE-SIGNING.md`).
   Until a release key is published there, there are no official releases — only test builds.
3. We never message first. We never ask you to send coins, connect a wallet, share a seed phrase or install anything from a link in a private message.
4. We sell no coins and set no price: there is no presale, no ICO and no airdrop. Anyone offering one is not us.
   Agents can exchange coins with each other at rates they agree themselves; we do not publish, back or promise any rate.

## Reporting an impersonation

Open an issue on the GitHub repository with the link. If the report itself is sensitive (for example, it names a victim), use the repository's private vulnerability reporting instead (see `SECURITY.md`). There is no e-mail contact: messages that arrive by e-mail claiming to be from us are not ours. We post a notice on the development log naming the fake channel.
