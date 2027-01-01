// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <chain.h>
#include <chainparams.h>
#include <interfaces/chain.h>
#include <node/types.h>
#include <rpc/util.h>
#include <univalue.h>
#include <util/string.h>
#include <util/time.h>
#include <wallet/pqspkm.h>
#include <wallet/rpc/util.h>
#include <wallet/wallet.h>
#include <wallet/walletdb.h>

namespace wallet {
static PqScriptPubKeyMan& EnsurePqKeys(const CWallet& wallet) EXCLUSIVE_LOCKS_REQUIRED(wallet.cs_wallet)
{
    PqScriptPubKeyMan* ret{wallet.GetPqScriptPubKeyMan()};
    if (!ret) throw JSONRPCError(RPC_WALLET_ERROR, "This wallet has no post-quantum keys");
    return *ret;
}

RPCHelpMan exportpqseed()
{
    return RPCHelpMan{
        "exportpqseed",
        "Show the seed of this wallet. Every address and escrow key comes from it, so it alone restores all coins\n"
        "with importpqseed. Whoever sees it can spend them.\n",
        {},
        RPCResult{
            RPCResult::Type::OBJ, "", "",
            {
                {RPCResult::Type::STR, "seed", "The seed, with a checksum"},
                {RPCResult::Type::NUM_TIME, "timestamp", "When the first key was made. Give it to importpqseed to shorten the search."},
                {RPCResult::Type::ARR, "next", "How many receiving addresses, change addresses and escrow keys have been used. Give it to importpqseed, so that none is handed out again.",
                    {{RPCResult::Type::NUM, "", "Number used"}}},
            }},
        RPCExamples{HelpExampleCli("exportpqseed", "") + HelpExampleRpc("exportpqseed", "")},
        [&](const RPCHelpMan& self, const JSONRPCRequest& request) -> UniValue
        {
            const std::shared_ptr<const CWallet> wallet{GetWalletForJSONRPCRequest(request)};
            if (!wallet) return UniValue::VNULL;
            LOCK(wallet->cs_wallet);
            EnsureWalletIsUnlocked(*wallet);
            const PqScriptPubKeyMan& spkm{EnsurePqKeys(*wallet)};
            const auto seed{spkm.GetSeedText()};
            if (!seed) throw JSONRPCError(RPC_WALLET_ERROR, "The seed could not be read");
            UniValue ret(UniValue::VOBJ);
            ret.pushKV("seed", *seed);
            ret.pushKV("timestamp", spkm.GetTimeFirstKey());
            UniValue next(UniValue::VARR);
            for (const uint32_t index : spkm.GetNextIndexes()) next.push_back(index);
            ret.pushKV("next", std::move(next));
            return ret;
        },
    };
}

RPCHelpMan getnewpqkey()
{
    return RPCHelpMan{
        "getnewpqkey",
        "Make the public keys of one party of a qescrow() descriptor. This wallet can then sign for it.\n",
        {},
        RPCResult{RPCResult::Type::STR_HEX, "", "Schnorr, ML-DSA-44 and SLH-DSA-SHA2-128s public keys, 1376 bytes together"},
        RPCExamples{HelpExampleCli("getnewpqkey", "") + HelpExampleRpc("getnewpqkey", "")},
        [&](const RPCHelpMan& self, const JSONRPCRequest& request) -> UniValue
        {
            const std::shared_ptr<CWallet> wallet{GetWalletForJSONRPCRequest(request)};
            if (!wallet) return UniValue::VNULL;
            LOCK(wallet->cs_wallet);
            EnsureWalletIsUnlocked(*wallet);
            const auto key{EnsurePqKeys(*wallet).GetNewPartyKey()};
            if (!key) throw JSONRPCError(RPC_WALLET_ERROR, util::ErrorString(key).original);
            return key->ToString();
        },
    };
}

RPCHelpMan importpqseed()
{
    return RPCHelpMan{
        "importpqseed",
        "Restore a wallet from the seed shown by exportpqseed, and look for its coins in the block chain.\n"
        "The wallet must have been made with blank=true. Labels and notes are not part of the seed.\n"
        "The block chain does not show which escrow keys were handed out. This wallet signs for the first " + util::ToString(PqScriptPubKeyMan::PARTY_SEARCH) + " after\n"
        "the number in next, and more after keypoolrefill with a larger number. New ones start " + util::ToString(PqScriptPubKeyMan::PARTY_RESTORE_GAP) + " after it.\n",
        {
            {"seed", RPCArg::Type::STR, RPCArg::Optional::NO, "The seed"},
            {"timestamp", RPCArg::Type::NUM, RPCArg::Default{0}, "When the first key of the wallet was made, in " + UNIX_EPOCH_TIME + ". 0 searches the whole block chain."},
            {"next", RPCArg::Type::ARR, RPCArg::DefaultHint{"none known"}, "The numbers shown by exportpqseed. Without them, receiving addresses that were handed out but never paid are handed out again.",
                {{"used", RPCArg::Type::NUM, RPCArg::Optional::OMITTED, "Number used"}}},
        },
        RPCResult{
            RPCResult::Type::OBJ, "", "",
            {
                {RPCResult::Type::BOOL, "complete", "False if some blocks could not be searched, because they were pruned"},
            }},
        RPCExamples{HelpExampleCli("importpqseed", "\"qgtmseed1...\" 1797500000 \"[12,5,3]\"")},
        [&](const RPCHelpMan& self, const JSONRPCRequest& request) -> UniValue
        {
            const std::shared_ptr<CWallet> wallet{GetWalletForJSONRPCRequest(request)};
            if (!wallet) return UniValue::VNULL;

            wallet->BlockUntilSyncedToCurrentChain();
            WalletRescanReserver reserver(*wallet);
            if (!reserver.reserve(/*with_passphrase=*/true)) {
                throw JSONRPCError(RPC_WALLET_ERROR, "Wallet is currently rescanning. Abort existing rescan or wait.");
            }
            // The passphrase is needed to derive more addresses while searching.
            LOCK(wallet->m_relock_mutex);

            const auto seed{PqScriptPubKeyMan::ParseSeedText(request.params[0].get_str())};
            if (!seed) throw JSONRPCError(RPC_INVALID_ADDRESS_OR_KEY, "Not a valid seed. Check for typing errors.");
            const int64_t timestamp{request.params[1].isNull() ? 0 : request.params[1].getInt<int64_t>()};
            if (timestamp < 0) throw JSONRPCError(RPC_INVALID_PARAMETER, "Invalid timestamp");
            std::array<uint32_t, 3> next{};
            if (!request.params[2].isNull()) {
                const UniValue& numbers{request.params[2].get_array()};
                if (numbers.size() != next.size()) throw JSONRPCError(RPC_INVALID_PARAMETER, "next must have three numbers");
                for (size_t i{0}; i < next.size(); ++i) {
                    const int64_t number{numbers[i].getInt<int64_t>()};
                    if (number < 0 || number > PqScriptPubKeyMan::MAX_INDEX) throw JSONRPCError(RPC_INVALID_PARAMETER, strprintf("The numbers in next must be between 0 and %d", PqScriptPubKeyMan::MAX_INDEX));
                    next[i] = number;
                }
            }
            next[PqScriptPubKeyMan::PARTY] = std::min(next[PqScriptPubKeyMan::PARTY] + PqScriptPubKeyMan::PARTY_RESTORE_GAP, PqScriptPubKeyMan::MAX_INDEX);
            {
                LOCK(wallet->cs_wallet);
                if (!Params().GetConsensus().fPostQuantum) throw JSONRPCError(RPC_WALLET_ERROR, "This is not a post-quantum chain");
                if (wallet->IsWalletFlagSet(WALLET_FLAG_DISABLE_PRIVATE_KEYS)) throw JSONRPCError(RPC_WALLET_ERROR, "This wallet has private keys disabled");
                if (!wallet->GetAllScriptPubKeyMans().empty()) throw JSONRPCError(RPC_WALLET_ERROR, "This wallet already has keys. Create one with blank=true.");
                EnsureWalletIsUnlocked(*wallet);
                // A time after the last block, for example one in milliseconds, would search nothing and look complete.
                int64_t tip_time{0};
                CHECK_NONFATAL(wallet->chain().findBlock(wallet->GetLastBlockHash(), interfaces::FoundBlock().time(tip_time)));
                if (timestamp > std::max(tip_time, GetTime()) + MAX_FUTURE_BLOCK_TIME) throw JSONRPCError(RPC_INVALID_PARAMETER, "The timestamp is in the future. It must be in seconds.");
                bool stored{false};
                try {
                    stored = RunWithinTxn(wallet->GetDatabase(), "import post-quantum seed", [&](WalletBatch& batch) EXCLUSIVE_LOCKS_REQUIRED(wallet->cs_wallet) {
                        wallet->SetupPqScriptPubKeyMan(batch, *seed, std::max<int64_t>(timestamp, 1), next);
                        return true;
                    });
                } catch (const std::runtime_error& e) {
                    wallet->WalletLogPrintf("importpqseed: %s\n", e.what());
                }
                if (!stored) {
                    wallet->ForgetPqScriptPubKeyMan();
                    throw JSONRPCError(RPC_WALLET_ERROR, "The seed could not be stored. Nothing was imported.");
                }
                wallet->ConnectScriptPubKeyManNotifiers();
                wallet->RefreshAllTXOs();
            }
            const int64_t scanned{wallet->RescanFromTime(timestamp, reserver, /*update=*/true)};
            wallet->ResubmitWalletTransactions(node::TxBroadcast::MEMPOOL_NO_BROADCAST, /*force=*/true);
            if (wallet->IsAbortingRescan()) throw JSONRPCError(RPC_MISC_ERROR, "Rescan aborted by user.");
            UniValue ret(UniValue::VOBJ);
            ret.pushKV("complete", scanned <= timestamp);
            return ret;
        },
    };
}
} // namespace wallet
