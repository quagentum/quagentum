// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <wallet/pqspkm.h>

#include <addresstype.h>
#include <bech32.h>
#include <crypto/common.h>
#include <hash.h>
#include <key.h>
#include <outputtype.h>
#include <psbt.h>
#include <script/sign.h>
#include <support/cleanse.h>
#include <util/check.h>
#include <util/strencodings.h>
#include <util/translation.h>
#include <wallet/crypter.h>
#include <wallet/walletdb.h>

#include <algorithm>
#include <stdexcept>

using common::PSBTError;

namespace wallet {
static const std::string SEED_HRP{"qgtmseed"};

namespace {
/** One step of the derivation: 32 secret bytes from a label and earlier secret bytes. */
PQSeed Derive(const std::string& label, std::span<const unsigned char> secret)
{
    uint256 hash{(HashWriter{TaggedHash("qgtm/wallet/" + label)} << secret).GetSHA256()};
    PQSeed ret(hash.begin(), hash.end());
    memory_cleanse(hash.data(), hash.size());
    return ret;
}

/** The independent secrets of one address or escrow key. */
struct Secrets {
    PQSeed node;

    Secrets(const PQSeed& seed, uint32_t chain, uint32_t index)
    {
        PQSeed data(seed);
        data.resize(PqScriptPubKeyMan::SEED_SIZE + 8);
        WriteBE32(data.data() + PqScriptPubKeyMan::SEED_SIZE, chain);
        WriteBE32(data.data() + PqScriptPubKeyMan::SEED_SIZE + 4, index);
        node = Derive("node", data);
    }
    CKey Ec() const
    {
        PQSeed secret{Derive("schnorr", node)};
        CKey key;
        // A hash that is no valid key has probability 2^-128.
        for (key.Set(secret.begin(), secret.end(), true); !key.IsValid(); key.Set(secret.begin(), secret.end(), true)) {
            secret = Derive("schnorr", secret);
        }
        return key;
    }
    PQSeed Ml() const { return Derive("ml-dsa-44", node); }
    uint256 Nonce() const
    {
        const PQSeed nonce{Derive("nonce", node)};
        return uint256{std::span<const unsigned char>{nonce}};
    }
};

/** The 48-byte seed of an SLH-DSA key. */
PQSeed SlhSeed(const PQSeed& node)
{
    PQSeed ret{Derive("slh-dsa-128s/0", node)};
    const PQSeed more{Derive("slh-dsa-128s/1", node)};
    ret.insert(ret.end(), more.begin(), more.begin() + 16);
    return ret;
}

PQSeed SharedSlhSeed(const PQSeed& seed) { return SlhSeed(Derive("shared", seed)); }

std::vector<unsigned char> PubKeyFromSeed(PQScheme scheme, const PQSeed& seed)
{
    std::vector<unsigned char> pubkey;
    PQSeed seckey(GetPQSchemeInfo(scheme).seckey_size);
    if (!PQKeyFromSeed(scheme, seed, pubkey, seckey)) throw std::runtime_error("post-quantum key generation failed");
    return pubkey;
}

void AddEcKey(const CKey& key, FlatSigningProvider& out)
{
    const CPubKey pubkey{key.GetPubKey()};
    out.pubkeys[pubkey.GetID()] = pubkey;
    out.keys[pubkey.GetID()] = key;
}
} // namespace

uint256 PqScriptPubKeyMan::IDFromSeed(const PQSeed& seed)
{
    const PQSeed id{Derive("id", seed)};
    return uint256{std::span<const unsigned char>{id}};
}

uint256 PQAddressKey::Checksum(const uint256& id, uint32_t chain, uint32_t index, const std::vector<unsigned char>& slh) const
{
    return (HashWriter{TaggedHash("qgtm/wallet/record/key")} << id << chain << index << *this << slh).GetSHA256();
}

uint256 PQWalletMeta::Checksum(const uint256& id) const
{
    return (HashWriter{TaggedHash("qgtm/wallet/record/meta")} << id << *this).GetSHA256();
}

std::array<uint32_t, 3> PqScriptPubKeyMan::GetNextIndexes() const
{
    LOCK(cs_pq);
    return m_meta.next;
}

std::optional<std::string> PqScriptPubKeyMan::GetSeedText() const
{
    LOCK(cs_pq);
    const auto seed{GetSeed()};
    if (!seed) return std::nullopt;
    std::vector<unsigned char> data;
    ConvertBits<8, 5, true>([&](unsigned char c) { data.push_back(c); }, seed->begin(), seed->end());
    std::string ret{bech32::Encode(bech32::Encoding::BECH32M, SEED_HRP, data)};
    memory_cleanse(data.data(), data.size());
    return ret;
}

std::optional<PQSeed> PqScriptPubKeyMan::ParseSeedText(const std::string& text)
{
    auto dec{bech32::Decode(text)};
    if (dec.encoding != bech32::Encoding::BECH32M || dec.hrp != SEED_HRP) return std::nullopt;
    PQSeed ret;
    const bool ok{ConvertBits<5, 8, false>([&](unsigned char c) { ret.push_back(c); }, dec.data.begin(), dec.data.end())};
    memory_cleanse(dec.data.data(), dec.data.size());
    if (!ok || ret.size() != SEED_SIZE) return std::nullopt;
    return ret;
}

std::optional<PQSeed> PqScriptPubKeyMan::GetSeed() const
{
    AssertLockHeld(cs_pq);
    if (!m_seed.empty()) return m_seed;
    if (m_crypted_seed.empty() || m_storage.IsLocked()) return std::nullopt;
    CKeyingMaterial seed;
    if (!m_storage.WithEncryptionKey([&](const CKeyingMaterial& key) { return DecryptSecret(key, m_crypted_seed, m_id, seed); })) return std::nullopt;
    if (seed.size() != SEED_SIZE || IDFromSeed(seed) != m_id) return std::nullopt;
    return seed;
}

P2MRPolicy PqScriptPubKeyMan::GetPolicy(const PQAddressKey& key) const
{
    AssertLockHeld(cs_pq);
    return P2MRPolicy{.keys = {PQKeyBundle{key.ec, key.ml, m_meta.slh}}, .nonce = key.nonce};
}

const CScript& PqScriptPubKeyMan::AddKey(Chain chain, PQAddressKey key)
{
    AssertLockHeld(cs_pq);
    const CScript script{GetScriptForP2MR(GetPolicy(key).GetRoot())};
    m_scripts.emplace(script, std::make_pair(chain, uint32_t(m_keys.at(chain).size())));
    m_keys.at(chain).push_back(std::move(key));
    return m_ordered_scripts.emplace_back(script);
}

bool PqScriptPubKeyMan::WriteMeta() const
{
    AssertLockHeld(cs_pq);
    if (WalletBatch(m_storage.GetDatabase()).WritePQMeta(m_id, m_meta)) return true;
    WalletLogPrintf("Error: the number of used post-quantum keys could not be written\n");
    return false;
}

void PqScriptPubKeyMan::Setup(WalletBatch& batch, const PQSeed& seed, int64_t creation_time, const std::array<uint32_t, 3>& next)
{
    LOCK(cs_pq);
    Assert(m_id.IsNull() && seed.size() == SEED_SIZE);
    m_id = IDFromSeed(seed);
    m_meta.creation_time = creation_time;
    m_meta.next = next;
    m_meta.slh = PubKeyFromSeed(PQScheme::SLHDSA_SHA2_128S, SharedSlhSeed(seed));
    bool ok{batch.WritePQMeta(m_id, m_meta)};
    if (m_storage.HasEncryptionKeys()) {
        ok = ok && m_storage.WithEncryptionKey([&](const CKeyingMaterial& key) { return EncryptSecret(key, seed, m_id, m_crypted_seed); });
        ok = ok && batch.WriteCryptedPQSeed(m_id, m_crypted_seed);
    } else {
        m_seed = seed;
        ok = ok && batch.WritePQSeed(m_id, seed);
    }
    auto keys{ok ? WriteNewKeys(batch, 0) : std::nullopt};
    if (!keys) throw std::runtime_error("writing the post-quantum seed failed");
    AddNewKeys(std::move(*keys));
    m_storage.UnsetBlankWalletFlag(batch);
}

bool PqScriptPubKeyMan::LoadMeta(const uint256& id, const PQWalletMeta& meta)
{
    LOCK(cs_pq);
    if (!m_id.IsNull() || meta.version != PQWalletMeta::VERSION || meta.slh.size() != GetPQSchemeInfo(PQScheme::SLHDSA_SHA2_128S).pubkey_size) return false;
    if (std::ranges::any_of(meta.next, [](uint32_t next) { return next > MAX_INDEX; })) return false;
    m_id = id;
    m_meta = meta;
    return true;
}

bool PqScriptPubKeyMan::LoadSeed(const PQSeed& seed)
{
    LOCK(cs_pq);
    if (seed.size() != SEED_SIZE || IDFromSeed(seed) != m_id) return false;
    m_seed = seed;
    return true;
}

void PqScriptPubKeyMan::LoadCryptedSeed(const std::vector<unsigned char>& crypted)
{
    LOCK(cs_pq);
    m_crypted_seed = crypted;
}

bool PqScriptPubKeyMan::LoadKey(Chain chain, uint32_t index, PQAddressKey key, const uint256& checksum)
{
    LOCK(cs_pq);
    if (checksum != key.Checksum(m_id, chain, index, m_meta.slh)) return false;
    if (key.ml.size() != GetPQSchemeInfo(PQScheme::MLDSA44).pubkey_size || key.ec.IsNull()) return false;
    return m_loading.at(chain).emplace(index, std::move(key)).second;
}

bool PqScriptPubKeyMan::FinishLoad()
{
    LOCK(cs_pq);
    if (m_id.IsNull() || (m_seed.empty() == m_crypted_seed.empty())) return false;
    for (const Chain chain : {EXTERNAL, INTERNAL}) {
        auto& keys{m_loading[chain]};
        // Numbered from zero without gaps
        if (keys.size() < m_meta.next[chain] || (!keys.empty() && keys.rbegin()->first != keys.size() - 1)) return false;
        for (auto& [_, key] : keys) AddKey(chain, std::move(key));
        keys.clear();
    }
    m_storage.TopUpCallback(std::set<CScript>(m_ordered_scripts.begin(), m_ordered_scripts.end()), this);
    return true;
}

bool PqScriptPubKeyMan::TopUp(unsigned int size)
{
    LOCK(cs_pq);
    m_party_search = std::clamp<uint32_t>(size, m_party_search, MAX_INDEX);
    WalletBatch batch(m_storage.GetDatabase());
    if (!batch.TxnBegin()) return false;
    auto keys{WriteNewKeys(batch, size)};
    if (!keys) {
        batch.TxnAbort();
        return false;
    }
    if (!batch.TxnCommit()) {
        // Nothing was added to memory, so nothing that is not on disk can be handed out.
        WalletLogPrintf("Error: new post-quantum addresses could not be written\n");
        return false;
    }
    AddNewKeys(std::move(*keys));
    return true;
}

PQAddressKey PqScriptPubKeyMan::DeriveKey(const PQSeed& seed, Chain chain, uint32_t index) const
{
    const Secrets secrets{seed, chain, index};
    return PQAddressKey{XOnlyPubKey{secrets.Ec().GetPubKey()}, PubKeyFromSeed(PQScheme::MLDSA44, secrets.Ml()), secrets.Nonce()};
}

std::optional<std::vector<std::pair<PqScriptPubKeyMan::Chain, PQAddressKey>>> PqScriptPubKeyMan::WriteNewKeys(WalletBatch& batch, unsigned int size) const
{
    AssertLockHeld(cs_pq);
    const uint64_t target{size > 0 ? size : uint64_t(std::max<int64_t>(m_keypool_size, 1))};
    std::vector<std::pair<Chain, PQAddressKey>> ret;
    std::optional<PQSeed> seed;
    for (const Chain chain : {EXTERNAL, INTERNAL}) {
        const uint64_t end{std::min<uint64_t>(m_meta.next[chain] + target, MAX_INDEX)};
        for (uint64_t index{m_keys[chain].size()}; index < end; ++index) {
            if (!seed && !(seed = GetSeed())) return std::nullopt;
            PQAddressKey key{DeriveKey(*seed, chain, index)};
            if (!batch.WritePQKey(m_id, chain, index, key, key.Checksum(m_id, chain, index, m_meta.slh))) {
                WalletLogPrintf("Error: a new post-quantum address could not be written\n");
                return std::nullopt;
            }
            ret.emplace_back(chain, std::move(key));
        }
    }
    return ret;
}

void PqScriptPubKeyMan::AddNewKeys(std::vector<std::pair<Chain, PQAddressKey>> keys)
{
    AssertLockHeld(cs_pq);
    if (keys.empty()) return;
    std::set<CScript> new_scripts;
    for (auto& [chain, key] : keys) new_scripts.insert(AddKey(chain, std::move(key)));
    m_storage.TopUpCallback(new_scripts, this);
    NotifyCanGetAddressesChanged();
}

bool PqScriptPubKeyMan::MatchesSeed(Chain chain, uint32_t index) const
{
    AssertLockHeld(cs_pq);
    const auto seed{GetSeed()};
    if (!seed) return true;
    if (!m_slh_checked) {
        if (PubKeyFromSeed(PQScheme::SLHDSA_SHA2_128S, SharedSlhSeed(*seed)) != m_meta.slh) return false;
        m_slh_checked = true;
    }
    return DeriveKey(*seed, chain, index).Checksum(m_id, chain, index, m_meta.slh) == m_keys.at(chain).at(index).Checksum(m_id, chain, index, m_meta.slh);
}

CTxDestination PqScriptPubKeyMan::GetDestination(Chain chain, uint32_t index) const
{
    AssertLockHeld(cs_pq);
    CTxDestination dest;
    ExtractDestination(GetScriptForP2MR(GetPolicy(m_keys.at(chain).at(index)).GetRoot()), dest);
    return dest;
}

util::Result<CTxDestination> PqScriptPubKeyMan::NextDestination(Chain chain, OutputType type, int64_t& index)
{
    AssertLockHeld(cs_pq);
    if (type != OutputType::BECH32M) return util::Error{_("Error: This chain only has bech32m (post-quantum) addresses.")};
    TopUp();
    if (m_meta.next[chain] >= m_keys.at(chain).size()) return util::Error{_("Error: Keypool ran out, please call keypoolrefill first")};
    if (!MatchesSeed(chain, m_meta.next[chain])) {
        return util::Error{_("Error: The stored addresses do not belong to the seed of this wallet. Make a new wallet, and send everything to it.")};
    }
    index = m_meta.next[chain]++;
    if (!WriteMeta()) return util::Error{_("Error: The wallet file could not be written. No address was given out.")};
    return GetDestination(chain, index);
}

util::Result<CTxDestination> PqScriptPubKeyMan::GetNewDestination(OutputType type)
{
    LOCK(cs_pq);
    int64_t index;
    return NextDestination(EXTERNAL, type, index);
}

util::Result<CTxDestination> PqScriptPubKeyMan::GetReservedDestination(OutputType type, bool internal, int64_t& index)
{
    LOCK(cs_pq);
    return NextDestination(internal ? INTERNAL : EXTERNAL, type, index);
}

void PqScriptPubKeyMan::ReturnDestination(int64_t index, bool internal, const CTxDestination&)
{
    LOCK(cs_pq);
    // Only the last one can be given back.
    if (uint32_t& next{m_meta.next[internal ? INTERNAL : EXTERNAL]}; int64_t{next} - 1 == index) {
        --next;
        // If this is not written the file keeps the higher count: the address is skipped, never reused.
        WriteMeta();
    }
    NotifyCanGetAddressesChanged();
}

std::vector<WalletDestination> PqScriptPubKeyMan::MarkUnusedAddresses(const CScript& script)
{
    LOCK(cs_pq);
    std::vector<WalletDestination> ret;
    const auto it{m_scripts.find(script)};
    if (it == m_scripts.end()) return ret;
    const auto [chain, index]{it->second};
    if (index >= m_meta.next[chain]) {
        while (index >= m_meta.next[chain]) ret.push_back({GetDestination(chain, m_meta.next[chain]++), chain == INTERNAL});
        // Paid addresses must never be handed out again. If the count cannot be written, a
        // restart would forget it: stop like the descriptor wallet does when TopUp cannot write.
        if (!WriteMeta()) throw std::runtime_error("the wallet file could not be written; the used post-quantum addresses would be forgotten");
    }
    if (!TopUp()) WalletLogPrintf("%s: Topping up keypool failed (locked wallet)\n", __func__);
    return ret;
}

bool PqScriptPubKeyMan::IsMine(const CScript& script) const
{
    LOCK(cs_pq);
    return m_scripts.contains(script);
}

bool PqScriptPubKeyMan::CheckDecryptionKey(const CKeyingMaterial& master_key)
{
    LOCK(cs_pq);
    if (m_crypted_seed.empty()) return false;
    CKeyingMaterial seed;
    return DecryptSecret(master_key, m_crypted_seed, m_id, seed) && seed.size() == SEED_SIZE && IDFromSeed(seed) == m_id;
}

bool PqScriptPubKeyMan::Encrypt(const CKeyingMaterial& master_key, WalletBatch* batch)
{
    LOCK(cs_pq);
    if (!m_crypted_seed.empty() || m_seed.empty()) return false;
    std::vector<unsigned char> crypted;
    if (!EncryptSecret(master_key, m_seed, m_id, crypted)) return false;
    if (!batch->WriteCryptedPQSeed(m_id, crypted)) return false;
    // Nothing changes here before it is on disk, so that a full disk can be survived.
    batch->RegisterTxnListener({.on_commit = [this, crypted = std::move(crypted)] {
        LOCK(cs_pq);
        m_crypted_seed = crypted;
        m_seed.clear();
        m_seed.shrink_to_fit();
    }, .on_abort = {}});
    return true;
}

bool PqScriptPubKeyMan::CanGetAddresses(bool internal) const
{
    LOCK(cs_pq);
    const Chain chain{internal ? INTERNAL : EXTERNAL};
    return HavePrivateKeys() || m_meta.next[chain] < m_keys[chain].size();
}

bool PqScriptPubKeyMan::HavePrivateKeys() const
{
    LOCK(cs_pq);
    return !m_seed.empty() || !m_crypted_seed.empty();
}

bool PqScriptPubKeyMan::HaveCryptedKeys() const
{
    LOCK(cs_pq);
    return !m_crypted_seed.empty();
}

unsigned int PqScriptPubKeyMan::GetKeyPoolSize() const
{
    LOCK(cs_pq);
    return m_keys[EXTERNAL].size() - m_meta.next[EXTERNAL];
}

int64_t PqScriptPubKeyMan::GetTimeFirstKey() const
{
    LOCK(cs_pq);
    return m_meta.creation_time;
}

std::unique_ptr<CKeyMetadata> PqScriptPubKeyMan::GetMetadata(const CTxDestination& dest) const
{
    LOCK(cs_pq);
    if (!m_scripts.contains(GetScriptForDestination(dest))) return nullptr;
    auto ret{std::make_unique<CKeyMetadata>()};
    ret->nCreateTime = m_meta.creation_time;
    return ret;
}

uint256 PqScriptPubKeyMan::GetID() const
{
    LOCK(cs_pq);
    return m_id;
}

std::unordered_set<CScript, SaltedSipHasher> PqScriptPubKeyMan::GetScriptPubKeys() const
{
    LOCK(cs_pq);
    return {m_ordered_scripts.begin(), m_ordered_scripts.end()};
}

std::vector<CScript> PqScriptPubKeyMan::GetScriptPubKeysFrom(size_t from) const
{
    LOCK(cs_pq);
    if (from >= m_ordered_scripts.size()) return {};
    return {m_ordered_scripts.begin() + from, m_ordered_scripts.end()};
}

const PQKeyBundle& PqScriptPubKeyMan::GetPartyBundle(const PQSeed& seed, uint32_t index) const
{
    AssertLockHeld(cs_pq);
    if (const auto it{m_party_bundles.find(index)}; it != m_party_bundles.end()) return it->second;
    const Secrets secrets{seed, PARTY, index};
    return m_party_bundles[index] = PQKeyBundle{
        XOnlyPubKey{secrets.Ec().GetPubKey()},
        PubKeyFromSeed(PQScheme::MLDSA44, secrets.Ml()),
        PubKeyFromSeed(PQScheme::SLHDSA_SHA2_128S, SlhSeed(secrets.node))};
}

util::Result<PQKeyBundle> PqScriptPubKeyMan::GetNewPartyKey()
{
    LOCK(cs_pq);
    const auto seed{GetSeed()};
    if (!seed) return util::Error{_("Error: Please enter the wallet passphrase with walletpassphrase first.")};
    if (m_meta.next[PARTY] >= MAX_INDEX) return util::Error{_("Error: No escrow keys are left.")};
    const PQKeyBundle ret{GetPartyBundle(*seed, m_meta.next[PARTY]++)};
    if (!WriteMeta()) return util::Error{_("Error: The wallet file could not be written. No key was given out.")};
    return ret;
}

void PqScriptPubKeyMan::AddPartyKeys(const P2MRLeaves& leaves, FlatSigningProvider& out) const
{
    LOCK(cs_pq);
    std::set<XOnlyPubKey> wanted;
    for (const auto& [_, script] : leaves) {
        if (const auto leaf{ParseP2MRLeaf(script)}) {
            for (const auto& check : leaf->checks) {
                if (!check.scheme) wanted.emplace(check.pubkey);
            }
        }
    }
    if (wanted.empty()) return;
    const auto seed{GetSeed()};
    if (!seed) return;
    for (const uint32_t end{std::min(m_meta.next[PARTY] + m_party_search, MAX_INDEX)}; m_party_end < end; ++m_party_end) {
        m_party_index.emplace(XOnlyPubKey{Secrets{*seed, PARTY, m_party_end}.Ec().GetPubKey()}, m_party_end);
    }
    bool found{false};
    for (const XOnlyPubKey& ec : wanted) {
        const auto it{m_party_index.find(ec)};
        if (it == m_party_index.end()) continue;
        found = true;
        if (it->second >= m_meta.next[PARTY]) {
            // Handed out before this wallet was restored from its seed.
            m_meta.next[PARTY] = it->second + 1;
            if (!WriteMeta()) throw std::runtime_error("the wallet file could not be written; a used escrow key would be handed out again");
        }
        const Secrets secrets{*seed, PARTY, it->second};
        const PQKeyBundle& bundle{GetPartyBundle(*seed, it->second)};
        AddEcKey(secrets.Ec(), out);
        out.pq_seeds[bundle.ml] = secrets.Ml();
        out.pq_seeds[bundle.slh] = SlhSeed(secrets.node);
    }
    if (!found) WalletLogPrintf("None of the first %u escrow keys of this wallet is in this transaction. If it should be, look further with keypoolrefill.\n", m_party_end);
}

std::unique_ptr<FlatSigningProvider> PqScriptPubKeyMan::GetSigningProvider(const CScript& script, bool include_private) const
{
    LOCK(cs_pq);
    const auto it{m_scripts.find(script)};
    if (it == m_scripts.end()) return nullptr;
    const auto [chain, index]{it->second};
    const PQAddressKey& key{m_keys.at(chain).at(index)};
    auto out{std::make_unique<FlatSigningProvider>()};
    out->p2mr_policies.emplace(*Assert(GetP2MRRoot(script)), GetPolicy(key));
    if (include_private) {
        if (const auto seed{GetSeed()}) {
            const Secrets secrets{*seed, chain, index};
            AddEcKey(secrets.Ec(), *out);
            out->pq_seeds[key.ml] = secrets.Ml();
            out->pq_seeds[m_meta.slh] = SharedSlhSeed(*seed);
        }
    }
    return out;
}

std::unique_ptr<SigningProvider> PqScriptPubKeyMan::GetSolvingProvider(const CScript& script) const
{
    return GetSigningProvider(script, /*include_private=*/false);
}

bool PqScriptPubKeyMan::SignTransaction(CMutableTransaction& tx, const std::map<COutPoint, Coin>& coins, int sighash, std::map<int, bilingual_str>& input_errors) const
{
    FlatSigningProvider keys;
    for (const auto& [_, coin] : coins) {
        if (auto coin_keys{GetSigningProvider(coin.out.scriptPubKey, /*include_private=*/true)}) keys.Merge(std::move(*coin_keys));
    }
    return ::SignTransaction(tx, &keys, coins, sighash, input_errors);
}

std::optional<PSBTError> PqScriptPubKeyMan::FillPSBT(PartiallySignedTransaction& psbt, const PrecomputedTransactionData& txdata, std::optional<int> sighash_type, bool sign, bool, int* n_signed, bool finalize) const
{
    if (n_signed) *n_signed = 0;
    for (unsigned int i = 0; i < psbt.tx->vin.size(); ++i) {
        PSBTInput& input{psbt.inputs.at(i)};
        CTxOut utxo;
        if (PSBTInputSigned(input)) continue;
        if (input.non_witness_utxo && psbt.tx->vin[i].prevout.n >= input.non_witness_utxo->vout.size()) return PSBTError::MISSING_INPUTS;
        if (!psbt.GetInputUTXO(utxo, i)) continue;

        std::unique_ptr<FlatSigningProvider> keys{GetSigningProvider(utxo.scriptPubKey, /*include_private=*/sign)};
        if (!keys) {
            // An escrow is not our address, but may need our signature.
            keys = std::make_unique<FlatSigningProvider>();
            if (sign) AddPartyKeys(input.m_p2mr_leaves, *keys);
        }
        const PSBTError res{SignPSBTInput(HidingSigningProvider(keys.get(), /*hide_secret=*/!sign, /*hide_origin=*/true), psbt, i, &txdata, sighash_type, nullptr, finalize)};
        if (res != PSBTError::OK && res != PSBTError::INCOMPLETE) return res;
        if (n_signed && (PSBTInputSigned(input) || !sign)) ++*n_signed;
    }
    return {};
}
} // namespace wallet
