// Copyright (c) 2026 The pq-softfork prototype authors
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// Unit tests for BIP-360 P2MR, post-quantum signature opcodes and SCRIPT_VERIFY_PQ_REQUIRED.

#include <core_io.h>
#include <hash.h>
#include <primitives/transaction.h>
#include <script/interpreter.h>
#include <script/pqsig.h>
#include <script/script.h>
#include <script/script_error.h>
#include <script/sigcache.h>
#include <pubkey.h>
#include <key.h>
#include <random.h>
#include <util/time.h>
#include <tinyformat.h>
#include <test/data/bip360_p2mr_construction.json.h>
#include <test/data/bip360_p2mr_spending.json.h>
#include <test/data/p2mr_pq_vectors.json.h>
#include <test/util/setup_common.h>
#include <univalue.h>
#include <util/strencodings.h>
#include <util/string.h>

#include <boost/test/unit_test.hpp>

#include <chrono>
#include <cstdlib>
#include <map>
#include <string>
#include <tuple>
#include <vector>

namespace {

script_verify_flags ParseFlags(const std::string& s)
{
    script_verify_flags flags{SCRIPT_VERIFY_NONE};
    const auto& names = ScriptFlagNamesToEnum();
    for (const auto& w : util::SplitString(s, ',')) {
        BOOST_REQUIRE_MESSAGE(names.contains(w), "unknown flag " << w);
        flags |= names.at(w);
    }
    return flags;
}

const std::map<std::string, ScriptError> ERRORS{
    {"OK", SCRIPT_ERR_OK},
    {"PQ_SIG", SCRIPT_ERR_PQ_SIG},
    {"OP_RETURN", SCRIPT_ERR_OP_RETURN},
    {"PQ_SIG_SIZE", SCRIPT_ERR_PQ_SIG_SIZE},
    {"PQ_PUBKEY_SIZE", SCRIPT_ERR_PQ_PUBKEY_SIZE},
    {"P2MR_STACK_SIZE", SCRIPT_ERR_P2MR_STACK_SIZE},
    {"P2MR_WRONG_CONTROL_SIZE", SCRIPT_ERR_P2MR_WRONG_CONTROL_SIZE},
    {"P2MR_CONTROL_PARITY", SCRIPT_ERR_P2MR_CONTROL_PARITY},
    {"WITNESS_PROGRAM_MISMATCH", SCRIPT_ERR_WITNESS_PROGRAM_MISMATCH},
    {"PUSH_SIZE", SCRIPT_ERR_PUSH_SIZE},
    {"TAPSCRIPT_VALIDATION_WEIGHT", SCRIPT_ERR_TAPSCRIPT_VALIDATION_WEIGHT},
    {"PQ_LARGE_ELEMENT", SCRIPT_ERR_PQ_LARGE_ELEMENT},
};

struct Spend {
    CMutableTransaction tx;
    std::vector<CTxOut> spent;
};

ScriptError Verify(const Spend& s, script_verify_flags flags, unsigned int in = 0)
{
    PrecomputedTransactionData txdata;
    txdata.Init(s.tx, std::vector<CTxOut>{s.spent});
    MutableTransactionSignatureChecker checker(&s.tx, in, s.spent[in].nValue, txdata, MissingDataBehavior::ASSERT_FAIL);
    ScriptError err{SCRIPT_ERR_UNKNOWN_ERROR};
    VerifyScript(s.tx.vin[in].scriptSig, s.spent[in].scriptPubKey, &s.tx.vin[in].scriptWitness, flags, checker, &err);
    return err;
}

uint256 P2MRSighash(const Spend& s, const CScript& leaf, uint8_t hash_type, uint8_t key_version)
{
    PrecomputedTransactionData txdata;
    txdata.Init(s.tx, std::vector<CTxOut>{s.spent}, /*force=*/true);
    ScriptExecutionData execdata;
    execdata.m_annex_init = true;
    execdata.m_annex_present = false;
    execdata.m_tapleaf_hash = ComputeTapleafHash(TAPROOT_LEAF_TAPSCRIPT, leaf);
    execdata.m_tapleaf_hash_init = true;
    execdata.m_codeseparator_pos = 0xFFFFFFFF;
    execdata.m_codeseparator_pos_init = true;
    uint256 h;
    BOOST_REQUIRE(SignatureHashSchnorr(h, execdata, s.tx, 0, hash_type, SigVersion::TAPSCRIPT, txdata, MissingDataBehavior::FAIL, key_version));
    return h;
}

const opcodetype CHECKSIG_OP[] = {OP_CHECKMLSIG, OP_CHECKSLHSIG};
const opcodetype CHECKSIGVERIFY_OP[] = {OP_CHECKMLSIGVERIFY, OP_CHECKSLHSIGVERIFY};
const PQScheme SCHEMES_ALL[] = {PQScheme::MLDSA44, PQScheme::SLHDSA_SHA2_128S};
const script_verify_flags PQ_FLAGS = SCRIPT_VERIFY_P2SH | SCRIPT_VERIFY_WITNESS | SCRIPT_VERIFY_TAPROOT | SCRIPT_VERIFY_P2MR | SCRIPT_VERIFY_P2MR_PQSIG;

using Bytes = std::vector<unsigned char>;

struct PQKey {
    PQScheme scheme;
    Bytes pk, sk;
    explicit PQKey(PQScheme sch) : scheme(sch), sk(GetPQSchemeInfo(sch).seckey_size)
    {
        const auto seed{m_rng.randbytes(GetPQSchemeInfo(sch).seed_size)};
        BOOST_REQUIRE(PQKeyFromSeed(sch, seed, pk, sk));
    }
    Bytes Sign(const uint256& msg) const
    {
        Bytes sig;
        BOOST_REQUIRE(PQSign(scheme, msg, sk, pk, m_rng.randbytes(32), sig));
        return sig;
    }
    static inline FastRandomContext m_rng{/*fDeterministic=*/true};
};

/** A one-input spend of a depth-1 P2MR tree {leaf, OP_RETURN}. */
struct P2MRSpend {
    Spend s;
    CScript leaf;
    Bytes control;
    explicit P2MRSpend(const CScript& leaf_in) : leaf(leaf_in)
    {
        const CScript other_leaf = CScript() << OP_RETURN;
        const uint256 k_leaf = ComputeTapleafHash(TAPROOT_LEAF_TAPSCRIPT, leaf);
        const uint256 k_other = ComputeTapleafHash(TAPROOT_LEAF_TAPSCRIPT, other_leaf);
        const uint256 root = ComputeTapbranchHash(k_leaf, k_other);
        control = {static_cast<unsigned char>(TAPROOT_LEAF_TAPSCRIPT | 1)};
        control.insert(control.end(), k_other.begin(), k_other.end());
        s.tx.version = 2;
        s.tx.vin.emplace_back(COutPoint(Txid::FromUint256(uint256::ONE), 0));
        s.tx.vout.emplace_back(49'990'000, CScript() << OP_TRUE);
        s.spent.emplace_back(50'000'000, CScript() << OP_2 << Bytes(root.begin(), root.end()));
    }
    uint256 Sighash(PQScheme sch, uint8_t hash_type = SIGHASH_DEFAULT, std::optional<uint8_t> key_version = std::nullopt) const
    {
        return P2MRSighash(s, leaf, hash_type, key_version.value_or(static_cast<uint8_t>(sch)));
    }
    void SetStack(std::vector<Bytes> init)
    {
        init.emplace_back(leaf.begin(), leaf.end());
        init.push_back(control);
        s.tx.vin[0].scriptWitness.stack = std::move(init);
    }
    ScriptError Run(script_verify_flags flags = PQ_FLAGS) const { return Verify(s, flags); }
};

} // namespace

