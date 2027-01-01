// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#ifndef BITCOIN_SCRIPT_P2MR_H
#define BITCOIN_SCRIPT_P2MR_H

#include <policy/policy.h>
#include <pubkey.h>
#include <script/pqsig.h>
#include <script/script.h>
#include <script/verify_flags.h>
#include <support/allocators/secure.h>
#include <uint256.h>

#include <atomic>
#include <cstdint>
#include <map>
#include <optional>
#include <span>
#include <string>
#include <vector>

/** Secret input of PQKeyFromSeed, wiped when freed. */
using PQSeed = std::vector<unsigned char, secure_allocator<unsigned char>>;

/** Sign through the hash-based emergency leaves instead of the everyday ones. Set once from -pqemergency. */
extern std::atomic<bool> g_pq_emergency_path;

/** The three public keys of one party. */
struct PQKeyBundle {
    static constexpr size_t SIZE{32 + 1312 + 32};

    XOnlyPubKey ec;
    std::vector<unsigned char> ml;
    std::vector<unsigned char> slh;

    std::string ToString() const;
    /** nullopt unless the text is exactly one well-formed bundle. */
    static std::optional<PQKeyBundle> FromHex(std::string_view hex);
    friend bool operator==(const PQKeyBundle&, const PQKeyBundle&) = default;
};

/** Leaf scripts of a P2MR output by their control blocks. A control block proves at most one script, so whoever
 *  adds a wrong one cannot take the place of a right one that is checked against the root. */
using P2MRLeaves = std::map<std::vector<unsigned char>, std::vector<unsigned char>>;

/** What the wallet knows how to lock coins with. The everyday leaves need ML-DSA and Schnorr from each
 *  signer; every policy also has SLH-DSA leaves, the only ones left if ML-DSA is ever switched off.
 *  - one key: the nonce keeps the emergency leaf, whose hash every spend reveals, different per address
 *  - escrow: any two of buyer, seller and arbiter, or the refund key alone from a block height on */
struct P2MRPolicy {
    enum Party : size_t { BUYER, SELLER, ARBITER, REFUND, PARTIES };

    std::vector<PQKeyBundle> keys; //!< one key, or PARTIES keys
    uint256 nonce;                 //!< one key only
    uint32_t height{0};            //!< escrow only

    bool IsEscrow() const { return keys.size() == PARTIES; }
    /** Leaf scripts in tree order, everyday ones first. The tree is perfectly balanced. */
    std::vector<CScript> GetLeafScripts() const;
    uint256 GetRoot() const;
    P2MRLeaves GetLeaves() const;
    /** Largest witness of the leaves in use (everyday or emergency), in bytes without the item count. */
    int64_t MaxSatisfactionWeight(bool emergency) const;
    int64_t MaxSatisfactionElems() const;
    /** Descriptor text, without checksum: qmr(KEYS,NONCE) or qescrow(BUYER,SELLER,ARBITER,REFUND,HEIGHT). */
    std::string ToString() const;

    static std::optional<P2MRPolicy> Single(std::string_view keys, std::string_view nonce, std::string& error);
    static std::optional<P2MRPolicy> Escrow(std::span<const std::string_view> args, std::string& error);
};

/** A leaf that is nothing but signature checks, all required, perhaps from a block height on. */
struct P2MRLeafInfo {
    struct Check {
        std::optional<PQScheme> scheme; //!< nullopt for Schnorr
        std::vector<unsigned char> pubkey;
    };
    std::vector<Check> checks;
    std::optional<int64_t> locktime;
    bool emergency{false}; //!< no ML-DSA check
};
std::optional<P2MRLeafInfo> ParseP2MRLeaf(std::span<const unsigned char> script);

/** Whether the control block proves that the leaf belongs to root. */
bool CheckP2MRLeaf(const uint256& root, std::span<const unsigned char> script, std::span<const unsigned char> control);

CScript GetScriptForP2MR(const uint256& root);
/** The Merkle root if this is a P2MR output. */
std::optional<uint256> GetP2MRRoot(const CScript& script_pubkey);

/** Flags to check our own signatures with before handing them out. */
script_verify_flags GetWalletVerifyFlags(const CScript& script_pubkey);

#endif // BITCOIN_SCRIPT_P2MR_H
