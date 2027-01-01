// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <arith_uint256.h>
#include <chainparams.h>
#include <consensus/amount.h>
#include <kernel/chainparams.h>
#include <pow.h>
#include <script/script.h>
#include <test/util/setup_common.h>
#include <util/chaintype.h>
#include <util/strencodings.h>
#include <chain.h>
#include <versionbits.h>
#include <chainparamsbase.h>

#include <boost/test/unit_test.hpp>

#include <cmath>
#include <memory>
#include <set>
#include <string>
#include <vector>

namespace {
const std::vector<ChainType> QUAGENTUM{ChainType::LAB, ChainType::LABREG, ChainType::QGTMTEST, ChainType::QGTM};
const std::vector<ChainType> UPSTREAM{ChainType::MAIN, ChainType::TESTNET, ChainType::TESTNET4, ChainType::SIGNET, ChainType::REGTEST};

std::unique_ptr<const CChainParams> Make(ChainType t) { return CreateChainParams(ArgsManager{}, t); }
} // namespace

BOOST_FIXTURE_TEST_SUITE(qgtm_tests, BasicTestingSetup)

// Four networks, none of which a node of another network (ours or Bitcoin's) accepts.
BOOST_AUTO_TEST_CASE(networks_are_distinct)
{
    std::set<std::string> magic, hrp, genesis, names, b58;
    std::set<uint16_t> ports;
    for (const ChainType t : QUAGENTUM) {
        const auto p{Make(t)};
        BOOST_CHECK(p->GetChainType() == t);
        BOOST_CHECK(GetNetworkForMagic(p->MessageStart()) == t);
        BOOST_CHECK(ChainTypeFromString(p->GetChainTypeString()) == t);
        for (const uint8_t b : p->MessageStart()) BOOST_CHECK(b & 0x80); // never valid ASCII, like Bitcoin's
        BOOST_CHECK(magic.insert(HexStr(p->MessageStart())).second);
        BOOST_CHECK(ports.insert(p->GetDefaultPort()).second);
        BOOST_CHECK(hrp.insert(p->Bech32HRP()).second);
        BOOST_CHECK(genesis.insert(p->GenesisBlock().GetHash().GetHex()).second);
        BOOST_CHECK(names.insert(p->GetChainTypeString()).second);
        BOOST_CHECK(b58.insert(HexStr(p->Base58Prefix(CChainParams::PUBKEY_ADDRESS))).second);
        BOOST_CHECK(!p->IsTestChain() == (t == ChainType::LAB || t == ChainType::QGTM || t == ChainType::QGTMTEST));
        BOOST_CHECK(p->IsMockableChain() == (t == ChainType::LABREG));
        BOOST_CHECK(p->GetConsensus().fPostQuantum);
    }
    for (const ChainType t : UPSTREAM) {
        const auto p{Make(t)};
        BOOST_CHECK(!magic.contains(HexStr(p->MessageStart())));
        BOOST_CHECK(!ports.contains(p->GetDefaultPort()));
        BOOST_CHECK(!hrp.contains(p->Bech32HRP()));
        BOOST_CHECK(!genesis.contains(p->GenesisBlock().GetHash().GetHex()));
        BOOST_CHECK(!p->GetConsensus().fPostQuantum);
    }
    // The RPC ports differ too, so two nodes of different networks can run side by side.
    std::set<uint16_t> rpc;
    for (const ChainType t : QUAGENTUM) BOOST_CHECK(rpc.insert(CreateBaseChainParams(t)->RPCPort()).second);
    for (const ChainType t : QUAGENTUM) BOOST_CHECK(!ports.contains(CreateBaseChainParams(t)->RPCPort()));
}