BOOST_FIXTURE_TEST_SUITE(p2mr_pq_tests, BasicTestingSetup)

BOOST_AUTO_TEST_CASE(key_generation)
{
    for (PQScheme sch : SCHEMES_ALL) {
        const auto& info{GetPQSchemeInfo(sch)};
        Bytes seed(info.seed_size, 7), pk1, pk2, pk3, sk(info.seckey_size);
        BOOST_REQUIRE(PQKeyFromSeed(sch, seed, pk1, sk));
        BOOST_REQUIRE(PQKeyFromSeed(sch, seed, pk2, sk));
        seed.back() ^= 1;
        BOOST_REQUIRE(PQKeyFromSeed(sch, seed, pk3, sk));
        BOOST_CHECK(pk1 == pk2);
        BOOST_CHECK(pk1 != pk3);
        BOOST_CHECK_EQUAL(pk1.size(), info.pubkey_size);
        BOOST_CHECK(!PQKeyFromSeed(sch, std::span{seed}.first(seed.size() - 1), pk1, sk));
        // A key that does not belong to the public key must not give a signature.
        Bytes sig;
        BOOST_CHECK(!PQSign(sch, uint256::ONE, sk, pk2, Bytes(32, 1), sig) && sig.empty());
    }
    BOOST_CHECK(PQSchemeFromOpcode(OP_CHECKSIG) == std::nullopt);
    BOOST_CHECK(PQSchemeFromOpcode(0xd6) == std::nullopt);
    BOOST_CHECK(*PQSchemeFromOpcode(OP_CHECKSLHSIGADD) == PQScheme::SLHDSA_SHA2_128S);
}

// SCRIPT_VERIFY_PQ_REQUIRED: nothing can be spent without a valid post-quantum signature.
BOOST_AUTO_TEST_CASE(pq_signature_is_required)
{
    const script_verify_flags strict{PQ_FLAGS | SCRIPT_VERIFY_PQ_REQUIRED};
    const CKey ec{GenerateRandomKey()};
    const Bytes ecpk{ToByteVector(XOnlyPubKey{ec.GetPubKey()})};
    const auto schnorr = [&](const P2MRSpend& sp) {
        Bytes sig(64);
        BOOST_REQUIRE(ec.SignSchnorr(P2MRSighash(sp.s, sp.leaf, SIGHASH_DEFAULT, 0), sig, nullptr, uint256{}));
        return sig;
    };
    PQKey ml(PQScheme::MLDSA44), slh(PQScheme::SLHDSA_SHA2_128S);
    const auto check = [&](const CScript& leaf, auto make_stack, ScriptError loose, ScriptError tight) {
        P2MRSpend sp(leaf);
        sp.SetStack(make_stack(sp));
        BOOST_CHECK_EQUAL(ScriptErrorString(sp.Run(PQ_FLAGS)), ScriptErrorString(loose));
        BOOST_CHECK_EQUAL(ScriptErrorString(sp.Run(strict)), ScriptErrorString(tight));
    };
    using Stack = std::vector<Bytes>;
    // Leaves without any post-quantum signature.
    check(CScript() << OP_TRUE, [](const auto&) { return Stack{}; }, SCRIPT_ERR_OK, SCRIPT_ERR_PQ_REQUIRED);
    check(CScript() << ecpk << OP_CHECKSIG, [&](const auto& sp) { return Stack{schnorr(sp)}; }, SCRIPT_ERR_OK, SCRIPT_ERR_TAPSCRIPT_VALIDATION_WEIGHT);
    // The same with enough witness bytes to pay for the Schnorr check.
    check(CScript() << OP_2DROP << ecpk << OP_CHECKSIG, [&](const auto& sp) { return Stack{schnorr(sp), Bytes(400, 1), Bytes(400, 1)}; }, SCRIPT_ERR_OK, SCRIPT_ERR_PQ_REQUIRED);
    check(CScript() << static_cast<opcodetype>(0xd6), [](const auto&) { return Stack{}; }, SCRIPT_ERR_OK, SCRIPT_ERR_PQ_REQUIRED);
    // An empty or unexecuted check does not count, and OP_SUCCESSx next to one does not help.
    check(CScript() << ml.pk << OP_CHECKMLSIG << OP_NOT, [](const auto&) { return Stack{{}}; }, SCRIPT_ERR_OK, SCRIPT_ERR_PQ_REQUIRED);
    check(CScript() << OP_0 << OP_IF << ml.pk << OP_CHECKMLSIG << OP_ELSE << OP_1 << OP_ENDIF, [](const auto&) { return Stack{}; }, SCRIPT_ERR_OK, SCRIPT_ERR_PQ_REQUIRED);
    check(CScript() << ml.pk << OP_CHECKMLSIG << static_cast<opcodetype>(0xd6), [](const auto&) { return Stack{}; }, SCRIPT_ERR_OK, SCRIPT_ERR_PQ_REQUIRED);
    // The two wallet leaves: everyday (ML-DSA and Schnorr) and emergency (SLH-DSA).
    const CScript everyday{CScript() << ecpk << OP_CHECKSIGVERIFY << ml.pk << OP_CHECKMLSIG};
    const auto ml_sig = [&](const P2MRSpend& sp) { return ml.Sign(sp.Sighash(PQScheme::MLDSA44)); };
    check(everyday, [&](const auto& sp) { return Stack{ml_sig(sp), schnorr(sp)}; }, SCRIPT_ERR_OK, SCRIPT_ERR_OK);
    check(everyday, [&](const auto& sp) { return Stack{{}, schnorr(sp)}; }, SCRIPT_ERR_EVAL_FALSE, SCRIPT_ERR_EVAL_FALSE);
    check(everyday, [&](const auto& sp) { return Stack{ml_sig(sp), {}}; }, SCRIPT_ERR_CHECKSIGVERIFY, SCRIPT_ERR_CHECKSIGVERIFY);
    check(CScript() << slh.pk << OP_CHECKSLHSIG, [&](const auto& sp) { return Stack{slh.Sign(sp.Sighash(PQScheme::SLHDSA_SHA2_128S))}; }, SCRIPT_ERR_OK, SCRIPT_ERR_OK);

    // Unknown leaf version.
    {
        P2MRSpend sp(CScript() << OP_TRUE);
        const uint8_t version{0xc2};
        const uint256 root{ComputeTapleafHash(version, sp.leaf)};
        sp.control = {static_cast<unsigned char>(version | 1)};
        sp.s.spent[0].scriptPubKey = CScript() << OP_2 << ToByteVector(root);
        sp.SetStack({});
        BOOST_CHECK_EQUAL(sp.Run(PQ_FLAGS), SCRIPT_ERR_OK);
        BOOST_CHECK_EQUAL(sp.Run(strict), SCRIPT_ERR_PQ_REQUIRED);
    }
    // The flag must not pass anything when the flags it builds on are missing.
    {
        P2MRSpend sp(everyday);
        sp.SetStack({ml_sig(sp), schnorr(sp)});
        BOOST_CHECK_EQUAL(sp.Run(strict), SCRIPT_ERR_OK);
        for (const script_verify_flags missing : {script_verify_flags{SCRIPT_VERIFY_WITNESS}, script_verify_flags{SCRIPT_VERIFY_P2MR}, script_verify_flags{SCRIPT_VERIFY_P2MR_PQSIG}}) {
            BOOST_CHECK_EQUAL(sp.Run(strict & ~missing), SCRIPT_ERR_PQ_REQUIRED);
        }
        sp.SetStack({});
        BOOST_CHECK_EQUAL(sp.Run(strict & ~script_verify_flags{SCRIPT_VERIFY_P2MR}), SCRIPT_ERR_PQ_REQUIRED);
    }
    // Every other output type.
    for (const CScript& spk : {CScript() << OP_TRUE, CScript() << OP_1 << ecpk, CScript() << OP_0 << Bytes(20, 1), CScript() << OP_3 << Bytes(32, 1), CScript() << OP_2 << Bytes(31, 1)}) {
        P2MRSpend sp(CScript() << OP_TRUE);
        sp.s.spent[0].scriptPubKey = spk;
        BOOST_CHECK_EQUAL(sp.Run(strict), SCRIPT_ERR_PQ_REQUIRED);
    }
}

