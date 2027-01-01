// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <script/p2mr.h>

#include <script/interpreter.h>
#include <serialize.h>
#include <util/strencodings.h>

#include <algorithm>
#include <cassert>

std::atomic<bool> g_pq_emergency_path{false};

static constexpr unsigned char P2MR_TAPSCRIPT_CONTROL{TAPROOT_LEAF_TAPSCRIPT | 1};

std::string PQKeyBundle::ToString() const
{
    return HexStr(ec) + HexStr(ml) + HexStr(slh);
}

std::optional<PQKeyBundle> PQKeyBundle::FromHex(std::string_view hex)
{
    const auto data{TryParseHex<unsigned char>(hex)};
    if (!data || data->size() != SIZE || hex.size() != SIZE * 2) return std::nullopt;
    PQKeyBundle ret;
    ret.ec = XOnlyPubKey{std::span{*data}.first(32)};
    ret.ml.assign(data->begin() + 32, data->end() - 32);
    ret.slh.assign(data->end() - 32, data->end());
    if (!ret.ec.IsFullyValid()) return std::nullopt;
    return ret;
}

/** Append the checks of one party. The last opcode of a leaf leaves its result on the stack, the others verify. */
static void AddChecks(CScript& script, const PQKeyBundle& key, bool emergency, bool last)
{
    if (emergency) {
        script << key.slh << (last ? OP_CHECKSLHSIG : OP_CHECKSLHSIGVERIFY);
    } else {
        script << ToByteVector(key.ec) << OP_CHECKSIGVERIFY << key.ml << (last ? OP_CHECKMLSIG : OP_CHECKMLSIGVERIFY);
    }
}

std::vector<CScript> P2MRPolicy::GetLeafScripts() const
{
    std::vector<CScript> ret;
    for (const bool emergency : {false, true}) {
        if (!IsEscrow()) {
            CScript leaf;
            if (emergency) leaf << ToByteVector(nonce) << OP_DROP;
            AddChecks(leaf, keys.at(0), emergency, /*last=*/true);
            ret.push_back(std::move(leaf));
            continue;
        }
        for (const auto& [a, b] : {std::pair{BUYER, SELLER}, {BUYER, ARBITER}, {SELLER, ARBITER}}) {
            CScript leaf;
            AddChecks(leaf, keys.at(a), emergency, /*last=*/false);
            AddChecks(leaf, keys.at(b), emergency, /*last=*/true);
            ret.push_back(std::move(leaf));
        }
        CScript leaf;
        leaf << int64_t{height} << OP_CHECKLOCKTIMEVERIFY << OP_DROP;
        AddChecks(leaf, keys.at(REFUND), emergency, /*last=*/true);
        ret.push_back(std::move(leaf));
    }
    return ret;
}

P2MRLeaves P2MRPolicy::GetLeaves() const
{
    const std::vector<CScript> scripts{GetLeafScripts()};
    std::vector<uint256> level;
    std::vector<std::vector<unsigned char>> controls(scripts.size(), {P2MR_TAPSCRIPT_CONTROL});
    for (const CScript& script : scripts) level.push_back(ComputeTapleafHash(TAPROOT_LEAF_TAPSCRIPT, script));
    for (size_t width{1}; level.size() > 1; width *= 2) {
        for (size_t i{0}; i < controls.size(); ++i) {
            const uint256& sibling{level.at((i / width) ^ 1)};
            controls[i].insert(controls[i].end(), sibling.begin(), sibling.end());
        }
        std::vector<uint256> up;
        for (size_t i{0}; i < level.size(); i += 2) up.push_back(ComputeTapbranchHash(level[i], level.at(i + 1)));
        level = std::move(up);
    }
    P2MRLeaves ret;
    for (size_t i{0}; i < scripts.size(); ++i) {
        ret.emplace(std::move(controls[i]), std::vector<unsigned char>(scripts[i].begin(), scripts[i].end()));
    }
    return ret;
}