// The rules Bitcoin activated at a height apply from the start on every network, and the
// four networks run the same rules: only names, prefixes, first block and founding keys differ.
BOOST_AUTO_TEST_CASE(same_rules_on_every_network)
{
    const auto lab{Make(ChainType::LAB)};
    const auto& l{lab->GetConsensus()};
    for (const ChainType t : QUAGENTUM) {
        const auto p{Make(t)};
        const auto& c{p->GetConsensus()};
        BOOST_CHECK_EQUAL(c.BIP34Height, 1);
        BOOST_CHECK_EQUAL(c.BIP65Height, 1);
        BOOST_CHECK_EQUAL(c.BIP66Height, 1);
        BOOST_CHECK_EQUAL(c.CSVHeight, 1);
        BOOST_CHECK_EQUAL(c.SegwitHeight, 0);
        BOOST_CHECK_EQUAL(c.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime, Consensus::BIP9Deployment::ALWAYS_ACTIVE);
        BOOST_CHECK_EQUAL(c.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime, Consensus::BIP9Deployment::NEVER_ACTIVE);
        BOOST_CHECK(!CheckQuagentumConsensus(c));
        if (t == ChainType::LABREG) continue; // labreg: a trivial difficulty and short periods on purpose
        BOOST_CHECK_EQUAL(c.nMaxSupply, l.nMaxSupply);
        BOOST_CHECK_EQUAL(c.nMaxBlockSubsidy, l.nMaxBlockSubsidy);
        BOOST_CHECK_EQUAL(c.nSubsidyUnit, l.nSubsidyUnit);
        BOOST_CHECK_EQUAL(c.nSubsidyUnitWork, l.nSubsidyUnitWork);
        BOOST_CHECK_EQUAL(c.nPowTargetSpacing, l.nPowTargetSpacing);
        BOOST_CHECK_EQUAL(c.nMaxFutureBlockTime, l.nMaxFutureBlockTime);
        BOOST_CHECK_EQUAL(c.nAsertHalfLife, l.nAsertHalfLife);
        BOOST_CHECK_EQUAL(c.nRxKeyInterval, l.nRxKeyInterval);
        BOOST_CHECK_EQUAL(c.nRxKeyLag, l.nRxKeyLag);
        BOOST_CHECK(c.powLimit == l.powLimit);
        BOOST_CHECK_EQUAL(c.nFoundingRotation, l.nFoundingRotation);
        BOOST_CHECK_EQUAL(c.nFoundingLastHeight, l.nFoundingLastHeight);
        BOOST_REQUIRE_EQUAL(c.vFoundingOutputs.size(), l.vFoundingOutputs.size());
        BOOST_CHECK_EQUAL(c.vFoundingOutputs[0].bps, l.vFoundingOutputs[0].bps);
        BOOST_CHECK_EQUAL(c.vFoundingOutputs[0].scripts.size(), l.vFoundingOutputs[0].scripts.size());
        if (t != ChainType::LAB) BOOST_CHECK(c.vFoundingOutputs[0].scripts != l.vFoundingOutputs[0].scripts);
    }
}

