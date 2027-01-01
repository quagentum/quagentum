// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#ifndef BITCOIN_WALLET_PQSPKM_H
#define BITCOIN_WALLET_PQSPKM_H

#include <script/p2mr.h>
#include <serialize.h>
#include <sync.h>
#include <util/hasher.h>
#include <wallet/scriptpubkeyman.h>

#include <array>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace wallet {

/** Public data of one wallet address. The SLH-DSA key is shared by all addresses of a wallet, because
 *  making one takes a tenth of a second. */
struct PQAddressKey {
    XOnlyPubKey ec;
    std::vector<unsigned char> ml;
    uint256 nonce;

    SERIALIZE_METHODS(PQAddressKey, obj) { READWRITE(obj.ec, obj.ml, obj.nonce); }

    /** Stored with the record. A key that was damaged on disk would still make an address, but nobody could
     *  spend from it, and a wallet restored from the seed would never look there. */
    uint256 Checksum(const uint256& id, uint32_t chain, uint32_t index, const std::vector<unsigned char>& slh) const;
};

struct PQWalletMeta {
    static constexpr uint32_t VERSION{1};

    uint32_t version{VERSION};
    int64_t creation_time{0};
    std::vector<unsigned char> slh;
    std::array<uint32_t, 3> next{}; //!< first unused index of each chain

    SERIALIZE_METHODS(PQWalletMeta, obj) { READWRITE(obj.version, obj.creation_time, obj.slh, obj.next[0], obj.next[1], obj.next[2]); }

    uint256 Checksum(const uint256& id) const;
};

/** The keys of a post-quantum chain wallet: everything from one 32-byte seed, by hashing only.
 *
 *  BIP32 is not used on purpose. Its unhardened steps are elliptic curve arithmetic, so whoever can break
 *  elliptic curves gets every private key from one public key and the chain code. Here a key says nothing
 *  about any other key or about the seed.
 *
 *  The public data of addresses is stored in the clear, as descriptor wallets do, so that a locked
 *  wallet can still watch, estimate fees and prepare transactions. */