// Construction vectors of BIP-360 (bip-0360/ref-impl/common/tests/data/p2mr_construction.json).
BOOST_AUTO_TEST_CASE(bip360_construction_vectors)
{
    UniValue root;
    BOOST_REQUIRE(root.read(json_tests::bip360_p2mr_construction));
    int trees{0};
    const auto leaf_hash = [](const UniValue& n) {
        return ComputeTapleafHash(n["leafVersion"].getInt<int>(), ParseHex(n["script"].get_str()));
    };
    const auto build = [&](auto&& self, const UniValue& n) -> uint256 {
        if (n.isObject()) return leaf_hash(n);
        if (n.size() == 1) return self(self, n[0]);
        BOOST_REQUIRE_EQUAL(n.size(), 2U);
        return ComputeTapbranchHash(self(self, n[0]), self(self, n[1]));
    };
    for (const UniValue& v : root["test_vectors"].getValues()) {
        if (v["expected"].exists("error")) continue; // construction errors of a wallet API
        const uint256 r{build(build, v["given"]["scriptTree"])};
        BOOST_CHECK_MESSAGE(HexStr(CScript() << OP_2 << ToByteVector(r)) == v["expected"]["scriptPubKey"].get_str(), v["id"].get_str());
        ++trees;
    }
    BOOST_CHECK_EQUAL(trees, 7);
}

// Spending vectors of BIP-360 (p2mr_spending.json), valid and invalid.
BOOST_AUTO_TEST_CASE(bip360_spending_vectors)
{
    UniValue root;
    BOOST_REQUIRE(root.read(json_tests::bip360_p2mr_spending));
    const auto output = [](const UniValue& u) {
        const auto spk{ParseHex(u["scriptPubKey"].get_str())};
        return CTxOut(u["amountSats"].getInt<int64_t>(), CScript(spk.begin(), spk.end()));
    };
    const std::map<std::string, ScriptError> errors{
        {"invalid signature", SCRIPT_ERR_SCHNORR_SIG},
        {"witness program mismatch", SCRIPT_ERR_WITNESS_PROGRAM_MISMATCH},
        {"invalid control byte", SCRIPT_ERR_P2MR_CONTROL_PARITY},
        {"fewer than two witness elements", SCRIPT_ERR_P2MR_STACK_SIZE},
        {"annex with fewer than two remaining witness elements", SCRIPT_ERR_P2MR_STACK_SIZE},
        {"invalid control block size", SCRIPT_ERR_P2MR_WRONG_CONTROL_SIZE},
        {"empty witness", SCRIPT_ERR_P2MR_STACK_SIZE},
        {"invalid hash type", SCRIPT_ERR_SCHNORR_SIG_HASHTYPE},
        {"missing signature", SCRIPT_ERR_INVALID_STACK_OPERATION},
    };
    size_t inputs{0};
    for (const UniValue& v : root["scriptPathSpending"].getValues()) {
        Spend s;
        BOOST_REQUIRE(DecodeHexTx(s.tx, v["auxiliary"]["fullySignedTx"].get_str()));
        for (const UniValue& u : v["given"]["utxosSpent"].getValues()) s.spent.push_back(output(u));
        BOOST_REQUIRE_EQUAL(s.tx.vin.size(), s.spent.size());
        for (unsigned int i = 0; i < s.tx.vin.size(); ++i, ++inputs) {
            BOOST_CHECK_MESSAGE(Verify(s, PQ_FLAGS, i) == SCRIPT_ERR_OK, "input " << i);
            // None of them has a post-quantum signature, so our chain must refuse every one.
            // Those with a Schnorr signature are too short to pay for it and fail before the last check.
            const ScriptError err{Verify(s, PQ_FLAGS | SCRIPT_VERIFY_PQ_REQUIRED, i)};
            BOOST_CHECK_MESSAGE(err == SCRIPT_ERR_PQ_REQUIRED || err == SCRIPT_ERR_TAPSCRIPT_VALIDATION_WEIGHT, ScriptErrorString(err));
        }
    }
    BOOST_CHECK_EQUAL(inputs, 12U);
    BOOST_CHECK_EQUAL(root["invalidSpending"].size(), 11U);
    for (const UniValue& v : root["invalidSpending"].getValues()) {
        Spend s;
        BOOST_REQUIRE(DecodeHexTx(s.tx, v["given"]["rawTx"].get_str()));
        s.spent.push_back(output(v["given"]["utxoSpent"]));
        const ScriptError err{Verify(s, PQ_FLAGS)};
        BOOST_CHECK_MESSAGE(err == errors.at(v["expected"]["error"].get_str()), v["id"].get_str() << ": " << ScriptErrorString(err));
    }
}

