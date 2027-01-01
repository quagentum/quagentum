// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-present The Bitcoin Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <pow.h>

#include <arith_uint256.h>
#include <chain.h>
#include <primitives/block.h>
#include <uint256.h>
#include <util/check.h>

#include <algorithm>

unsigned int GetNextWorkRequired(const CBlockIndex* pindexLast, const CBlockHeader *pblock, const Consensus::Params& params)
{
    assert(pindexLast != nullptr);
    if (params.fPowRandomX) return AsertNextWork(pindexLast->nHeight, pindexLast->GetBlockTime(), params);
    unsigned int nProofOfWorkLimit = UintToArith256(params.powLimit).GetCompact();

    // Only change once per difficulty adjustment interval
    if ((pindexLast->nHeight+1) % params.DifficultyAdjustmentInterval() != 0)
    {
        if (params.fPowAllowMinDifficultyBlocks)
        {
            // Special difficulty rule for testnet:
            // If the new block's timestamp is more than 2* 10 minutes
            // then it MUST be a min-difficulty block.
            if (pblock->GetBlockTime() > pindexLast->GetBlockTime() + params.nPowTargetSpacing*2)
                return nProofOfWorkLimit;
            else
            {
                // Return the last non-special-min-difficulty-rules-block
                const CBlockIndex* pindex = pindexLast;
                while (pindex->pprev && pindex->nHeight % params.DifficultyAdjustmentInterval() != 0 && pindex->nBits == nProofOfWorkLimit)
                    pindex = pindex->pprev;
                return pindex->nBits;
            }
        }
        return pindexLast->nBits;
    }

    // Go back by what we want to be 14 days worth of blocks
    int nHeightFirst = pindexLast->nHeight - (params.DifficultyAdjustmentInterval()-1);
    assert(nHeightFirst >= 0);
    const CBlockIndex* pindexFirst = pindexLast->GetAncestor(nHeightFirst);
    assert(pindexFirst);

    return CalculateNextWorkRequired(pindexLast, pindexFirst->GetBlockTime(), params);
}

int64_t GetWorkSubsidy(uint32_t nBits, int64_t issued, const Consensus::Params& params)
{
    Assert(params.nMaxSupply > 0 && params.nMaxBlockSubsidy > 0 && params.nSubsidyUnit > 0 && params.nSubsidyUnitWork > 0);
    Assert(issued >= 0 && issued <= params.nMaxSupply);
    const arith_uint256 work{GetBitsProof(nBits)};
    const arith_uint256 cap{static_cast<uint64_t>(params.nMaxBlockSubsidy)};
    arith_uint256 share{cap};
    // Every operand below has at most 63 bits besides work. More than 128 bits of work are
    // always above the cap, so the product cannot overflow.
    if (work.bits() <= 128) {
        share = work * arith_uint256{static_cast<uint64_t>(params.nSubsidyUnit)} / arith_uint256{static_cast<uint64_t>(params.nSubsidyUnitWork)};
        if (share > cap) share = cap;
    }
    share *= arith_uint256{static_cast<uint64_t>(params.nMaxSupply - issued)};
    share /= arith_uint256{static_cast<uint64_t>(params.nMaxSupply)};
    return static_cast<int64_t>(share.GetLow64());
}

int64_t GetChainIssued(const CBlockIndex* prev, uint32_t nBits, const Consensus::Params& params)
{
    if (!prev || params.nMaxSupply == 0) return 0;
    return prev->nChainIssued + GetWorkSubsidy(nBits, prev->nChainIssued, params);
}

unsigned int AsertNextWork(int64_t prev_height, int64_t prev_time, const Consensus::Params& params)
{
    // aserti3-2d: target = anchor_target * 2^((time since anchor - ideal time) / half life),
    // in 16.16 fixed point with a cubic approximation of 2^x on [0, 1).
    const arith_uint256 pow_limit{UintToArith256(params.powLimit)};
    arith_uint256 anchor;
    anchor.SetCompact(params.nAsertAnchorBits);

    const int64_t offset{(prev_time - params.nAsertAnchorTime) - params.nPowTargetSpacing * prev_height};
    // Rounds toward zero, as aserti3-2d specifies. Other implementations must do the same.
    const int64_t exponent{offset * 65536 / params.nAsertHalfLife};
    const int64_t shifts{exponent >> 16};
    const uint64_t frac{static_cast<uint64_t>(exponent & 0xffff)};
    const uint32_t factor{static_cast<uint32_t>(65536 + ((195766423245049ULL * frac + 971821376ULL * frac * frac + 5127ULL * frac * frac * frac + (1ULL << 47)) >> 48))};

    // factor has at most 17 bits. A compact target has at most 24 significant bits, so
    // shifting it down first to make room never loses any of them.
    const int bits{static_cast<int>(anchor.bits())};
    const int room{std::max(0, bits + 17 - 256)};
    arith_uint256 next{anchor >> room};
    next *= factor;
    const int64_t shift{shifts - 16 + room};
    if (shift > 0) {
        if (static_cast<int64_t>(next.bits()) + shift > 256) return pow_limit.GetCompact();
        next <<= static_cast<unsigned int>(shift);
    } else if (shift < 0) {
        next = -shift >= 256 ? arith_uint256{0} : next >> static_cast<unsigned int>(-shift);
    }
    if (next == 0) return arith_uint256{1}.GetCompact();
    if (next > pow_limit) next = pow_limit;
    return next.GetCompact();
}

