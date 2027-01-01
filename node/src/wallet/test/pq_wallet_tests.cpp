// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <key_io.h>
#include <psbt.h>
#include <script/descriptor.h>
#include <script/interpreter.h>
#include <script/p2mr.h>
#include <script/sign.h>
#include <script/signingprovider.h>
#include <streams.h>
#include <test/util/logging.h>
#include <test/util/setup_common.h>
#include <util/strencodings.h>
#include <wallet/pqspkm.h>
#include <wallet/test/util.h>
#include <wallet/wallet.h>
#include <wallet/walletdb.h>

#include <boost/test/unit_test.hpp>

#include <bit>

namespace wallet {
namespace {
struct Party {
    CKey ec;
    PQSeed ml, slh;
    PQKeyBundle pub;

    explicit Party(unsigned char n) : ml(32, n), slh(48, n)
    {
        const std::vector<unsigned char> secret(32, n);
        ec.Set(secret.begin(), secret.end(), true);
        pub.ec = XOnlyPubKey{ec.GetPubKey()};
        PQSeed seckey(GetPQSchemeInfo(PQScheme::MLDSA44).seckey_size);
        BOOST_REQUIRE(PQKeyFromSeed(PQScheme::MLDSA44, ml, pub.ml, seckey));
        seckey.resize(GetPQSchemeInfo(PQScheme::SLHDSA_SHA2_128S).seckey_size);
        BOOST_REQUIRE(PQKeyFromSeed(PQScheme::SLHDSA_SHA2_128S, slh, pub.slh, seckey));
    }
    void AddTo(FlatSigningProvider& out) const
    {
        const CPubKey key{ec.GetPubKey()};
        out.pubkeys[key.GetID()] = key;
        out.keys[key.GetID()] = ec;
        out.pq_seeds[pub.ml] = ml;
        out.pq_seeds[pub.slh] = slh;
    }
};

struct EmergencyPath {
    EmergencyPath() { g_pq_emergency_path = true; }
    ~EmergencyPath() { g_pq_emergency_path = false; }
};

/** Sign input 0, which spends script. Returns the stack, empty if incomplete. */
std::vector<std::vector<unsigned char>> Sign(const CScript& script, const FlatSigningProvider& keys, uint32_t locktime = 0)
{
    CMutableTransaction tx;
    tx.nLockTime = locktime;
    tx.vin.emplace_back(Txid::FromUint256(uint256::ONE), 0);
    tx.vin[0].nSequence = CTxIn::SEQUENCE_FINAL - 1;
    tx.vout.emplace_back(1000, script);
    PrecomputedTransactionData txdata;
    txdata.Init(tx, {CTxOut(2000, script)}, /*force=*/true);
    SignatureData sigdata;
    // ProduceSignature runs the interpreter with the rules of the chain before it says yes.
    if (!ProduceSignature(keys, MutableTransactionSignatureCreator(tx, 0, 2000, &txdata, SIGHASH_DEFAULT), script, sigdata)) return {};
    return sigdata.scriptWitness.stack;
}

/** A wallet with a post-quantum seed on the labreg chain, in a database whose writes can be made to fail. */
struct LabWallet : BasicTestingSetup {
    LabWallet() : BasicTestingSetup{ChainType::LABREG} {}
    std::unique_ptr<CWallet> Make(MockableData records = {})
    {
        auto wallet{std::make_unique<CWallet>(nullptr, "", CreateMockableWalletDatabase(std::move(records)))};
        LOCK(wallet->cs_wallet);
        wallet->SetWalletFlag(WALLET_FLAG_DESCRIPTORS);
        wallet->SetupDescriptorScriptPubKeyMans();
        return wallet;
    }
};

int64_t WitnessSize(const std::vector<std::vector<unsigned char>>& stack) { return GetSerializeSize(stack) - 1; }
} // namespace

BOOST_FIXTURE_TEST_SUITE(pq_wallet_tests, BasicTestingSetup)

BOOST_AUTO_TEST_CASE(single_key)
{
    const Party owner{1}, other{2};
    const P2MRPolicy policy{.keys = {owner.pub}, .nonce = uint256::ONE};
    const CScript script{GetScriptForP2MR(policy.GetRoot())};
    BOOST_CHECK(GetP2MRRoot(script) == policy.GetRoot());
    for (const auto& [control, leaf] : policy.GetLeaves()) {
        BOOST_CHECK(CheckP2MRLeaf(policy.GetRoot(), leaf, control));
        BOOST_CHECK(!CheckP2MRLeaf(uint256::ONE, leaf, control));
    }

    FlatSigningProvider keys;
    BOOST_CHECK(Sign(script, keys).empty());
    other.AddTo(keys);
    keys.p2mr_policies.emplace(policy.GetRoot(), policy);
    BOOST_CHECK(Sign(script, keys).empty());
    owner.AddTo(keys);
    const auto day{Sign(script, keys)};
    BOOST_REQUIRE_EQUAL(day.size(), 4U);
    BOOST_CHECK_EQUAL(WitnessSize(day) + 2, policy.MaxSatisfactionWeight(false)); // two signatures, each may have a sighash byte
    {
        EmergencyPath on;
        const auto night{Sign(script, keys)};
        BOOST_REQUIRE_EQUAL(night.size(), 3U);
        BOOST_CHECK_EQUAL(WitnessSize(night) + 1, policy.MaxSatisfactionWeight(true)); // the emergency leaf has one SLH-DSA signature
    }
    // Both halves of the everyday leaf are needed.
    keys.pq_seeds.erase(owner.pub.ml);
    BOOST_CHECK(Sign(script, keys).empty());
}

BOOST_AUTO_TEST_CASE(escrow)
{
    const std::vector<Party> parties{Party{1}, Party{2}, Party{3}, Party{4}};
    P2MRPolicy policy;
    for (const auto& party : parties) policy.keys.push_back(party.pub);
    policy.height = 500;
    const CScript script{GetScriptForP2MR(policy.GetRoot())};
    BOOST_CHECK_EQUAL(policy.GetLeaves().size(), 8U);

    for (const bool emergency : {false, true}) {
        std::optional<EmergencyPath> path;
        if (emergency) path.emplace();
        for (int mask{0}; mask < 16; ++mask) {
            FlatSigningProvider keys;
            keys.p2mr_policies.emplace(policy.GetRoot(), policy);
            for (int i{0}; i < 4; ++i) {
                if (mask >> i & 1) parties[i].AddTo(keys);
            }
            const bool two{std::popcount(unsigned(mask & 7)) >= 2}, refund{(mask & 8) != 0};
            const auto before{Sign(script, keys, 499)}, after{Sign(script, keys, 500)};
            BOOST_CHECK_EQUAL(!before.empty(), two);
            BOOST_CHECK_EQUAL(!after.empty(), two || refund);
            if (two) BOOST_CHECK_EQUAL(WitnessSize(before) + (emergency ? 2 : 4), policy.MaxSatisfactionWeight(emergency));
            BOOST_CHECK(WitnessSize(after) <= policy.MaxSatisfactionWeight(emergency));
        }
    }
}

BOOST_AUTO_TEST_CASE(leaves_of_strangers)
{
    const Party key{1};
    const auto bytes{[](const CScript& script) { return std::vector<unsigned char>(script.begin(), script.end()); }};
    const CScript good{CScript() << ToByteVector(key.pub.ec) << OP_CHECKSIGVERIFY << key.pub.ml << OP_CHECKMLSIG};
    BOOST_REQUIRE(ParseP2MRLeaf(bytes(good)));
    BOOST_CHECK(!ParseP2MRLeaf(bytes(good))->emergency);
    for (const CScript& bad : {
             CScript{},
             CScript() << OP_TRUE,
             CScript() << OP_RETURN,
             CScript() << key.pub.ml,
             CScript() << ToByteVector(key.pub.ec) << OP_CHECKSIG,
             CScript() << ToByteVector(key.pub.ec) << OP_CHECKSIGVERIFY,
             CScript() << key.pub.slh << OP_CHECKMLSIG,
             CScript() << key.pub.ml << OP_CHECKSLHSIG,
             CScript() << key.pub.ml << OP_CHECKMLSIGADD,
             CScript() << key.pub.ml << OP_CHECKMLSIG << OP_DROP,
             CScript() << key.pub.ml << OP_CHECKMLSIG << OP_TRUE << OP_CHECKLOCKTIMEVERIFY << OP_DROP,
             CScript() << OP_16 << OP_CHECKLOCKTIMEVERIFY << key.pub.ml << OP_CHECKMLSIG,
             CScript() << OP_0 << OP_CHECKLOCKTIMEVERIFY << OP_DROP << key.pub.ml << OP_CHECKMLSIG,
         }) {
        BOOST_CHECK(!ParseP2MRLeaf(bytes(bad)));
    }
    auto cut{bytes(good)};
    cut.resize(40);
    BOOST_CHECK(!ParseP2MRLeaf(cut));
    const auto locked{ParseP2MRLeaf(bytes(CScript() << OP_16 << OP_CHECKLOCKTIMEVERIFY << OP_DROP << key.pub.slh << OP_CHECKSLHSIG))};
    BOOST_REQUIRE(locked && locked->locktime);
    BOOST_CHECK_EQUAL(*locked->locktime, 16);
    BOOST_CHECK(locked->emergency);
}

BOOST_AUTO_TEST_CASE(descriptor_round_trip)
{
    const std::vector<Party> parties{Party{1}, Party{2}, Party{3}, Party{4}};
    P2MRPolicy escrow;
    for (const auto& party : parties) escrow.keys.push_back(party.pub);
    for (const uint32_t height : {1U, 16U, 17U, 100'000U, 499'999'999U}) {
        escrow.height = height;
        for (const P2MRPolicy& policy : {escrow, P2MRPolicy{.keys = {parties[0].pub}, .nonce = uint256::ONE}}) {
            FlatSigningProvider keys, out;
            std::string error;
            const auto parsed{Parse(policy.ToString(), keys, error)};
            BOOST_REQUIRE_MESSAGE(parsed.size() == 1, error);
            BOOST_CHECK_EQUAL(parsed[0]->ToString(), policy.ToString() + "#" + GetDescriptorChecksum(policy.ToString()));
            BOOST_CHECK(parsed[0]->IsSolvable() && !parsed[0]->IsRange());
            std::vector<CScript> scripts;
            BOOST_REQUIRE(parsed[0]->Expand(0, keys, scripts, out));
            BOOST_REQUIRE_EQUAL(scripts.size(), 1U);
            BOOST_CHECK(scripts[0] == GetScriptForP2MR(policy.GetRoot()));
            BOOST_CHECK_EQUAL(InferDescriptor(scripts[0], out)->ToString(), parsed[0]->ToString());
            BOOST_CHECK_EQUAL(InferDescriptor(scripts[0], keys)->IsSolvable(), false);
        }
    }
    escrow.height = 500'000'000;
    FlatSigningProvider keys;
    std::string error;
    BOOST_CHECK(Parse(escrow.ToString(), keys, error).empty());
    BOOST_CHECK(Parse("qmr()", keys, error).empty());
    BOOST_CHECK(Parse("qescrow(,,,,)", keys, error).empty());
}

BOOST_AUTO_TEST_CASE(psbt_fields)
{
    const std::vector<Party> parties{Party{1}, Party{2}, Party{3}, Party{4}};
    P2MRPolicy policy;
    for (const auto& party : parties) policy.keys.push_back(party.pub);
    policy.height = 500;
    const CScript script{GetScriptForP2MR(policy.GetRoot())};
    CMutableTransaction tx;
    tx.vin.emplace_back(Txid::FromUint256(uint256::ONE), 0);
    tx.vout.emplace_back(1000, script);
    PartiallySignedTransaction psbt{tx};
    psbt.inputs[0].witness_utxo = CTxOut(2000, script);

    const auto round_trip{[](const PartiallySignedTransaction& in) {
        DataStream stream;
        stream << in;
        const auto bytes{stream.str()};
        PartiallySignedTransaction out;
        stream >> out;
        DataStream again;
        again << out;
        BOOST_CHECK(again.str() == bytes);
        return out;
    }};
    const auto sign{[&](PartiallySignedTransaction in, int party, bool with_policy) {
        FlatSigningProvider keys;
        if (with_policy) keys.p2mr_policies.emplace(policy.GetRoot(), policy);
        parties[party].AddTo(keys);
        const auto txdata{PrecomputePSBTData(in)};
        const auto result{SignPSBTInput(keys, in, 0, &txdata, std::nullopt, nullptr, /*finalize=*/true)};
        BOOST_CHECK(result == common::PSBTError::OK || result == common::PSBTError::INCOMPLETE);
        return round_trip(in);
    }};
    // The first signer knows the descriptor, the second only sees the PSBT.
    const auto first{sign(psbt, 0, true)};
    BOOST_CHECK_EQUAL(first.inputs[0].m_p2mr_leaves.size(), 8U);
    BOOST_CHECK_EQUAL(first.inputs[0].m_pq_sigs.size(), 2U); // with the seller and with the arbiter
    BOOST_CHECK(first.inputs[0].final_script_witness.IsNull());
    BOOST_CHECK(sign(first, 3, false).inputs[0].final_script_witness.IsNull());
    BOOST_CHECK(!sign(first, 2, false).inputs[0].final_script_witness.IsNull());
    // Signed separately, then merged
    auto merged{first};
    BOOST_CHECK(merged.Merge(sign(psbt, 1, true)));
    BOOST_CHECK(FinalizePSBT(merged));
    BOOST_CHECK(!merged.inputs[0].final_script_witness.IsNull());

    // Nothing that one party adds may stop the others, in whatever order it is merged.
    const auto seller{sign(psbt, 1, true)};
    const auto spoil{[&](int how) {
        auto evil{first};
        PSBTInput& input{evil.inputs[0]};
        const auto leaves{input.m_p2mr_leaves};
        switch (how) {
        case 0: // a wrong script under every right control block
            for (auto& [_, script] : input.m_p2mr_leaves) script.back() ^= 1;
            break;
        case 1: // right scripts under wrong control blocks as well
            for (const auto& [control, script] : leaves) {
                auto wrong{control};
                wrong.back() ^= 1;
                input.m_p2mr_leaves.emplace(wrong, script);
            }
            break;
        case 2:
            for (auto& [_, sig] : input.m_pq_sigs) sig.back() ^= 1;
            for (auto& [_, sig] : input.m_tap_script_sigs) sig.back() ^= 1;
            break;
        case 3: // of no valid size
            for (auto& [_, sig] : input.m_pq_sigs) sig.push_back(1);
            input.m_pq_sigs.emplace(std::make_pair(std::vector<unsigned char>(5, 7), uint256::ONE), std::vector<unsigned char>{1});
            break;
        case 4:
            input.final_script_witness.stack = {{1}, {2}};
            break;
        }
        return evil;
    }};
    for (int how{0}; how < 5; ++how) {
        const auto evil{spoil(how)};
        for (const auto& order : {std::vector{evil, first, seller}, std::vector{first, evil, seller}, std::vector{first, seller, evil}, std::vector{seller, evil, first}}) {
            PartiallySignedTransaction all;
            BOOST_REQUIRE(CombinePSBTs(all, order));
            all = round_trip(all);
            BOOST_CHECK_MESSAGE(FinalizePSBT(all), how);
        }
    }
}

BOOST_AUTO_TEST_CASE(record_checksums)
{
    const std::vector<unsigned char> slh(32, 3);
    PQAddressKey key{XOnlyPubKey{std::vector<unsigned char>(32, 1)}, std::vector<unsigned char>(1312, 2), uint256::ONE};
    const uint256 sum{key.Checksum(uint256::ONE, 0, 5, slh)};
    BOOST_CHECK(sum != key.Checksum(uint256::ZERO, 0, 5, slh));
    BOOST_CHECK(sum != key.Checksum(uint256::ONE, 1, 5, slh));
    BOOST_CHECK(sum != key.Checksum(uint256::ONE, 0, 6, slh));
    BOOST_CHECK(sum != key.Checksum(uint256::ONE, 0, 5, std::vector<unsigned char>(32, 4)));
    key.ml[700] ^= 1;
    BOOST_CHECK(sum != key.Checksum(uint256::ONE, 0, 5, slh));
    PQWalletMeta meta;
    meta.slh = slh;
    const uint256 before{meta.Checksum(uint256::ONE)};
    BOOST_CHECK(before != meta.Checksum(uint256::ZERO));
    meta.next[2] = 1;
    BOOST_CHECK(before != meta.Checksum(uint256::ONE));
}

BOOST_AUTO_TEST_CASE(seed_text)
{
    BOOST_CHECK(!PqScriptPubKeyMan::ParseSeedText(""));
    BOOST_CHECK(!PqScriptPubKeyMan::ParseSeedText("qgtmseed1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq"));
    BOOST_CHECK(!PqScriptPubKeyMan::ParseSeedText("bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr"));
}

BOOST_FIXTURE_TEST_CASE(used_addresses_survive_or_stop, LabWallet)
{
    // An address the wallet has not handed out yet is paid on chain. If the higher count
    // cannot be written, a restart would hand that paid address out again: stop instead.
    const auto wallet{Make()};
    PqScriptPubKeyMan* spkm{wallet->GetPqScriptPubKeyMan()};
    BOOST_REQUIRE(spkm);
    const auto first{spkm->GetNewDestination(OutputType::BECH32M)};
    BOOST_REQUIRE(first);
    const CScript given{GetScriptForDestination(*first)};
    std::optional<CScript> later;
    for (const CScript& script : spkm->GetScriptPubKeys()) {
        if (script != given) { later = script; break; }
    }
    BOOST_REQUIRE(later);
    GetMockableDatabase(*wallet).m_pass = false;
    BOOST_CHECK_THROW(spkm->MarkUnusedAddresses(*later), std::runtime_error);
    GetMockableDatabase(*wallet).m_pass = true;

    // With a working file the same thing is recorded.
    const auto again{Make()};
    PqScriptPubKeyMan* ok{again->GetPqScriptPubKeyMan()};
    std::optional<CScript> other;
    for (const CScript& script : ok->GetScriptPubKeys()) { other = script; break; }
    BOOST_REQUIRE(other);
    BOOST_CHECK(!ok->MarkUnusedAddresses(*other).empty());
}

BOOST_FIXTURE_TEST_CASE(one_seed_per_wallet_file, LabWallet)
{
    bilingual_str error;
    std::vector<bilingual_str> warnings;
    const auto a{Make()};
    const auto b{Make()};
    MockableData records{GetMockableDatabase(*a).m_records};
    {
        // The control: the records of one wallet load.
        CWallet alone(nullptr, "", CreateMockableWalletDatabase(records));
        BOOST_CHECK(alone.PopulateWalletFromDB(error, warnings) == DBErrors::LOAD_OK);
    }
    // Add the post-quantum records of a second wallet, as a damaged or edited file would have them.
    for (const auto& [key, value] : GetMockableDatabase(*b).m_records) {
        DataStream s{key};
        std::string type;
        s >> type;
        if (type.starts_with("pq")) records.emplace(key, value);
    }
    CWallet both(nullptr, "", CreateMockableWalletDatabase(records));
    ASSERT_DEBUG_LOG("more than one post-quantum seed");
    BOOST_CHECK(both.PopulateWalletFromDB(error, warnings) == DBErrors::CORRUPT);
}

BOOST_AUTO_TEST_SUITE_END()
} // namespace wallet