BOOST_AUTO_TEST_CASE(json_vectors)
{
    UniValue root;
    BOOST_REQUIRE(root.read(json_tests::p2mr_pq_vectors));
    const UniValue& vecs = root["vectors"];
    BOOST_REQUIRE(vecs.size() > 0);
    int checked_sighash = 0;
    for (size_t i = 0; i < vecs.size(); ++i) {
        const UniValue& v = vecs[i];
        const std::string id = v["id"].get_str();
        CMutableTransaction mtx;
        BOOST_REQUIRE_MESSAGE(DecodeHexTx(mtx, v["tx"].get_str()), id);
        Spend s{mtx, {}};
        const auto spk_bytes = ParseHex(v["scriptPubKey"].get_str());
        s.spent.emplace_back(v["spent_amount"].getInt<int64_t>(), CScript(spk_bytes.begin(), spk_bytes.end()));
        const ScriptError expected = ERRORS.at(v["expected"].get_str());
        const ScriptError got = Verify(s, ParseFlags(v["flags"].get_str()));
        BOOST_CHECK_MESSAGE(got == expected, id << ": expected " << ScriptErrorString(expected) << ", got " << ScriptErrorString(got));
        // Independent re-derivation of the signed message (Python framework vs C++ consensus code)
        if (v.exists("sighash")) {
            const auto leaf_bytes = ParseHex(v["leaf_script"].get_str());
            const uint256 h = P2MRSighash(s, CScript(leaf_bytes.begin(), leaf_bytes.end()), v["hash_type"].getInt<int>(), v["key_version"].getInt<int>());
            BOOST_CHECK_MESSAGE(HexStr(h) == v["sighash"].get_str(), id << ": sighash mismatch");
            ++checked_sighash;
        }
    }
    BOOST_CHECK_EQUAL(checked_sighash, 4);
}

// ---------------------------------------------------------------------------
// Limits and encodings
// ---------------------------------------------------------------------------

// encoding strictness. Every one of these must be rejected by PQVerify. If a library
// upgrade ever relaxed one of them, consensus would silently change; these tests pin it.
BOOST_AUTO_TEST_CASE(encoding_strictness_negative_vectors)
{
    const uint256 msg{uint256::ONE};
    for (PQScheme sch : SCHEMES_ALL) {
        const auto& info = GetPQSchemeInfo(sch);
        PQKey key(sch);
        const Bytes sig = key.Sign(msg);
        BOOST_REQUIRE_EQUAL(sig.size(), info.sig_size);
        BOOST_CHECK(PQVerify(sch, msg, sig, key.pk));
        // Wrong message / truncated / extended / empty
        BOOST_CHECK(!PQVerify(sch, uint256::ZERO, sig, key.pk));
        BOOST_CHECK(!PQVerify(sch, msg, Bytes(sig.begin(), sig.end() - 1), key.pk));
        Bytes ext = sig; ext.push_back(0);
        BOOST_CHECK(!PQVerify(sch, msg, ext, key.pk));
        BOOST_CHECK(!PQVerify(sch, msg, {}, key.pk));
        BOOST_CHECK(!PQVerify(sch, msg, sig, Bytes(key.pk.begin(), key.pk.end() - 1)));
        // Every single-bit flip of the signature in a sample of positions (all for the
        // header and the last 64 bytes, where padding / hint counts live) must fail.
        FastRandomContext rng{/*fDeterministic=*/true};
        std::vector<size_t> positions;
        for (size_t i = 0; i < 8; ++i) positions.push_back(i);
        for (size_t i = sig.size() - 64; i < sig.size(); ++i) positions.push_back(i);
        for (int i = 0; i < 64; ++i) positions.push_back(rng.randrange(sig.size()));
        for (size_t pos : positions) {
            for (int bit = 0; bit < 8; ++bit) {
                Bytes m = sig;
                m[pos] ^= (1 << bit);
                BOOST_CHECK_MESSAGE(!PQVerify(sch, msg, m, key.pk), info.name << " bit flip accepted at byte " << pos << " bit " << bit);
            }
        }
        // Public key bit flips (sample) must fail.
        for (int i = 0; i < 32; ++i) {
            Bytes pk = key.pk;
            pk[rng.randrange(pk.size())] ^= (1 << rng.randrange(8));
            BOOST_CHECK(!PQVerify(sch, msg, sig, pk));
        }
    }
    // ML-DSA-44: the final K=4 bytes of the hint encoding are cumulative counts; making
    // them non-monotonic or exceeding omega (80) is a malformed hint and must fail.
    {
        PQKey key(PQScheme::MLDSA44);
        const Bytes sig = key.Sign(msg);
        Bytes m = sig;
        m[m.size() - 1] = 81; // > omega
        BOOST_CHECK(!PQVerify(PQScheme::MLDSA44, msg, m, key.pk));
        m = sig;
        m[m.size() - 4] = 80; m[m.size() - 3] = 0; // non-monotonic counts
        BOOST_CHECK(!PQVerify(PQScheme::MLDSA44, msg, m, key.pk));
    }
}