class PqScriptPubKeyMan : public ScriptPubKeyMan
{
public:
    enum Chain : uint32_t {
        EXTERNAL = 0, //!< receiving addresses
        INTERNAL = 1, //!< change
        PARTY = 2,    //!< keys handed out for escrow outputs. No scripts of our own, so no pool.
        CHAINS = 3,
    };
    static constexpr size_t SEED_SIZE{32};
    /** Highest index. Far more than can be used, and no sum with a pool size overflows. */
    static constexpr uint32_t MAX_INDEX{10'000'000};
    /** How far beyond the last known escrow key to look for one. The block chain does not show which were handed out. */
    static constexpr uint32_t PARTY_SEARCH{10'000};
    /** Escrow keys left out after a restore, because they may have been handed out after the counters were noted down. */
    static constexpr uint32_t PARTY_RESTORE_GAP{1'000};

    PqScriptPubKeyMan(WalletStorage& storage, int64_t keypool_size) : ScriptPubKeyMan(storage), m_keypool_size(keypool_size) {}

    /** Start with this seed and store everything. The wallet must be unlocked. */
    void Setup(WalletBatch& batch, const PQSeed& seed, int64_t creation_time, const std::array<uint32_t, 3>& next);

    // Used by walletdb
    bool LoadMeta(const uint256& id, const PQWalletMeta& meta);
    bool LoadSeed(const PQSeed& seed);
    void LoadCryptedSeed(const std::vector<unsigned char>& crypted);
    bool LoadKey(Chain chain, uint32_t index, PQAddressKey key, const uint256& checksum);
    /** False if records are missing. */
    bool FinishLoad();

    /** The seed as text with a checksum. nullopt if locked. */
    std::optional<std::string> GetSeedText() const;
    static std::optional<PQSeed> ParseSeedText(const std::string& text);
    static uint256 IDFromSeed(const PQSeed& seed);
    /** First unused index of each chain. */
    std::array<uint32_t, 3> GetNextIndexes() const;

    /** A fresh key bundle for an escrow. */
    util::Result<PQKeyBundle> GetNewPartyKey();

    /** Scripts in the order they were added, starting with number `from`. */
    std::vector<CScript> GetScriptPubKeysFrom(size_t from) const;

    util::Result<CTxDestination> GetNewDestination(OutputType type) override;
    bool IsMine(const CScript& script) const override;
    bool CheckDecryptionKey(const CKeyingMaterial& master_key) override;
    /** Takes effect when the transaction of the batch is committed. */
    bool Encrypt(const CKeyingMaterial& master_key, WalletBatch* batch) override;
    util::Result<CTxDestination> GetReservedDestination(OutputType type, bool internal, int64_t& index) override;
    void ReturnDestination(int64_t index, bool internal, const CTxDestination& addr) override;
    bool TopUp(unsigned int size = 0) override;
    std::vector<WalletDestination> MarkUnusedAddresses(const CScript& script) override;
    bool IsHDEnabled() const override { return true; }
    bool ServesBothChains() const override { return true; }
    bool CanGetAddresses(bool internal = false) const override;
    bool HavePrivateKeys() const override;
    bool HaveCryptedKeys() const override;
    unsigned int GetKeyPoolSize() const override;
    int64_t GetTimeFirstKey() const override;
    std::unique_ptr<CKeyMetadata> GetMetadata(const CTxDestination& dest) const override;
    std::unique_ptr<SigningProvider> GetSolvingProvider(const CScript& script) const override;
    bool CanProvide(const CScript& script, SignatureData& sigdata) override { return IsMine(script); }
    bool SignTransaction(CMutableTransaction& tx, const std::map<COutPoint, Coin>& coins, int sighash, std::map<int, bilingual_str>& input_errors) const override;
    std::optional<common::PSBTError> FillPSBT(PartiallySignedTransaction& psbt, const PrecomputedTransactionData& txdata, std::optional<int> sighash_type = std::nullopt, bool sign = true, bool bip32derivs = false, int* n_signed = nullptr, bool finalize = true) const override;
    uint256 GetID() const override;
    std::unordered_set<CScript, SaltedSipHasher> GetScriptPubKeys() const override;

private:
    mutable RecursiveMutex cs_pq;
    const int64_t m_keypool_size;

    uint256 m_id GUARDED_BY(cs_pq);
    mutable PQWalletMeta m_meta GUARDED_BY(cs_pq);
    PQSeed m_seed GUARDED_BY(cs_pq); //!< empty if encrypted
    std::vector<unsigned char> m_crypted_seed GUARDED_BY(cs_pq);

    std::array<std::vector<PQAddressKey>, 2> m_keys GUARDED_BY(cs_pq); //!< EXTERNAL and INTERNAL
    std::array<std::map<uint32_t, PQAddressKey>, 2> m_loading GUARDED_BY(cs_pq); //!< only between LoadKey and FinishLoad
    std::unordered_map<CScript, std::pair<Chain, uint32_t>, SaltedSipHasher> m_scripts GUARDED_BY(cs_pq);
    std::vector<CScript> m_ordered_scripts GUARDED_BY(cs_pq);

    /** Escrow keys by their Schnorr key. Filled on first use, so a wallet restored from its seed finds them too. */
    mutable std::map<XOnlyPubKey, uint32_t> m_party_index GUARDED_BY(cs_pq);
    mutable uint32_t m_party_end GUARDED_BY(cs_pq){0};
    uint32_t m_party_search GUARDED_BY(cs_pq){PARTY_SEARCH};
    mutable bool m_slh_checked GUARDED_BY(cs_pq){false};
    mutable std::map<uint32_t, PQKeyBundle> m_party_bundles GUARDED_BY(cs_pq);

    std::optional<PQSeed> GetSeed() const EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    P2MRPolicy GetPolicy(const PQAddressKey& key) const EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    CTxDestination GetDestination(Chain chain, uint32_t index) const EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    const CScript& AddKey(Chain chain, PQAddressKey key) EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    PQAddressKey DeriveKey(const PQSeed& seed, Chain chain, uint32_t index) const;
    /** Write the keys that are missing from the pool. They must be added after the transaction is committed.
     *  nullopt if the wallet is locked or the database does not accept them. */
    std::optional<std::vector<std::pair<Chain, PQAddressKey>>> WriteNewKeys(WalletBatch& batch, unsigned int size) const EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    void AddNewKeys(std::vector<std::pair<Chain, PQAddressKey>> keys) EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    /** Whether what is in memory is what the seed gives. True if locked, when that cannot be known. */
    bool MatchesSeed(Chain chain, uint32_t index) const EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    bool WriteMeta() const EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    util::Result<CTxDestination> NextDestination(Chain chain, OutputType type, int64_t& index) EXCLUSIVE_LOCKS_REQUIRED(cs_pq);
    const PQKeyBundle& GetPartyBundle(const PQSeed& seed, uint32_t index) const EXCLUSIVE_LOCKS_REQUIRED(cs_pq);

    std::unique_ptr<FlatSigningProvider> GetSigningProvider(const CScript& script, bool include_private) const;
    /** Add the secrets of every escrow key of ours in these leaves. */
    void AddPartyKeys(const P2MRLeaves& leaves, FlatSigningProvider& out) const;
};

} // namespace wallet

#endif // BITCOIN_WALLET_PQSPKM_H