// The shared check names each kind of broken value instead of letting it through.
BOOST_AUTO_TEST_CASE(check_rejects_bad_values)
{
    const auto lab{Make(ChainType::LAB)};
    const Consensus::Params good{lab->GetConsensus()};
    BOOST_CHECK(!CheckQuagentumConsensus(good));
    const auto rejects{[&](auto change) { Consensus::Params c{good}; change(c); return CheckQuagentumConsensus(c).has_value(); }};
    BOOST_CHECK(rejects([](auto& c) { c.fPostQuantum = false; }));
    BOOST_CHECK(rejects([](auto& c) { c.fPowRandomX = false; }));
    BOOST_CHECK(rejects([](auto& c) { c.fPowAllowMinDifficultyBlocks = true; }));
    BOOST_CHECK(rejects([](auto& c) { c.fPowNoRetargeting = true; }));
    BOOST_CHECK(rejects([](auto& c) { c.nMaxSupply = MAX_MONEY + 1; }));
    BOOST_CHECK(rejects([](auto& c) { c.nMaxSupply = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nMaxBlockSubsidy = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nMaxBlockSubsidy = c.nMaxSupply + 1; }));
    BOOST_CHECK(rejects([](auto& c) { c.nSubsidyUnitWork = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nPowTargetSpacing = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nMaxFutureBlockTime = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nMaxFutureBlockTime = 601; }));
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs[0].scripts.pop_back(); }));
    BOOST_CHECK(rejects([](auto& c) { auto s{c.vFoundingOutputs[0].scripts.back()}; s.back() ^= 1; c.vFoundingOutputs[0].scripts.push_back(s); }));
    BOOST_CHECK(rejects([](auto& c) { c.nMaxFutureBlockTime = 2 * 60 * 60; }));
    BOOST_CHECK(!rejects([](auto& c) { c.nMaxFutureBlockTime = 600; }));
    BOOST_CHECK(rejects([](auto& c) { c.nAsertHalfLife = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nRxKeyLag = c.nRxKeyInterval; }));
    BOOST_CHECK(rejects([](auto& c) { c.nRxKeyLag = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nFoundingRotation = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nFoundingLastHeight = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.nFoundingLastHeight = 48 * 21'875 + 1; })); // one period more than addresses
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs[0].scripts.pop_back(); }));
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs[0].scripts[1] = c.vFoundingOutputs[0].scripts[0]; }));
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs[0].scripts[3].pop_back(); }));
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs[0].scripts[3][0] = OP_1; }));
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs[0].bps = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs[0].bps = 10000; }));
    BOOST_CHECK(rejects([](auto& c) { c.vFoundingOutputs.push_back(c.vFoundingOutputs[0]); })); // same scripts twice
    BOOST_CHECK(rejects([](auto& c) { c.BIP34Height = 2; }));
    BOOST_CHECK(rejects([](auto& c) { c.SegwitHeight = 1; }));
    BOOST_CHECK(rejects([](auto& c) { c.CSVHeight = 100; }));
    BOOST_CHECK(rejects([](auto& c) { c.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = 0; }));
    BOOST_CHECK(rejects([](auto& c) { c.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = 0; }));
    // No founding share at all is a valid choice (the subsidy then goes to the miner only).
    BOOST_CHECK(!rejects([](auto& c) { c.vFoundingOutputs.clear(); c.nFoundingRotation = 0; }));
}

// A public network runs only once its launch values are final (kernel/qgtm_launch.inc).
BOOST_AUTO_TEST_CASE(launch_state)
{
    BOOST_CHECK(Make(ChainType::LAB)->IsLaunched());
    BOOST_CHECK(Make(ChainType::LABREG)->IsLaunched());
    for (const ChainType t : {ChainType::QGTMTEST, ChainType::QGTM}) {
        const auto p{Make(t)};
        // Placeholders have no launch time; a final first block has one and meets its own target.
        BOOST_CHECK_EQUAL(p->IsLaunched(), p->GenesisBlock().nTime != 0);
        BOOST_CHECK_EQUAL(p->GenesisBlock().vtx.at(0)->GetValueOut(), 0);
        BOOST_CHECK(p->GenesisBlock().vtx.at(0)->vout.at(0).scriptPubKey.IsUnspendable());
        BOOST_CHECK_EQUAL(p->GetConsensus().nAsertAnchorTime, p->GenesisBlock().GetBlockTime());
        BOOST_CHECK_EQUAL(p->GetConsensus().nAsertAnchorBits, p->GenesisBlock().nBits);
    }
}

