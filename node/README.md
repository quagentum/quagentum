Quagentum node
==============

This is the node of Quagentum (QGTM): Bitcoin Core v31.3 with RandomX proof of work,
post-quantum (ML-DSA) signatures on every output, 120-second blocks and its own networks.
It does not connect to the Bitcoin network and Bitcoin nodes do not accept its blocks.

The changes from Bitcoin Core v31.3 are kept as one patch per commit in `patches/` at the top of
the Quagentum repository, and the consensus changes are listed in `docs/CONSENSUS-CHANGES.md`.
Build, test and release instructions are in the repository README; release binaries are built
reproducibly as described in `docs/REPRODUCIBLE.md`.

Status: pre-launch. There is no main network yet, and coins on the test networks have no value.

Upstream
--------

Bitcoin Core is developed at https://github.com/bitcoin/bitcoin. Its documentation in `doc/`
is kept as it is upstream; where it says Bitcoin, the Quagentum differences above apply.

License
-------

Released under the terms of the MIT license, like Bitcoin Core. See [COPYING](COPYING).
Bundled libraries keep their own licenses (for example `src/secp256k1/COPYING`).