uint256 P2MRPolicy::GetRoot() const
{
    std::vector<uint256> level;
    for (const CScript& script : GetLeafScripts()) level.push_back(ComputeTapleafHash(TAPROOT_LEAF_TAPSCRIPT, script));
    while (level.size() > 1) {
        std::vector<uint256> up;
        for (size_t i{0}; i < level.size(); i += 2) up.push_back(ComputeTapbranchHash(level[i], level.at(i + 1)));
        level = std::move(up);
    }
    return level.at(0);
}

int64_t P2MRPolicy::MaxSatisfactionWeight(bool emergency) const
{
    const auto item{[](size_t size) { return int64_t(GetSizeOfCompactSize(size) + size); }};
    int64_t ret{0};
    for (const auto& [control, script] : GetLeaves()) {
        const auto leaf{ParseP2MRLeaf(script)};
        assert(leaf);
        if (leaf->emergency != emergency) continue;
        int64_t size{item(script.size()) + item(control.size())};
        // Every signature may carry a sighash byte when the type is not DEFAULT (one party may choose it, see
        // psbt.cpp), so count it, as the taproot descriptor counts 65 bytes. The estimate must never be short.
        for (const auto& check : leaf->checks) size += item((check.scheme ? GetPQSchemeInfo(*check.scheme).sig_size : 64) + 1);
        ret = std::max(ret, size);
    }
    return ret;
}

int64_t P2MRPolicy::MaxSatisfactionElems() const
{
    return IsEscrow() ? 6 : 4;
}

std::string P2MRPolicy::ToString() const
{
    if (!IsEscrow()) return "qmr(" + keys.at(0).ToString() + "," + HexStr(nonce) + ")";
    std::string ret{"qescrow("};
    for (const auto& key : keys) ret += key.ToString() + ",";
    return ret + util::ToString(height) + ")";
}

std::optional<P2MRPolicy> P2MRPolicy::Single(std::string_view keys, std::string_view nonce, std::string& error)
{
    const auto bundle{PQKeyBundle::FromHex(keys)};
    if (!bundle) {
        error = "qmr(): not a post-quantum key bundle (see getnewpqkey)";
        return std::nullopt;
    }
    const auto bytes{TryParseHex<unsigned char>(nonce)};
    if (!bytes || bytes->size() != 32 || nonce.size() != 64) {
        error = "qmr(): the nonce must be 32 bytes of hex";
        return std::nullopt;
    }
    return P2MRPolicy{.keys = {*bundle}, .nonce = uint256{*bytes}};
}

std::optional<P2MRPolicy> P2MRPolicy::Escrow(std::span<const std::string_view> args, std::string& error)
{
    if (args.size() != PARTIES + 1) {
        error = "qescrow(): expected the keys of buyer, seller, arbiter and refund, then a block height";
        return std::nullopt;
    }
    P2MRPolicy ret;
    for (size_t i{0}; i < PARTIES; ++i) {
        const auto bundle{PQKeyBundle::FromHex(args[i])};
        if (!bundle) {
            error = "qescrow(): not a post-quantum key bundle (see getnewpqkey)";
            return std::nullopt;
        }
        ret.keys.push_back(*bundle);
    }
    // One party must not be able to fill two of the three seats.
    for (const auto& [a, b] : {std::pair{BUYER, SELLER}, {BUYER, ARBITER}, {SELLER, ARBITER}}) {
        const PQKeyBundle &x{ret.keys[a]}, &y{ret.keys[b]};
        if (x.ec == y.ec || x.ml == y.ml || x.slh == y.slh) {
            error = "qescrow(): buyer, seller and arbiter must have different keys";
            return std::nullopt;
        }
    }
    const auto height{ToIntegral<uint32_t>(args[PARTIES])};
    if (!height || *height == 0 || *height >= LOCKTIME_THRESHOLD || util::ToString(*height) != args[PARTIES]) {
        error = "qescrow(): invalid block height";
        return std::nullopt;
    }
    ret.height = *height;
    return ret;
}

