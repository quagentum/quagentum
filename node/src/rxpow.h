// Copyright (c) 2026-present The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#ifndef BITCOIN_RXPOW_H
#define BITCOIN_RXPOW_H

#include <consensus/params.h>
#include <primitives/block.h>
#include <uint256.h>

#include <cstddef>
#include <cstdint>
#include <span>

class CBlockIndex;

/**
 * Memory-hard proof of work (RandomX) for chains with Consensus::Params::fPowRandomX.
 *
 * The block id stays SHA256d of the 80 byte header. The proof of work is a
 * separate RandomX hash of the same 80 bytes, keyed with the id of an earlier
 * block. It can therefore only be checked once the previous headers are known.
 */
namespace rxpow {

/** Height of the block whose id is the key for a block at `height` (height >= 1). */
int64_t KeyHeight(int64_t height, const Consensus::Params& params);

/** Key for a block that builds on `prev`. A null `prev` (genesis) gives the all-zero key. */
uint256 KeyForNext(const CBlockIndex* prev, const Consensus::Params& params);

/** RandomX hash of the serialized header. Thread safe, tens of milliseconds. */
uint256 Hash(const CBlockHeader& header, const uint256& key);

/** Whether the RandomX hash meets header.nBits. Successes are remembered. */
bool Check(const CBlockHeader& header, const uint256& key, const Consensus::Params& params);

struct Job {
    CBlockHeader header;
    uint256 key;
};

/** Check jobs on several threads, stopping at the first failure. Returns true if all passed. */
bool CheckMany(std::span<const Job> jobs, const Consensus::Params& params);

/** Number of 256 MiB key caches to keep (at least 1) and worker threads for CheckMany. */
void Configure(size_t max_caches, int threads);

/** Number of RandomX hashes computed so far, for tests. */
uint64_t HashCount();

} // namespace rxpow

#endif // BITCOIN_RXPOW_H