// Limits that only the post-quantum chain has: 201 opcodes per script and 700 weight per Schnorr signature.
BOOST_AUTO_TEST_CASE(pq_chain_script_cost_limits)
{
    const script_verify_flags chain{PQ_FLAGS | SCRIPT_VERIFY_PQ_REQUIRED};
    PQKey key(PQScheme::MLDSA44);
    for (const int ops : {201, 202}) {
        for (const bool executed : {true, false}) {
            CScript leaf;
            const int fill{ops - (executed ? 1 : 3)}; // the rest is OP_CHECKMLSIG, OP_IF and OP_ENDIF
            if (!executed) leaf << OP_0 << OP_IF;
            for (int i = 0; i < fill; ++i) leaf << OP_NOP;
            if (!executed) leaf << OP_ENDIF;
            leaf << key.pk << OP_CHECKMLSIG;
            P2MRSpend sp(leaf);
            sp.SetStack({key.Sign(sp.Sighash(PQScheme::MLDSA44))});
            BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_OK);
            BOOST_CHECK_EQUAL(sp.Run(chain), ops <= 201 ? SCRIPT_ERR_OK : SCRIPT_ERR_OP_COUNT);
        }
    }
    const CKey ec{GenerateRandomKey()};
    for (const int n : {4, 5}) {
        CScript leaf;
        leaf << ToByteVector(XOnlyPubKey{ec.GetPubKey()});
        for (int i = 0; i < n; ++i) leaf << OP_2DUP << OP_CHECKSIGVERIFY;
        leaf << OP_2DROP << key.pk << OP_CHECKMLSIG;
        P2MRSpend sp(leaf);
        Bytes ssig(64);
        BOOST_REQUIRE(ec.SignSchnorr(P2MRSighash(sp.s, leaf, SIGHASH_DEFAULT, 0), ssig, nullptr, uint256{}));
        sp.SetStack({key.Sign(sp.Sighash(PQScheme::MLDSA44)), ssig});
        const int64_t budget = GetSerializeSize(sp.s.tx.vin[0].scriptWitness.stack) + VALIDATION_WEIGHT_OFFSET;
        BOOST_REQUIRE_EQUAL(budget >= n * 700 + 1000, n == 4);
        BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_OK);
        BOOST_CHECK_EQUAL(sp.Run(chain), n == 4 ? SCRIPT_ERR_OK : SCRIPT_ERR_TAPSCRIPT_VALIDATION_WEIGHT);
    }
    // The exact weight of each scheme: a budget equal to the cost passes, one less does not.
    for (const auto& [scheme, n, cost] : {std::tuple{PQScheme::MLDSA44, 5, 1000 + 5 * 700}, std::tuple{PQScheme::SLHDSA_SHA2_128S, 2, 7300 + 2 * 700}}) {
        PQKey pq(scheme);
        CScript leaf;
        leaf << OP_DROP << ToByteVector(XOnlyPubKey{ec.GetPubKey()});
        for (int i = 0; i < n; ++i) leaf << OP_2DUP << OP_CHECKSIGVERIFY;
        leaf << OP_2DROP << pq.pk << (scheme == PQScheme::MLDSA44 ? OP_CHECKMLSIG : OP_CHECKSLHSIG);
        P2MRSpend sp(leaf);
        Bytes ssig(64);
        BOOST_REQUIRE(ec.SignSchnorr(P2MRSighash(sp.s, leaf, SIGHASH_DEFAULT, 0), ssig, nullptr, uint256{}));
        const Bytes pqsig{pq.Sign(sp.Sighash(scheme))};
        const auto budget = [&](size_t pad) {
            sp.SetStack({pqsig, ssig, Bytes(pad, 1)});
            return int64_t(GetSerializeSize(sp.s.tx.vin[0].scriptWitness.stack)) + VALIDATION_WEIGHT_OFFSET;
        };
        const int64_t pad{300 + cost - budget(300)};
        BOOST_REQUIRE(pad > 253);
        BOOST_REQUIRE_EQUAL(budget(pad), cost);
        BOOST_CHECK_EQUAL(sp.Run(chain), SCRIPT_ERR_OK);
        BOOST_REQUIRE_EQUAL(budget(pad - 1), cost - 1);
        BOOST_CHECK_EQUAL(sp.Run(chain), SCRIPT_ERR_TAPSCRIPT_VALIDATION_WEIGHT);
    }
    // SLH-DSA with Schnorr must be spendable without padding, even in a tree of one leaf.
    {
        PQKey pq(PQScheme::SLHDSA_SHA2_128S);
        const CScript leaf{CScript() << ToByteVector(XOnlyPubKey{ec.GetPubKey()}) << OP_CHECKSIGVERIFY << pq.pk << OP_CHECKSLHSIG};
        P2MRSpend sp(leaf);
        Bytes ssig(64);
        BOOST_REQUIRE(ec.SignSchnorr(P2MRSighash(sp.s, leaf, SIGHASH_DEFAULT, 0), ssig, nullptr, uint256{}));
        sp.SetStack({pq.Sign(sp.Sighash(PQScheme::SLHDSA_SHA2_128S)), ssig});
        BOOST_CHECK_EQUAL(sp.Run(chain), SCRIPT_ERR_OK);
    }
}