std::optional<P2MRLeafInfo> ParseP2MRLeaf(std::span<const unsigned char> bytes)
{
    const CScript script(bytes.begin(), bytes.end());
    P2MRLeafInfo ret;
    auto pc{script.begin()};
    opcodetype opcode;
    std::vector<unsigned char> data;
    bool done{false}, has_ml{false};
    while (pc != script.end()) {
        // Whatever follows a check that does not verify would change what the leaf means.
        if (done || !script.GetOp(pc, opcode, data)) return std::nullopt;
        if (opcode > OP_16 || opcode == OP_RESERVED) return std::nullopt;
        const opcodetype pushed_by{opcode};
        if (!script.GetOp(pc, opcode)) return std::nullopt;
        const bool key32{data.size() == 32};
        if (opcode == OP_DROP) {
            if (!ret.checks.empty() || !key32) return std::nullopt;
        } else if (opcode == OP_CHECKLOCKTIMEVERIFY) {
            if (ret.locktime || !ret.checks.empty()) return std::nullopt;
            if (pushed_by >= OP_1 && pushed_by <= OP_16) {
                ret.locktime = CScript::DecodeOP_N(pushed_by);
            } else {
                if (data.empty() || data.size() > 5) return std::nullopt;
                try {
                    ret.locktime = CScriptNum(data, /*fRequireMinimal=*/true, 5).GetInt64();
                } catch (const scriptnum_error&) {
                    return std::nullopt;
                }
            }
            if (*ret.locktime <= 0 || !script.GetOp(pc, opcode) || opcode != OP_DROP) return std::nullopt;
        } else if (opcode == OP_CHECKSIGVERIFY) {
            if (!key32) return std::nullopt;
            ret.checks.push_back({std::nullopt, data});
        } else if (const auto scheme{PQSchemeFromOpcode(opcode)}) {
            if (opcode != OP_CHECKMLSIG && opcode != OP_CHECKMLSIGVERIFY && opcode != OP_CHECKSLHSIG && opcode != OP_CHECKSLHSIGVERIFY) return std::nullopt;
            if (data.size() != GetPQSchemeInfo(*scheme).pubkey_size) return std::nullopt;
            done = opcode == OP_CHECKMLSIG || opcode == OP_CHECKSLHSIG;
            has_ml |= *scheme == PQScheme::MLDSA44;
            ret.checks.push_back({scheme, data});
        } else {
            return std::nullopt;
        }
    }
    if (!done) return std::nullopt;
    ret.emergency = !has_ml;
    return ret;
}

bool CheckP2MRLeaf(const uint256& root, std::span<const unsigned char> script, std::span<const unsigned char> control)
{
    if (control.size() < P2MR_CONTROL_BASE_SIZE || control.size() > P2MR_CONTROL_MAX_SIZE || (control.size() - P2MR_CONTROL_BASE_SIZE) % 32 != 0) return false;
    if (control[0] != P2MR_TAPSCRIPT_CONTROL) return false;
    uint256 hash{ComputeTapleafHash(TAPROOT_LEAF_TAPSCRIPT, script)};
    for (size_t i{P2MR_CONTROL_BASE_SIZE}; i < control.size(); i += 32) hash = ComputeTapbranchHash(hash, control.subspan(i, 32));
    return hash == root;
}

CScript GetScriptForP2MR(const uint256& root)
{
    return CScript() << OP_2 << ToByteVector(root);
}

std::optional<uint256> GetP2MRRoot(const CScript& script_pubkey)
{
    int version;
    std::vector<unsigned char> program;
    if (!script_pubkey.IsWitnessProgram(version, program) || version != 2 || program.size() != WITNESS_V2_P2MR_SIZE) return std::nullopt;
    return uint256{program};
}

script_verify_flags GetWalletVerifyFlags(const CScript& script_pubkey)
{
    if (!GetP2MRRoot(script_pubkey)) return STANDARD_SCRIPT_VERIFY_FLAGS;
    return STANDARD_SCRIPT_VERIFY_FLAGS | SCRIPT_VERIFY_P2MR | SCRIPT_VERIFY_P2MR_PQSIG | SCRIPT_VERIFY_PQ_REQUIRED;
}
