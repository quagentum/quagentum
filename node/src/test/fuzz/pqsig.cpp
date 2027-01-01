// Copyright (c) 2026 The pq-softfork prototype authors
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// Fuzz targets for post-quantum verification and P2MR (witness v2) scripts.

#include <primitives/transaction.h>
#include <script/interpreter.h>
#include <script/pqsig.h>
#include <script/script.h>
#include <test/fuzz/FuzzedDataProvider.h>
#include <test/fuzz/fuzz.h>
#include <test/fuzz/util.h>

#include <cassert>
#include <vector>

namespace {
const PQScheme ALL[] = {PQScheme::MLDSA44, PQScheme::SLHDSA_SHA2_128S};
} // namespace

//! Arbitrary bytes into verify: must never crash, never accept a wrong-size input,
//! and be deterministic (same answer twice).
FUZZ_TARGET(pqsig_verify)
{
    FuzzedDataProvider fdp(buffer.data(), buffer.size());
    const PQScheme sch = fdp.PickValueInArray(ALL);
    const auto& info = GetPQSchemeInfo(sch);
    const auto msg = ConsumeFixedLengthByteVector(fdp, 32);
    const bool exact = fdp.ConsumeBool();
    std::vector<unsigned char> pk = exact ? ConsumeFixedLengthByteVector(fdp, info.pubkey_size) : fdp.ConsumeBytes<unsigned char>(fdp.ConsumeIntegralInRange<size_t>(0, 2 * info.pubkey_size));
    std::vector<unsigned char> sig = exact ? ConsumeFixedLengthByteVector(fdp, info.sig_size) : fdp.ConsumeBytes<unsigned char>(fdp.ConsumeIntegralInRange<size_t>(0, 2 * info.sig_size));
    const bool r1 = PQVerify(sch, msg, sig, pk);
    const bool r2 = PQVerify(sch, msg, sig, pk);
    assert(r1 == r2);
    if (sig.size() != info.sig_size || pk.size() != info.pubkey_size) assert(!r1);
}

//! Random P2MR witness stacks and leaf scripts through VerifyScript with P2MR+PQSIG flags.
//! Checks there is no crash/assert and that the result is deterministic.
FUZZ_TARGET(p2mr_script)
{
    FuzzedDataProvider fdp(buffer.data(), buffer.size());
    CMutableTransaction tx;
    tx.version = 2;
    tx.vin.emplace_back(COutPoint(Txid::FromUint256(uint256::ONE), 0));
    tx.vout.emplace_back(1000, CScript() << OP_TRUE);
    const CScript leaf = ConsumeScript(fdp);
    std::vector<std::vector<unsigned char>> stack;
    const int n = fdp.ConsumeIntegralInRange<int>(0, 8);
    for (int i = 0; i < n; ++i) stack.push_back(fdp.ConsumeBytes<unsigned char>(fdp.ConsumeIntegralInRange<size_t>(0, 9000)));
    const uint8_t leaf_version = fdp.ConsumeBool() ? TAPROOT_LEAF_TAPSCRIPT : (fdp.ConsumeIntegral<uint8_t>() & TAPROOT_LEAF_MASK);
    std::vector<unsigned char> control{static_cast<unsigned char>(leaf_version | (fdp.ConsumeIntegralInRange<int>(0, 9) ? 1 : 0))};
    uint256 k = ComputeTapleafHash(leaf_version, leaf);
    const int depth = fdp.ConsumeIntegralInRange<int>(0, 3);
    for (int d = 0; d < depth; ++d) {
        const uint256 sib = ConsumeUInt256(fdp);
        control.insert(control.end(), sib.begin(), sib.end());
        k = ComputeTapbranchHash(k, sib);
    }
    stack.emplace_back(leaf.begin(), leaf.end());
    stack.push_back(control);
    if (fdp.ConsumeBool()) stack.push_back(std::vector<unsigned char>{ANNEX_TAG, 1, 2});
    tx.vin[0].scriptWitness.stack = stack;
    const CScript spk = CScript() << OP_2 << std::vector<unsigned char>(k.begin(), k.end());
    std::vector<CTxOut> spent{CTxOut(2000, spk)};
    PrecomputedTransactionData txdata;
    txdata.Init(tx, std::move(spent));
    MutableTransactionSignatureChecker checker(&tx, 0, 2000, txdata, MissingDataBehavior::ASSERT_FAIL);
    script_verify_flags flags = SCRIPT_VERIFY_P2SH | SCRIPT_VERIFY_WITNESS | SCRIPT_VERIFY_TAPROOT | SCRIPT_VERIFY_P2MR;
    if (fdp.ConsumeBool()) flags |= SCRIPT_VERIFY_P2MR_PQSIG;
    if (fdp.ConsumeBool()) flags |= SCRIPT_VERIFY_DISCOURAGE_OP_SUCCESS | SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_WITNESS_PROGRAM | SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_TAPROOT_VERSION;
    const bool strict{(flags & SCRIPT_VERIFY_P2MR_PQSIG) && fdp.ConsumeBool()};
    if (strict) flags |= SCRIPT_VERIFY_PQ_REQUIRED;
    ScriptError e1, e2;
    const bool r1 = VerifyScript(tx.vin[0].scriptSig, spk, &tx.vin[0].scriptWitness, flags, checker, &e1);
    const bool r2 = VerifyScript(tx.vin[0].scriptSig, spk, &tx.vin[0].scriptWitness, flags, checker, &e2);
    assert(r1 == r2 && e1 == e2);
    // Random bytes never contain a valid signature.
    if (strict) assert(!r1);
    // Soft-fork property: anything valid with the new rules is valid without them.
    if (r1) {
        ScriptError e3;
        const script_verify_flags old_flags = flags & ~(SCRIPT_VERIFY_P2MR | SCRIPT_VERIFY_P2MR_PQSIG | SCRIPT_VERIFY_PQ_REQUIRED | SCRIPT_VERIFY_DISCOURAGE_OP_SUCCESS | SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_WITNESS_PROGRAM | SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_TAPROOT_VERSION);
        assert(VerifyScript(tx.vin[0].scriptSig, spk, &tx.vin[0].scriptWitness, old_flags, checker, &e3));
    }
}