// elements > 520 bytes may not be duplicated or hashed in PQ leaves.
BOOST_AUTO_TEST_CASE(large_element_copy_and_hash_ban)
{
    for (size_t i = 0; i < 2; ++i) {
        const PQScheme sch = SCHEMES_ALL[i];
        PQKey key(sch);
        // Baseline: <pk> CHECKSIG works.
        {
            P2MRSpend sp(CScript() << key.pk << CHECKSIG_OP[i]);
            sp.SetStack({key.Sign(sp.Sighash(sch))});
            BOOST_CHECK_EQUAL(ScriptErrorString(sp.Run()), ScriptErrorString(SCRIPT_ERR_OK));
        }
        // Signature re-use attack: OP_2DUP <sigcheckverify> repeated (one sig in the witness, many checks).
        if (key.pk.size() <= MAX_SCRIPT_ELEMENT_SIZE) {
            // SLH-DSA: pubkey is small, the 7856-byte signature is the large element.
            P2MRSpend sp(CScript() << key.pk << OP_2DUP << CHECKSIGVERIFY_OP[i] << CHECKSIG_OP[i]);
            sp.SetStack({key.Sign(sp.Sighash(sch))});
            BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_PQ_LARGE_ELEMENT);
        } else {
            P2MRSpend sp(CScript() << OP_DUP << key.pk << CHECKSIGVERIFY_OP[i] << key.pk << CHECKSIG_OP[i]);
            sp.SetStack({key.Sign(sp.Sighash(sch))});
            BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_PQ_LARGE_ELEMENT);
        }
        // Hashing a large element: <big> OP_SHA256 OP_DROP, then a valid check.
        for (size_t big_size : {size_t{520}, size_t{521}, size_t{8000}}) {
            P2MRSpend sp(CScript() << OP_SHA256 << OP_DROP << key.pk << CHECKSIG_OP[i]);
            sp.SetStack({key.Sign(sp.Sighash(sch)), Bytes(big_size, 0x42)});
            BOOST_CHECK_EQUAL(sp.Run(), big_size <= MAX_SCRIPT_ELEMENT_SIZE ? SCRIPT_ERR_OK : SCRIPT_ERR_PQ_LARGE_ELEMENT);
        }
        // OP_PICK / OP_OVER / OP_3DUP / OP_TUCK / OP_IFDUP / OP_HASH256 of a large element.
        for (opcodetype op : {OP_OVER, OP_3DUP, OP_TUCK, OP_IFDUP, OP_HASH256, OP_HASH160, OP_RIPEMD160, OP_SHA1, OP_2OVER}) {
            CScript leaf;
            if (op == OP_2OVER) leaf << OP_1 << OP_1 << OP_2OVER; else if (op == OP_OVER) leaf << OP_1 << OP_OVER; else leaf << op;
            leaf << OP_1 << key.pk << CHECKSIG_OP[i];
            P2MRSpend sp(leaf);
            sp.SetStack({Bytes(600, 1), Bytes(600, 1), Bytes(600, 1)});
            BOOST_CHECK_MESSAGE(sp.Run() == SCRIPT_ERR_PQ_LARGE_ELEMENT, GetOpName(op));
        }
        {
            P2MRSpend sp(CScript() << OP_1 << OP_PICK << OP_1 << key.pk << CHECKSIG_OP[i]);
            sp.SetStack({Bytes(600, 1), Bytes(10, 1)});
            BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_PQ_LARGE_ELEMENT);
        }
        // Moving, dropping and sizing a large element is fine.
        {
            P2MRSpend sp(CScript() << OP_SIZE << OP_DROP << OP_TOALTSTACK << OP_FROMALTSTACK << OP_DROP << key.pk << CHECKSIG_OP[i]);
            sp.SetStack({key.Sign(sp.Sighash(sch)), Bytes(4000, 7)});
            BOOST_CHECK_EQUAL(ScriptErrorString(sp.Run()), ScriptErrorString(SCRIPT_ERR_OK));
        }
    }
}

// the 8000-byte limit only applies to leaves that contain PQ opcodes, and only with PQSIG active.
BOOST_AUTO_TEST_CASE(element_size_limit_scoping)
{
    PQKey key(PQScheme::MLDSA44);
    // Non-PQ P2MR leaf: 521-byte witness element fails, 520 ok.
    for (size_t n : {size_t{520}, size_t{521}}) {
        P2MRSpend sp(CScript() << OP_DROP << OP_1);
        sp.SetStack({Bytes(n, 1)});
        BOOST_CHECK_EQUAL(sp.Run(), n <= MAX_SCRIPT_ELEMENT_SIZE ? SCRIPT_ERR_OK : SCRIPT_ERR_PUSH_SIZE);
    }
    // PQ leaf: 8000 ok, 8001 fails (witness element and script push).
    for (size_t n : {size_t{8000}, size_t{8001}}) {
        P2MRSpend sp(CScript() << OP_DROP << key.pk << OP_CHECKMLSIG);
        sp.SetStack({key.Sign(sp.Sighash(PQScheme::MLDSA44)), Bytes(n, 1)});
        BOOST_CHECK_EQUAL(sp.Run(), n <= MAX_PQ_SCRIPT_ELEMENT_SIZE ? SCRIPT_ERR_OK : SCRIPT_ERR_PUSH_SIZE);
        P2MRSpend sp2(CScript() << Bytes(n, 1) << OP_DROP << key.pk << OP_CHECKMLSIG);
        sp2.SetStack({key.Sign(sp2.Sighash(PQScheme::MLDSA44))});
        BOOST_CHECK_EQUAL(sp2.Run(), n <= MAX_PQ_SCRIPT_ELEMENT_SIZE ? SCRIPT_ERR_OK : SCRIPT_ERR_PUSH_SIZE);
    }
    // Same PQ leaf without PQSIG active: 0xd0 is OP_SUCCESS (policy: discouraged), no size checks reached.
    {
        P2MRSpend sp(CScript() << OP_DROP << key.pk << OP_CHECKMLSIG);
        sp.SetStack({Bytes(10, 1), Bytes(9000, 1)});
        BOOST_CHECK_EQUAL(sp.Run(PQ_FLAGS & ~SCRIPT_VERIFY_P2MR_PQSIG), SCRIPT_ERR_OK);
        BOOST_CHECK_EQUAL(sp.Run((PQ_FLAGS & ~SCRIPT_VERIFY_P2MR_PQSIG) | SCRIPT_VERIFY_DISCOURAGE_OP_SUCCESS), SCRIPT_ERR_DISCOURAGE_OP_SUCCESS);
    }
    // PQ opcodes are not PQ opcodes in Taproot (witness v1) leaves: still OP_SUCCESS there.
    BOOST_CHECK(IsOpSuccess(OP_CHECKMLSIG) && IsOpSuccess(OP_CHECKSLHSIGADD));
}

