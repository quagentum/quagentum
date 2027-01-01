// Copyright (c) 2026-present The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <arith_uint256.h>
#include <chain.h>
#include <chainparams.h>
#include <consensus/amount.h>
#include <crypto/rx/src/randomx.h>
#include <headerssync.h>
#include <pow.h>
#include <rxpow.h>
#include <test/util/setup_common.h>
#include <util/chaintype.h>
#include <util/strencodings.h>
#include <validation.h>

#include <boost/test/unit_test.hpp>

#include <algorithm>
#include <set>

#include <array>
#include <string>
#include <utility>
#include <vector>

namespace {
const Consensus::Params& Lab() { static const auto p{CChainParams::Lab(false)}; return p->GetConsensus(); }
const CChainParams& Fast() { static const auto p{CChainParams::Lab(true)}; return *p; }

/** A chain of valid labreg headers on top of genesis, one per 120 s. */
std::vector<CBlockHeader> MineHeaders(int count)
{
    const auto& params{Fast().GetConsensus()};
    std::vector<CBlockHeader> ret;
    CBlockHeader prev{Fast().GenesisBlock()};
    for (int h = 1; h <= count; ++h) {
        CBlockHeader next;
        next.nVersion = 4;
        next.hashPrevBlock = prev.GetHash();
        next.nTime = prev.nTime + 120;
        next.nBits = AsertNextWork(h - 1, prev.nTime, params);
        while (!rxpow::Check(next, params.hashGenesisBlock, params)) ++next.nNonce;
        ret.push_back(next);
        prev = next;
    }
    return ret;
}
} // namespace

BOOST_FIXTURE_TEST_SUITE(lab_tests, BasicTestingSetup)

BOOST_AUTO_TEST_CASE(key_height)
{
    const auto& p{Lab()};
    BOOST_CHECK_EQUAL(rxpow::KeyHeight(1, p), 0);
    BOOST_CHECK_EQUAL(rxpow::KeyHeight(2048 + 64, p), 0);
    BOOST_CHECK_EQUAL(rxpow::KeyHeight(2048 + 65, p), 2048);
    BOOST_CHECK_EQUAL(rxpow::KeyHeight(4096 + 64, p), 2048);
    BOOST_CHECK_EQUAL(rxpow::KeyHeight(4096 + 65, p), 4096);
    for (int64_t h = 1; h < 20000; ++h) {
        const int64_t k{rxpow::KeyHeight(h, p)};
        BOOST_REQUIRE(k % 2048 == 0 && k < h && (k == 0 || h - k > 64) && h - k <= 2048 + 64);
    }
}