unsigned int CalculateNextWorkRequired(const CBlockIndex* pindexLast, int64_t nFirstBlockTime, const Consensus::Params& params)
{
    if (params.fPowNoRetargeting)
        return pindexLast->nBits;

    // Limit adjustment step
    int64_t nActualTimespan = pindexLast->GetBlockTime() - nFirstBlockTime;
    if (nActualTimespan < params.nPowTargetTimespan/4)
        nActualTimespan = params.nPowTargetTimespan/4;
    if (nActualTimespan > params.nPowTargetTimespan*4)
        nActualTimespan = params.nPowTargetTimespan*4;

    // Retarget
    const arith_uint256 bnPowLimit = UintToArith256(params.powLimit);
    arith_uint256 bnNew;

    // Special difficulty rule for Testnet4
    if (params.enforce_BIP94) {
        // Here we use the first block of the difficulty period. This way
        // the real difficulty is always preserved in the first block as
        // it is not allowed to use the min-difficulty exception.
        int nHeightFirst = pindexLast->nHeight - (params.DifficultyAdjustmentInterval()-1);
        const CBlockIndex* pindexFirst = pindexLast->GetAncestor(nHeightFirst);
        bnNew.SetCompact(pindexFirst->nBits);
    } else {
        bnNew.SetCompact(pindexLast->nBits);
    }

    bnNew *= nActualTimespan;
    bnNew /= params.nPowTargetTimespan;

    if (bnNew > bnPowLimit)
        bnNew = bnPowLimit;

    return bnNew.GetCompact();
}

// Check that on difficulty adjustments, the new difficulty does not increase
// or decrease beyond the permitted limits.
bool PermittedDifficultyTransition(const Consensus::Params& params, int64_t height, uint32_t old_nbits, uint32_t new_nbits)
{
    if (params.fPowAllowMinDifficultyBlocks) return true;

    if (height % params.DifficultyAdjustmentInterval() == 0) {
        int64_t smallest_timespan = params.nPowTargetTimespan/4;
        int64_t largest_timespan = params.nPowTargetTimespan*4;

        const arith_uint256 pow_limit = UintToArith256(params.powLimit);
        arith_uint256 observed_new_target;
        observed_new_target.SetCompact(new_nbits);

        // Calculate the largest difficulty value possible:
        arith_uint256 largest_difficulty_target;
        largest_difficulty_target.SetCompact(old_nbits);
        largest_difficulty_target *= largest_timespan;
        largest_difficulty_target /= params.nPowTargetTimespan;

        if (largest_difficulty_target > pow_limit) {
            largest_difficulty_target = pow_limit;
        }

        // Round and then compare this new calculated value to what is
        // observed.
        arith_uint256 maximum_new_target;
        maximum_new_target.SetCompact(largest_difficulty_target.GetCompact());
        if (maximum_new_target < observed_new_target) return false;

        // Calculate the smallest difficulty value possible:
        arith_uint256 smallest_difficulty_target;
        smallest_difficulty_target.SetCompact(old_nbits);
        smallest_difficulty_target *= smallest_timespan;
        smallest_difficulty_target /= params.nPowTargetTimespan;

        if (smallest_difficulty_target > pow_limit) {
            smallest_difficulty_target = pow_limit;
        }

        // Round and then compare this new calculated value to what is
        // observed.
        arith_uint256 minimum_new_target;
        minimum_new_target.SetCompact(smallest_difficulty_target.GetCompact());
        if (minimum_new_target > observed_new_target) return false;
    } else if (old_nbits != new_nbits) {
        return false;
    }
    return true;
}

// Bypasses the actual proof of work check during fuzz testing with a simplified validation checking whether
// the most significant bit of the last byte of the hash is set.
bool CheckProofOfWork(uint256 hash, unsigned int nBits, const Consensus::Params& params)
{
    if (EnableFuzzDeterminism()) return (hash.data()[31] & 0x80) == 0;
    if (params.fPowRandomX) return DeriveTarget(nBits, params.powLimit).has_value();
    return CheckProofOfWorkImpl(hash, nBits, params);
}

std::optional<arith_uint256> DeriveTarget(unsigned int nBits, const uint256 pow_limit)
{
    bool fNegative;
    bool fOverflow;
    arith_uint256 bnTarget;

    bnTarget.SetCompact(nBits, &fNegative, &fOverflow);

    // Check range
    if (fNegative || bnTarget == 0 || fOverflow || bnTarget > UintToArith256(pow_limit))
        return {};

    return bnTarget;
}

bool CheckProofOfWorkImpl(uint256 hash, unsigned int nBits, const Consensus::Params& params)
{
    auto bnTarget{DeriveTarget(nBits, params.powLimit)};
    if (!bnTarget) return false;

    // Check proof of work matches claimed amount
    if (UintToArith256(hash) > bnTarget)
        return false;

    return true;
}