// sighash domain separation and hashtype handling.
BOOST_AUTO_TEST_CASE(sighash_domain_separation)
{
    for (size_t i = 0; i < 2; ++i) {
        const PQScheme sch = SCHEMES_ALL[i];
        PQKey key(sch);
        P2MRSpend sp(CScript() << key.pk << CHECKSIG_OP[i]);
        // A signature over the Schnorr (key_version 0) message, or another scheme's key_version, fails.
        for (uint8_t kv : {0, 1, 2, 3}) {
            sp.SetStack({key.Sign(sp.Sighash(sch, SIGHASH_DEFAULT, kv))});
            BOOST_CHECK_EQUAL(sp.Run(), kv == static_cast<uint8_t>(sch) ? SCRIPT_ERR_OK : SCRIPT_ERR_PQ_SIG);
        }
        // Explicit SIGHASH_ALL byte works; explicit SIGHASH_DEFAULT (0x00) and undefined types fail.
        Bytes sig = key.Sign(sp.Sighash(sch, SIGHASH_ALL));
        sig.push_back(SIGHASH_ALL);
        sp.SetStack({sig});
        BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_OK);
        Bytes sig0 = key.Sign(sp.Sighash(sch));
        sig0.push_back(SIGHASH_DEFAULT);
        sp.SetStack({sig0});
        BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_SCHNORR_SIG_HASHTYPE);
        Bytes sig4 = key.Sign(sp.Sighash(sch, SIGHASH_ALL));
        sig4.push_back(0x04);
        sp.SetStack({sig4});
        BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_SCHNORR_SIG_HASHTYPE);
        // A SIGHASH_ALL signature presented without its hashtype byte fails (it signed a different message).
        sp.SetStack({Bytes(sig.begin(), sig.end() - 1)});
        BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_PQ_SIG);
        // Two extra bytes: size error.
        Bytes sig2 = sig; sig2.push_back(SIGHASH_ALL);
        sp.SetStack({sig2});
        BOOST_CHECK_EQUAL(sp.Run(), SCRIPT_ERR_PQ_SIG_SIZE);
        // Empty signature: pushes false (BIP342 semantics), no verification and no weight charged.
        P2MRSpend spe(CScript() << key.pk << CHECKSIG_OP[i] << OP_NOT);
        spe.SetStack({Bytes{}});
        BOOST_CHECK_EQUAL(spe.Run(), SCRIPT_ERR_OK);
    }
}

// valid PQ signatures are cached in the signature cache.
BOOST_AUTO_TEST_CASE(pq_signature_cache)
{
    SignatureCache cache{1 << 20};
    PQKey key(PQScheme::MLDSA44);
    P2MRSpend sp(CScript() << key.pk << OP_CHECKMLSIG);
    const uint256 h = sp.Sighash(PQScheme::MLDSA44);
    const Bytes sig = key.Sign(h);
    sp.SetStack({sig});
    const CTransaction tx{sp.s.tx};
    PrecomputedTransactionData txdata;
    txdata.Init(tx, std::vector<CTxOut>{sp.s.spent});
    uint256 entry;
    cache.ComputeEntryPQ(entry, h, PQScheme::MLDSA44, sig, key.pk);
    BOOST_CHECK(!cache.Get(entry, false));
    {
        CachingTransactionSignatureChecker checker(&tx, 0, sp.s.spent[0].nValue, /*storeIn=*/true, cache, txdata);
        ScriptError err;
        BOOST_CHECK(VerifyScript(tx.vin[0].scriptSig, sp.s.spent[0].scriptPubKey, &tx.vin[0].scriptWitness, PQ_FLAGS, checker, &err));
    }
    BOOST_CHECK(cache.Get(entry, false));
    // Scheme is part of the entry (no cross-scheme cache confusion).
    uint256 entry2;
    cache.ComputeEntryPQ(entry2, h, PQScheme::SLHDSA_SHA2_128S, sig, key.pk);
    BOOST_CHECK(entry2 != entry);
    // Invalid signatures are never cached.
    Bytes bad = sig; bad[10] ^= 1;
    uint256 entry3;
    cache.ComputeEntryPQ(entry3, h, PQScheme::MLDSA44, bad, key.pk);
    sp.SetStack({bad});
    const CTransaction tx2{sp.s.tx};
    {
        CachingTransactionSignatureChecker checker(&tx2, 0, sp.s.spent[0].nValue, true, cache, txdata);
        ScriptError err;
        BOOST_CHECK(!VerifyScript(tx2.vin[0].scriptSig, sp.s.spent[0].scriptPubKey, &tx2.vin[0].scriptWitness, PQ_FLAGS, checker, &err));
    }
    BOOST_CHECK(!cache.Get(entry3, false));
}