BOOST_AUTO_TEST_CASE(supply)
{
    const auto& p{Lab()};
    BOOST_CHECK_EQUAL(p.nMaxSupply, MAX_MONEY);
    // 72,000,000 expected hashes pay one coin at the start, half a coin once half is issued.
    const auto bits{[](uint64_t work) { return arith_uint256{~arith_uint256{} / arith_uint256{work}}.GetCompact(); }};
    const CAmount one{GetWorkSubsidy(bits(72'000'000), 0, p)};
    BOOST_CHECK(one > COIN * 9999 / 10000 && one < COIN * 10001 / 10000);
    BOOST_CHECK_EQUAL(GetWorkSubsidy(bits(72'000'000), p.nMaxSupply / 2, p), one / 2);
    BOOST_CHECK_EQUAL(GetWorkSubsidy(bits(72'000'000), p.nMaxSupply, p), 0);
    BOOST_CHECK_EQUAL(GetWorkSubsidy(0, 0, p), 0); // invalid target: no work
    // The fastest possible issue: the cap in every block. Half of the supply takes a year.
    CAmount issued{0};
    for (int h = 1; h <= 262'800; ++h) issued += GetWorkSubsidy(0x03000001, issued, p);
    BOOST_CHECK_EQUAL(issued, 4'999'999'999'852'144);
    BOOST_CHECK(issued <= p.nMaxSupply / 2);
    // The last coins: never more than what is left.
    for (const CAmount left : {CAmount{1}, CAmount{379'000}, COIN, 1'000 * COIN}) {
        const CAmount s{GetWorkSubsidy(0x03000001, p.nMaxSupply - left, p)};
        BOOST_CHECK(s >= 0 && s <= left);
    }

    // From tools/emission_ref.py (an independent implementation).
    struct Known { uint32_t bits; int64_t issued; CAmount subsidy; };
    for (const Known& k : std::vector<Known>{
        {0x1f400000, 0, 1420},
        {0x1f400000, 3333333333333333, 946},
        {0x1f400000, 9999999000000000, 0},
        {0x1e0377ae, 0, 6720027},
        {0x1e0377ae, 3333333333333334, 4480017},
        {0x1e0377ae, 9999998999999999, 0},
        {0x1d3ba6fe, 0, 100000016},
        {0x1d3ba6fe, 3333333333333335, 66666677},
        {0x1d3ba6fe, 9999998999999998, 10},
        {0x1c7fffff, 0, 11930466133},
        {0x1c7fffff, 3333333333333336, 7953644088},
        {0x1c7fffff, 9999998999999997, 1193},
        {0x1b0404cb, 0, 26375428708},
        {0x1b0404cb, 3333333333333337, 17583619138},
        {0x1b0404cb, 9999998999999996, 2637},
        {0x03000001, 0, 26375428708},
        {0x03000001, 3333333333333338, 17583619138},
        {0x03000001, 9999998999999995, 2637},
        {0x207fffff, 0, 2},
        {0x207fffff, 3333333333333339, 1},
        {0x207fffff, 9999998999999994, 0},
        {0x00000000, 0, 0},
        {0x00000000, 3333333333333340, 0},
        {0x00000000, 9999998999999993, 0},
    }) BOOST_CHECK_EQUAL(GetWorkSubsidy(k.bits, k.issued, p), k.subsidy);

    // A new founding address every nFoundingRotation blocks, never used again.
    std::set<CScript> seen;
    for (int h = 1; h <= p.nFoundingLastHeight; h += p.nFoundingRotation) {
        const CScript first{GetFoundingOutputs(h, COIN, p).at(0).scriptPubKey};
        BOOST_CHECK(seen.insert(first).second);
        BOOST_CHECK(GetFoundingOutputs(std::min(h + p.nFoundingRotation - 1, p.nFoundingLastHeight), COIN, p).at(0).scriptPubKey == first);
    }
    BOOST_CHECK_EQUAL(seen.size(), 48U);
    for (int h : {1, 1000, 1'049'999}) BOOST_CHECK_EQUAL(GetFoundingOutputs(h, 10 * COIN, p).at(0).nValue, COIN / 2);
    BOOST_CHECK(GetFoundingOutputs(0, COIN, p).empty());
    BOOST_CHECK(GetFoundingOutputs(1'050'000, COIN, p).empty());
    BOOST_CHECK(GetFoundingOutputs(1, 19, p).empty()); // a share of 0 is not required
}

BOOST_AUTO_TEST_CASE(chain_issued)
{
    // nChainIssued adds up along each branch, so a reorg needs no undo step.
    const auto& p{Fast().GetConsensus()};
    std::vector<CBlockIndex> a(1500);
    a[0].nBits = p.nAsertAnchorBits;
    BOOST_CHECK_EQUAL(GetChainIssued(nullptr, a[0].nBits, p), 0);
    for (size_t i = 1; i < a.size(); ++i) {
        a[i].pprev = &a[i - 1];
        a[i].nHeight = i;
        a[i].nBits = a[0].nBits;
        a[i].nChainIssued = GetChainIssued(a[i].pprev, a[i].nBits, p);
        BOOST_REQUIRE_EQUAL(a[i].nChainIssued - a[i - 1].nChainIssued, GetNextBlockSubsidy(&a[i - 1], a[i].nBits, p));
        BOOST_REQUIRE(a[i].nChainIssued > a[i - 1].nChainIssued && a[i].nChainIssued < p.nMaxSupply);
    }
    CBlockIndex fork;
    fork.pprev = &a[700];
    fork.nBits = a[0].nBits;
    BOOST_CHECK_EQUAL(GetChainIssued(fork.pprev, fork.nBits, p), a[701].nChainIssued);
}

BOOST_AUTO_TEST_CASE(bitcoin_rules_unchanged)
{
    const auto main{CChainParams::Main()};
    BOOST_CHECK(!main->GetConsensus().fPowRandomX);
    BOOST_CHECK_EQUAL(GetBlockSubsidy(1, main->GetConsensus()), 50 * COIN);
    BOOST_CHECK(GetFoundingOutputs(1, COIN, main->GetConsensus()).empty());
    BOOST_CHECK_EQUAL(GetNextBlockSubsidy(nullptr, 0x1d00ffff, main->GetConsensus()), 50 * COIN);
    BOOST_CHECK_EQUAL(main->GetConsensus().nMaxFutureBlockTime, MAX_FUTURE_BLOCK_TIME);
}

BOOST_AUTO_TEST_CASE(asert)
{
    const auto& p{Lab()};
    const int64_t t0{p.nAsertAnchorTime};
    const auto target{[](uint32_t bits) { return arith_uint256{}.SetCompact(bits); }};
    const arith_uint256 anchor{target(p.nAsertAnchorBits)};
    // On schedule: unchanged. One half life early or late: exactly half or double.
    BOOST_CHECK_EQUAL(AsertNextWork(0, t0, p), p.nAsertAnchorBits);
    BOOST_CHECK_EQUAL(AsertNextWork(5000, t0 + 5000 * 120, p), p.nAsertAnchorBits);
    BOOST_CHECK(target(AsertNextWork(5000, t0 + 5000 * 120 - 7200, p)) == anchor >> 1);
    BOOST_CHECK(target(AsertNextWork(5000, t0 + 5000 * 120 + 7200, p)) == anchor << 1);
    // Extremes stay inside (0, powLimit].
    BOOST_CHECK_EQUAL(AsertNextWork(1, t0 + 100LL * 365 * 86400, p), UintToArith256(p.powLimit).GetCompact());
    BOOST_CHECK(target(AsertNextWork(100'000'000, t0, p)) == arith_uint256{1});
    // A later block never makes the next one harder.
    arith_uint256 last{0};
    for (int64_t dt = -40'000; dt < 40'000; dt += 7) {
        const arith_uint256 next{target(AsertNextWork(5000, t0 + 5000 * 120 + dt, p))};
        BOOST_REQUIRE(next >= last);
        last = next;
    }
    // Reference values from tools/asert_ref.py (90 digit decimals). The cubic
    // approximation may differ by about 0.01%.
    for (const auto& [dt, ref] : std::vector<std::pair<int64_t, uint32_t>>{{1800, 0x1f4c1bf8}, {-1800, 0x1f35d13f}, {5000, 0x1f679197}, {-20000, 0x1f09550d}}) {
        const double got{target(AsertNextWork(5000, t0 + 5000 * 120 + dt, p)).getdouble()};
        BOOST_CHECK_CLOSE(got, target(ref).getdouble(), 0.02);
    }
}

BOOST_AUTO_TEST_CASE(genesis_proof)
{
    for (const bool fast : {false, true}) {
        const auto params{CChainParams::Lab(fast)};
        const CBlockHeader header{params->GenesisBlock()};
        BOOST_CHECK(rxpow::Check(header, rxpow::KeyForNext(nullptr, params->GetConsensus()), params->GetConsensus()));
        BOOST_CHECK_EQUAL(params->GenesisBlock().vtx.at(0)->GetValueOut(), 0);
        BOOST_CHECK(params->GenesisBlock().vtx.at(0)->vout.at(0).scriptPubKey.IsUnspendable());
    }
    // Same value as tools/genesis.py, which does not use any node code.
    const auto lab{CChainParams::Lab(false)};
    BOOST_CHECK_EQUAL(rxpow::Hash(lab->GenesisBlock(), uint256::ZERO).GetHex(), "000f469c07486f05018901247f8119080e95c5df52ac3c353557e765f975b2a3");
}

BOOST_AUTO_TEST_CASE(check_rejects_and_caches)
{
    const auto& p{Fast().GetConsensus()};
    const auto chain{MineHeaders(3)};
    const uint64_t before{rxpow::HashCount()};
    BOOST_CHECK(rxpow::Check(chain[0], p.hashGenesisBlock, p));
    BOOST_CHECK_EQUAL(rxpow::HashCount(), before); // remembered
    CBlockHeader bad{chain[0]};
    while (rxpow::Check(bad, p.hashGenesisBlock, p)) ++bad.nNonce;
    BOOST_CHECK(!rxpow::CheckMany(std::vector<rxpow::Job>{{chain[1], p.hashGenesisBlock}, {bad, p.hashGenesisBlock}}, p));
    BOOST_CHECK(rxpow::CheckMany(std::vector<rxpow::Job>{{chain[0], p.hashGenesisBlock}, {chain[1], p.hashGenesisBlock}, {chain[2], p.hashGenesisBlock}}, p));
    bad.nBits = 0x2100ffff; // above powLimit
    const uint64_t n{rxpow::HashCount()};
    BOOST_CHECK(!rxpow::Check(bad, p.hashGenesisBlock, p));
    BOOST_CHECK_EQUAL(rxpow::HashCount(), n); // refused before hashing
}

BOOST_AUTO_TEST_CASE(presync_rejects_invented_work)
{
    const auto& p{Fast().GetConsensus()};
    const uint256 genesis_hash{p.hashGenesisBlock};
    CBlockIndex start{Fast().GenesisBlock()};
    start.phashBlock = &genesis_hash;
    start.nChainWork = GetBlockProof(start);
    const arith_uint256 unreachable{~arith_uint256{0}};
    const HeadersSyncParams sync{.commitment_period = 275, .redownload_buffer_size = 7017};

    // Correct difficulty values and links, but nobody looked for a nonce. Half of these
    // pass by luck at this difficulty, so with 1/64 sampling 4000 headers leave a
    // chance of about (1 - 1/128)^4000 < 1e-13 to get through.
    std::vector<CBlockHeader> fake;
    CBlockHeader prev{Fast().GenesisBlock()};
    for (int h = 1; h <= 2000; ++h) {
        CBlockHeader next;
        next.nVersion = 4;
        next.hashPrevBlock = prev.GetHash();
        next.nTime = prev.nTime + 120;
        next.nBits = AsertNextWork(h - 1, prev.nTime, p);
        next.nNonce = h;
        fake.push_back(next);
        prev = next;
    }
    SetMockTime(prev.nTime + 1);
    bool caught{false};
    for (int round = 0; round < 2 && !caught; ++round) {
        HeadersSyncState state{0, p, sync, start, unreachable};
        const auto result{state.ProcessNextHeaders(fake, true)};
        caught = result.invalid_pow && !result.success;
    }
    BOOST_CHECK(caught);

    // A wrong difficulty value is refused without any hashing.
    HeadersSyncState state{0, p, sync, start, unreachable};
    std::vector<CBlockHeader> wrong{fake.begin(), fake.begin() + 1};
    wrong[0].nBits = 0x1f00ffff;
    const uint64_t n{rxpow::HashCount()};
    BOOST_CHECK(!state.ProcessNextHeaders(wrong, true).success);
    BOOST_CHECK_EQUAL(rxpow::HashCount(), n);
    SetMockTime(0);
}

BOOST_AUTO_TEST_CASE(randomx_known_answer)
{
    // Computed with the official RandomX v1.2.3 source and only the Argon2 salt changed. Every
    // platform and both the interpreter and the compiled path must produce this exact value,
    // or nodes would disagree about which blocks are valid.
    const std::string key{"quagentum known answer key"}, input{"quagentum known answer input"};
    for (const randomx_flags flags : {RANDOMX_FLAG_DEFAULT, randomx_get_flags()}) {
        randomx_cache* cache{randomx_alloc_cache(flags)};
        BOOST_REQUIRE(cache);
        randomx_init_cache(cache, key.data(), key.size());
        randomx_vm* vm{randomx_create_vm(flags, cache, nullptr)};
        BOOST_REQUIRE(vm);
        std::array<unsigned char, RANDOMX_HASH_SIZE> out;
        randomx_calculate_hash(vm, input.data(), input.size(), out.data());
        randomx_destroy_vm(vm);
        randomx_release_cache(cache);
        BOOST_CHECK_EQUAL(HexStr(out), "4a679fd1f2a9d6e02d94770ee5e9f09a62ff7b126bcca22d987fcf07851e7b85");
    }
}

BOOST_AUTO_TEST_SUITE_END()
