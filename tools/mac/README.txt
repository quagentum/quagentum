Quagentum for macOS (test build) — node programs only
======================================================

What is inside
  build/bin/bitcoind      Quagentum node
  build/bin/bitcoin-cli   command-line client for the node
  build/bin/quagentum-pq    post-quantum (ML-DSA / SLH-DSA) signing tool
  lib/libwork.so          mining work library (RandomX). Nothing in this bundle uses it
                          yet: it is for the macOS miner that comes later. It is here so
                          its bytes are part of the reproducible-build check now.
  LICENSE, LICENSES/, THIRD_PARTY_NOTICES.txt

Not inside yet
  The agent (coin-agent) and the miner for macOS are not in this bundle yet.
  They come in a later build. Use the Linux or Windows bundle for agent mining today.

Requirements
  macOS 14 (Sonoma) or newer. Pick the bundle for your Mac:
    *-macos-arm64   Apple silicon (M1 and newer)
    *-macos-x86_64  Intel

Not signed by Apple
  These programs are not signed with an Apple Developer ID. If you downloaded
  the bundle with a web browser, macOS may refuse to open it. After checking the
  SHA256 sum, remove the download mark once:
    xattr -dr com.apple.quarantine quagentum-*-macos-*
  Bundles fetched with curl in Terminal do not get this mark.

Check the bundle
  shasum -a 256 -c quagentum-<version>-macos-<arch>.tar.gz.sha256
  Every file inside is listed in MANIFEST.sha256.