// worst-case block validation benchmark. Opt-in (slow): PQ_BENCH=1 test_bitcoin -t p2mr_pq_tests/p2mr_pq_worstcase_bench
// For each scheme, the cheapest-per-byte way to force N verifications after the R1 fix is
// N copies of one signature in the witness and N <pk> <checksigverify> in the leaf (copies
// can no longer be made in-script). We time real VerifyScript (no signature cache) on one
// such input of ~100 kB of witness, and scale to a 4,000,000 WU block (all bytes counted
// as witness, so this is an upper bound). Compared with a block of 80,000 Schnorr checks,
// the BIP342 worst case.
BOOST_AUTO_TEST_CASE(p2mr_pq_worstcase_bench)
{
    if (!std::getenv("PQ_BENCH")) {
        BOOST_TEST_MESSAGE("skipped (set PQ_BENCH=1)");
        return;
    }
    using clock = std::chrono::steady_clock;
    // Schnorr reference.
    CKey sk = GenerateRandomKey();
    const XOnlyPubKey xpk{sk.GetPubKey()};
    const uint256 m{uint256::ONE};
    std::vector<unsigned char> ssig(64);
    BOOST_REQUIRE(sk.SignSchnorr(m, ssig, nullptr, uint256{}));
    const int NS = 20000;
    auto t0 = clock::now();
    int ok = 0;
    for (int i = 0; i < NS; ++i) ok += xpk.VerifySchnorr(m, ssig);
    BOOST_REQUIRE_EQUAL(ok, NS);
    const double schnorr_us = std::chrono::duration<double, std::micro>(clock::now() - t0).count() / NS;
    const double taproot_block_s = 80000 * schnorr_us / 1e6;
    BOOST_TEST_MESSAGE(strprintf("BENCH schnorr_verify_us=%.2f taproot_worst_block_s=%.3f (80000 checks)", schnorr_us, taproot_block_s));
    for (size_t i = 0; i < 2; ++i) {
        const PQScheme sch = SCHEMES_ALL[i];
        const auto& info = GetPQSchemeInfo(sch);
        PQKey key(sch);
        const size_t per_check = info.sig_size + info.pubkey_size + 6;
        const int n = std::max<int>(4, std::min<int>(400, 100000 / per_check));
        CScript leaf;
        for (int j = 0; j < n; ++j) leaf << key.pk << CHECKSIGVERIFY_OP[i];
        leaf << OP_1;
        P2MRSpend sp(leaf);
        const Bytes sig = key.Sign(sp.Sighash(sch));
        sp.SetStack(std::vector<Bytes>(n, sig));
        const size_t wit = GetSerializeSize(sp.s.tx.vin[0].scriptWitness.stack);
        const int reps = sch == PQScheme::SLHDSA_SHA2_128S ? 3 : 10;
        auto t1 = clock::now();
        for (int r = 0; r < reps; ++r) BOOST_REQUIRE_EQUAL(sp.Run(), SCRIPT_ERR_OK);
        const double input_s = std::chrono::duration<double>(clock::now() - t1).count() / reps;
        const double per_verify_us = input_s * 1e6 / n;
        const double checks_per_block = 4'000'000.0 / (double(wit) / n);
        const double block_s = 4'000'000.0 / wit * input_s;
        // Old rule (before R1): one signature could be re-checked from in-script copies until the
        // validation-weight budget (~witness bytes) ran out, so checks/block ~= 4e6 / weight.
        const double old_block_s = 4'000'000.0 / 100 * per_verify_us / 1e6 * (sch == PQScheme::SLHDSA_SHA2_128S ? 0.1 : 1.0);
        BOOST_TEST_MESSAGE(strprintf("BENCH %s n=%d witness=%u verify_us=%.1f checks_per_block=%.0f worst_block_s=%.3f ratio_vs_taproot=%.2f fair_weight=%.0f weight=%d old_rule_block_s=%.3f",
            info.name, n, wit, per_verify_us, checks_per_block, block_s, block_s / taproot_block_s, 50.0 * per_verify_us / schnorr_us, info.validation_weight, old_block_s));
    }
    // Scripts that do no signature checks in the loop: tapscript has no opcode count limit, so
    // copying and hashing 520-byte elements is bounded by block weight only.
    PQKey key(PQScheme::MLDSA44);
    const std::pair<std::string, std::vector<opcodetype>> LOOPS[] = {
        {"DUP RIPEMD160 DROP", {OP_DUP, OP_RIPEMD160, OP_DROP}},
        {"DUP SHA1 DROP", {OP_DUP, OP_SHA1, OP_DROP}},
        {"DUP SHA256 DROP", {OP_DUP, OP_SHA256, OP_DROP}},
        {"DUP HASH160 DROP", {OP_DUP, OP_HASH160, OP_DROP}},
        {"DUP HASH256 DROP", {OP_DUP, OP_HASH256, OP_DROP}},
        {"HASH256", {OP_HASH256}},
        {"HASH160", {OP_HASH160}},
        {"3DUP 2DROP DROP", {OP_3DUP, OP_2DROP, OP_DROP}},
        {"DUP DROP", {OP_DUP, OP_DROP}},
        {"2DUP EQUAL DROP", {OP_2DUP, OP_EQUAL, OP_DROP}},
    };
    // The same loops under the limits of the post-quantum chain: one input can hold 201 opcodes
    // and must carry a post-quantum signature, so the attacker needs many inputs.
    const auto chain_cost = [&](const std::string& name, const CScript& loop, int loops, std::vector<Bytes> rest, const CScript& end) {
        CScript leaf;
        for (int i = 0; i < loops; ++i) leaf.insert(leaf.end(), loop.begin(), loop.end());
        leaf.insert(leaf.end(), end.begin(), end.end());
        leaf << key.pk << OP_CHECKMLSIG;
        P2MRSpend sp(leaf);
        if (rest.size() == 1) { // a Schnorr signature and its key
            Bytes ssig(64);
            BOOST_REQUIRE(sk.SignSchnorr(P2MRSighash(sp.s, leaf, SIGHASH_DEFAULT, 0), ssig, nullptr, uint256{}));
            rest.insert(rest.begin(), ssig);
        }
        rest.insert(rest.begin(), key.Sign(sp.Sighash(PQScheme::MLDSA44)));
        sp.SetStack(rest);
        const size_t wit = GetSerializeSize(sp.s.tx.vin[0].scriptWitness.stack) + 41 * 4; // and the outpoint
        auto t1 = clock::now();
        for (int i = 0; i < 300; ++i) BOOST_REQUIRE_EQUAL(sp.Run(PQ_FLAGS | SCRIPT_VERIFY_PQ_REQUIRED), SCRIPT_ERR_OK);
        const double input_s = std::chrono::duration<double>(clock::now() - t1).count() / 300;
        BOOST_TEST_MESSAGE(strprintf("BENCH pq-chain %s worst_block_s=%.3f", name, input_s * 4'000'000.0 / wit));
    };
    chain_cost("one ML-DSA signature", CScript(), 0, {}, CScript());
    chain_cost("Schnorr x4", CScript() << OP_2DUP << OP_CHECKSIGVERIFY, 4, {ToByteVector(xpk)}, CScript() << OP_2DROP);
    for (const auto& [name, ops] : LOOPS) {
        CScript loop;
        for (const opcodetype op : ops) loop << op;
        chain_cost(name, loop, 198 / ops.size(), {Bytes(520, 1), Bytes(520, 1), Bytes(520, 1)}, CScript() << OP_2DROP << OP_DROP);
    }
    for (const auto& [name, ops] : LOOPS) {
        CScript leaf;
        while (leaf.size() < 400'000) for (const opcodetype op : ops) leaf << op;
        leaf << OP_2DROP << OP_DROP << key.pk << OP_CHECKMLSIG;
        P2MRSpend sp(leaf);
        sp.SetStack({key.Sign(sp.Sighash(PQScheme::MLDSA44)), Bytes(520, 1), Bytes(520, 1), Bytes(520, 1)});
        const size_t wit = GetSerializeSize(sp.s.tx.vin[0].scriptWitness.stack);
        auto t1 = clock::now();
        BOOST_REQUIRE_EQUAL(sp.Run(), SCRIPT_ERR_OK);
        const double input_s = std::chrono::duration<double>(clock::now() - t1).count();
        BOOST_TEST_MESSAGE(strprintf("BENCH script %s worst_block_s=%.3f", name, input_s * 4'000'000.0 / wit));
    }
}

BOOST_AUTO_TEST_SUITE_END()