// What the starting difficulty and the genesis time mean under the qgtm rules. A test PC
// (441 H/s) finds a block in 120 s at 0x1f013d07; the first block's time is the launch time.
BOOST_AUTO_TEST_CASE(asert_launch_difficulty)
{
    Consensus::Params c{Make(ChainType::QGTM)->GetConsensus()};
    const int64_t launch{1'800'000'000};
    c.nAsertAnchorTime = launch;
    c.nAsertAnchorBits = 0x1f013d07;
    const auto target{[](uint32_t bits) { return arith_uint256{}.SetCompact(bits); }};
    const double anchor{target(c.nAsertAnchorBits).getdouble()};
    const double expected_hashes{std::pow(2.0, 256) / anchor};
    BOOST_CHECK_CLOSE(expected_hashes / 120, 441, 0.5);
    // Mined on schedule: the difficulty stays.
    BOOST_CHECK_EQUAL(AsertNextWork(0, launch, c), c.nAsertAnchorBits);
    BOOST_CHECK_EQUAL(AsertNextWork(720, launch + 720 * 120, c), c.nAsertAnchorBits);
    // The first block one hour late (a genesis made an hour before launch, recommended): about
    // 1.41 times easier, which the next blocks take back.
    BOOST_CHECK_CLOSE(target(AsertNextWork(0, launch + 3600, c)).getdouble() / anchor, std::sqrt(2.0), 0.1);
    // A genesis four days stale: 48 half-lives, so the second block falls to the easiest allowed
    // difficulty. This is why the genesis time must be the announced launch time.
    BOOST_CHECK_EQUAL(AsertNextWork(0, launch + 4 * 86400, c), UintToArith256(c.powLimit).GetCompact());
    // From there it recovers only as blocks catch up with the schedule: a day's worth of blocks
    // (720) by the fourth day is still at the easiest difficulty, and only after four days' worth
    // (2,880 blocks, all of them cheap for whoever mines them) is it back.
    BOOST_CHECK_EQUAL(AsertNextWork(720, launch + 4 * 86400, c), UintToArith256(c.powLimit).GetCompact());
    BOOST_CHECK_EQUAL(AsertNextWork(2880, launch + 4 * 86400, c), c.nAsertAnchorBits);
}

// The "unknown new rules" warning must not fire without signalling. Quagentum retargets every block, so the
// retarget interval is 1 and 75% of it was a threshold of 0: every unknown bit looked activated on labreg (the
// only Quagentum chain that counts as a test chain) from the first blocks on. Positive control: real signalling still raises it (only bits
// 0..VERSIONBITS_NUM_BITS-1 are watched, so the control uses bit 3).
BOOST_AUTO_TEST_CASE(unknown_rule_warning_needs_signalling)
{
    const auto run = [](const CChainParams& params, int blocks, int32_t version) {
        std::vector<CBlockIndex> chain(blocks);
        for (int h = 0; h < blocks; ++h) {
            chain[h].nHeight = h;
            chain[h].nTime = 1797331402 + 120 * h;
            chain[h].nVersion = version;
            chain[h].pprev = h ? &chain[h - 1] : nullptr;
            chain[h].BuildSkip();
        }
        VersionBitsCache cache;
        return cache.CheckUnknownActivations(&chain.back(), params);
    };
    {
        const auto r{Make(ChainType::REGTEST)};
        const auto sig{run(*r, 3 * 144, VERSIONBITS_TOP_BITS | (1 << 3))};
        BOOST_CHECK_MESSAGE(sig.size() == 1, "regtest harness control: " << sig.size());
    }
    for (const ChainType t : QUAGENTUM) {
        const auto p{Make(t)};
        BOOST_CHECK_MESSAGE(run(*p, 300, VERSIONBITS_TOP_BITS).empty(), ChainTypeToString(t) << ": warning without any signalling");
        const auto sig{run(*p, 3 * 2016, VERSIONBITS_TOP_BITS | (1 << 3))};
        std::string got;
        for (const auto& [bit, active] : sig) got += strprintf(" %d%s", bit, active ? "A" : "L");
        BOOST_CHECK_MESSAGE(sig.size() == 1 && sig.front().first == 3, ChainTypeToString(t) << ": real signalling on bit 3 not reported alone, got:" << got);
    }
}

BOOST_AUTO_TEST_SUITE_END()
