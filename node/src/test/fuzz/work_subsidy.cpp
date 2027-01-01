// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

// Properties of the work-proportional subsidy (GetWorkSubsidy) and the founding outputs taken from it,
// for both lab chains: never above the cap or the unissued amount, never more for less work or for
// more issued, founding outputs never exceed the subsidy, and a chain of blocks never issues past the
// maximum supply.

#include <chain.h>
#include <chainparams.h>
#include <common/args.h>
#include <consensus/amount.h>
#include <pow.h>
#include <test/fuzz/FuzzedDataProvider.h>
#include <test/fuzz/fuzz.h>
#include <util/chaintype.h>
#include <util/check.h>
#include <validation.h>

#include <memory>
#include <vector>

namespace {
std::vector<std::unique_ptr<const CChainParams>> g_params;

void initialize_work_subsidy()
{
    static const ArgsManager args;
    for (const ChainType t : {ChainType::LAB, ChainType::LABREG, ChainType::QGTMTEST, ChainType::QGTM}) g_params.push_back(CreateChainParams(args, t));
}
} // namespace

FUZZ_TARGET(work_subsidy, .init = initialize_work_subsidy)
{
    FuzzedDataProvider fdp(buffer.data(), buffer.size());
    const Consensus::Params& p{g_params.at(fdp.ConsumeIntegralInRange<size_t>(0, g_params.size() - 1))->GetConsensus()};
    Assert(p.nMaxSupply > 0 && p.nMaxSupply <= MAX_MONEY);

    const uint32_t bits_a{fdp.ConsumeIntegral<uint32_t>()};
    const uint32_t bits_b{fdp.ConsumeIntegral<uint32_t>()};
    const int64_t issued_a{fdp.ConsumeIntegralInRange<int64_t>(0, p.nMaxSupply)};
    const int64_t issued_b{fdp.ConsumeIntegralInRange<int64_t>(issued_a, p.nMaxSupply)};

    const int64_t s{GetWorkSubsidy(bits_a, issued_a, p)};
    Assert(s >= 0 && s <= p.nMaxBlockSubsidy && s <= p.nMaxSupply - issued_a);
    // More issued never pays more.
    Assert(GetWorkSubsidy(bits_a, issued_b, p) <= s);
    // More expected work never pays less.
    const int64_t t{GetWorkSubsidy(bits_b, issued_a, p)};
    if (GetBitsProof(bits_b) >= GetBitsProof(bits_a)) Assert(t >= s);
    if (GetBitsProof(bits_b) == GetBitsProof(bits_a)) Assert(t == s);
    // Nothing left to issue pays nothing.
    Assert(GetWorkSubsidy(bits_a, p.nMaxSupply, p) == 0);

    // Founding outputs: each non-negative, together below the subsidy.
    const int height{fdp.ConsumeIntegralInRange<int>(-1, p.nFoundingLastHeight + 2)};
    CAmount founding{0};
    for (const CTxOut& out : GetFoundingOutputs(height, s, p)) {
        Assert(out.nValue > 0);
        founding += out.nValue;
    }
    Assert(founding <= s);
    if (height < 1 || height > p.nFoundingLastHeight) Assert(founding == 0);

    // A chain of blocks with fuzzed difficulty never issues past the maximum and only ever issues more.
    CBlockIndex prev;
    prev.nChainIssued = fdp.ConsumeIntegralInRange<int64_t>(0, p.nMaxSupply);
    LIMITED_WHILE(fdp.remaining_bytes() >= 4, 2000)
    {
        const uint32_t bits{fdp.ConsumeIntegral<uint32_t>()};
        const int64_t next{GetChainIssued(&prev, bits, p)};
        Assert(next >= prev.nChainIssued && next <= p.nMaxSupply);
        Assert(next - prev.nChainIssued == GetWorkSubsidy(bits, prev.nChainIssued, p));
        prev.nChainIssued = next;
    }
}
