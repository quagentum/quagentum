// Copyright (c) 2026 The pq-softfork prototype authors
// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// NOT AUDITED. Wrapper around the vendored FIPS 204 / FIPS 205 code in crypto/pq.

#ifndef BITCOIN_SCRIPT_PQSIG_H
#define BITCOIN_SCRIPT_PQSIG_H

#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>
#include <vector>

/** The value is also the BIP342 sighash "key_version", so a signature can never be
 *  replayed as one of the other scheme or as Schnorr (key_version 0). */
enum class PQScheme : uint8_t {
    MLDSA44 = 0x01,          //!< ML-DSA-44 (FIPS 204), lattice based
    SLHDSA_SHA2_128S = 0x02, //!< SLH-DSA-SHA2-128s (FIPS 205), rests on SHA-256 only
};

struct PQSchemeInfo {
    PQScheme scheme;
    const char* name;
    size_t pubkey_size;
    size_t seckey_size;
    size_t seed_size;          //!< input of PQKeyFromSeed
    size_t sig_size;           //!< without the optional sighash byte
    int64_t validation_weight; //!< budget units per non-empty signature (Schnorr: 50)
};

const PQSchemeInfo& GetPQSchemeInfo(PQScheme scheme);

/** Scheme of a post-quantum signature opcode, nullopt for any other opcode. */
std::optional<PQScheme> PQSchemeFromOpcode(uint8_t opcode);

/** Verify a "pure" signature with an empty context string. False on any size mismatch. */
bool PQVerify(PQScheme scheme, std::span<const unsigned char> msg, std::span<const unsigned char> sig, std::span<const unsigned char> pubkey);

/** Deterministic key generation. The caller owns (and must cleanse) seed and seckey. */
bool PQKeyFromSeed(PQScheme scheme, std::span<const unsigned char> seed, std::vector<unsigned char>& pubkey, std::span<unsigned char> seckey);

/** Hedged signing: rnd must be 32 fresh random bytes. The result is verified against
 *  pubkey before it is returned, so a computation fault cannot leak the key. */
bool PQSign(PQScheme scheme, std::span<const unsigned char> msg, std::span<const unsigned char> seckey, std::span<const unsigned char> pubkey, std::span<const unsigned char> rnd, std::vector<unsigned char>& sig);

/** Element size limit in P2MR leaves that use post-quantum opcodes. */
inline constexpr unsigned int MAX_PQ_SCRIPT_ELEMENT_SIZE = 8000;

#endif // BITCOIN_SCRIPT_PQSIG_H
