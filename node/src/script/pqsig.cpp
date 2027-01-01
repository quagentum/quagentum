// Copyright (c) 2026 The pq-softfork prototype authors
// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <script/pqsig.h>

#include <mldsa/mldsa_native.h>
#include <script/script.h>
#include <slhdsa/slh_dsa.h>

#include <cassert>

namespace {
// The last number is the validation weight. SLH-DSA is priced for its slowest signatures: a signer
// can choose one that takes about 1.5 times the usual time. A leaf that needs one check and a Schnorr signature still fits.
constexpr PQSchemeInfo SCHEMES[] = {
    {PQScheme::MLDSA44, "ML-DSA-44", 1312, 2560, 32, 2420, 1000},
    {PQScheme::SLHDSA_SHA2_128S, "SLH-DSA-SHA2-128s", 32, 64, 48, 7856, 7300},
};
static_assert(MLDSA_PUBLICKEYBYTES(44) == 1312 && MLDSA_SECRETKEYBYTES(44) == 2560 && MLDSA_BYTES(44) == 2420);
static_assert(MAX_PQ_SCRIPT_ELEMENT_SIZE > 7856 + 1);

/** FIPS 204 section 5.2: domain separator 0 ("pure") and an empty context string. */
constexpr unsigned char PURE_PREFIX[2] = {0, 0};
} // namespace

const PQSchemeInfo& GetPQSchemeInfo(PQScheme scheme)
{
    switch (scheme) {
    case PQScheme::MLDSA44: return SCHEMES[0];
    case PQScheme::SLHDSA_SHA2_128S: return SCHEMES[1];
    }
    assert(false);
}

std::optional<PQScheme> PQSchemeFromOpcode(uint8_t opcode)
{
    switch (opcode) {
    case OP_CHECKMLSIG: case OP_CHECKMLSIGVERIFY: case OP_CHECKMLSIGADD:
        return PQScheme::MLDSA44;
    case OP_CHECKSLHSIG: case OP_CHECKSLHSIGVERIFY: case OP_CHECKSLHSIGADD:
        return PQScheme::SLHDSA_SHA2_128S;
    default:
        return std::nullopt;
    }
}

bool PQVerify(PQScheme scheme, std::span<const unsigned char> msg, std::span<const unsigned char> sig, std::span<const unsigned char> pubkey)
{
    const PQSchemeInfo& info{GetPQSchemeInfo(scheme)};
    if (sig.size() != info.sig_size || pubkey.size() != info.pubkey_size) return false;
    if (scheme == PQScheme::MLDSA44) {
        return quagentum_mldsa44_verify(sig.data(), msg.data(), msg.size(), nullptr, 0, pubkey.data()) == 0;
    }
    return slh_verify(msg.data(), msg.size(), sig.data(), sig.size(), nullptr, 0, pubkey.data(), &slh_dsa_sha2_128s) == 1;
}

bool PQKeyFromSeed(PQScheme scheme, std::span<const unsigned char> seed, std::vector<unsigned char>& pubkey, std::span<unsigned char> seckey)
{
    const PQSchemeInfo& info{GetPQSchemeInfo(scheme)};
    if (seed.size() != info.seed_size || seckey.size() != info.seckey_size) return false;
    pubkey.resize(info.pubkey_size);
    if (scheme == PQScheme::MLDSA44) return quagentum_mldsa44_keypair_internal(pubkey.data(), seckey.data(), seed.data()) == 0;
    return slh_keygen_internal(seckey.data(), pubkey.data(), seed.data(), seed.data() + 16, seed.data() + 32, &slh_dsa_sha2_128s) == 0;
}

bool PQSign(PQScheme scheme, std::span<const unsigned char> msg, std::span<const unsigned char> seckey, std::span<const unsigned char> pubkey, std::span<const unsigned char> rnd, std::vector<unsigned char>& sig)
{
    const PQSchemeInfo& info{GetPQSchemeInfo(scheme)};
    if (seckey.size() != info.seckey_size || rnd.size() != 32) return false;
    sig.resize(info.sig_size);
    const bool made{scheme == PQScheme::MLDSA44
        ? quagentum_mldsa44_signature_internal(sig.data(), msg.data(), msg.size(), PURE_PREFIX, sizeof(PURE_PREFIX), rnd.data(), seckey.data(), 0) == 0
        : slh_sign(sig.data(), msg.data(), msg.size(), nullptr, 0, seckey.data(), rnd.data(), &slh_dsa_sha2_128s) == info.sig_size};
    if (made && PQVerify(scheme, msg, sig, pubkey)) return true;
    sig.clear();
    return false;
}
