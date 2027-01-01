// Copyright (c) 2026-present The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <rxpow.h>

#include <arith_uint256.h>
#include <chain.h>
#include <crypto/rx/src/randomx.h>
#include <hash.h>
#include <logging.h>
#include <pow.h>
#include <streams.h>
#include <sync.h>
#include <util/check.h>
#include <util/hasher.h>

#include <algorithm>
#include <atomic>
#include <deque>
#include <exception>
#include <list>
#include <memory>
#include <mutex>
#include <thread>
#include <unordered_set>
#include <vector>

namespace rxpow {
namespace {

std::atomic<uint64_t> g_hash_count{0};

/** Without a cache or machine no block can be judged. Treating that as "invalid" would
 *  split this node off the chain, so end the process like any other out-of-memory case. */
[[noreturn]] void OutOfMemory()
{
    LogError("Out of memory for RandomX. Terminating.");
    std::terminate();
}

/** One initialised key cache plus the virtual machines that were created for it. */
class KeyCache
{
public:
    explicit KeyCache(const uint256& key) : m_key{key} {}

    ~KeyCache()
    {
        for (randomx_vm* vm : m_idle) randomx_destroy_vm(vm);
        if (m_cache) randomx_release_cache(m_cache);
    }

    KeyCache(const KeyCache&) = delete;
    KeyCache& operator=(const KeyCache&) = delete;

    const uint256& Key() const { return m_key; }

    uint256 Hash(std::span<const unsigned char> data)
    {
        std::call_once(m_once, [&] { Init(); });
        randomx_vm* vm{Acquire()};
        uint256 out;
        randomx_calculate_hash(vm, data.data(), data.size(), out.data());
        g_hash_count.fetch_add(1, std::memory_order_relaxed);
        LOCK(m_mutex);
        m_idle.push_back(vm);
        return out;
    }

private:
    void Init()
    {
        m_flags = randomx_get_flags();
        m_cache = randomx_alloc_cache(m_flags);
        if (!m_cache) {
            // The platform refused executable memory; the interpreter gives the same result.
            m_flags = static_cast<randomx_flags>(m_flags & ~RANDOMX_FLAG_JIT);
            m_cache = randomx_alloc_cache(m_flags);
        }
        if (!m_cache) OutOfMemory();
        randomx_init_cache(m_cache, m_key.data(), m_key.size());
    }

    randomx_vm* Acquire()
    {
        {
            LOCK(m_mutex);
            if (!m_idle.empty()) {
                randomx_vm* vm{m_idle.back()};
                m_idle.pop_back();
                return vm;
            }
        }
        randomx_vm* vm{randomx_create_vm(m_flags, m_cache, nullptr)};
        if (!vm) vm = randomx_create_vm(static_cast<randomx_flags>(m_flags & ~RANDOMX_FLAG_JIT), m_cache, nullptr);
        if (!vm) OutOfMemory();
        return vm;
    }

    const uint256 m_key;
    std::once_flag m_once;
    randomx_flags m_flags{RANDOMX_FLAG_DEFAULT};
    randomx_cache* m_cache{nullptr};
    Mutex m_mutex;
    std::vector<randomx_vm*> m_idle GUARDED_BY(m_mutex);
};

class Engine
{
public:
    void Configure(size_t max_caches, int threads) EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        m_max_caches = std::max<size_t>(1, max_caches);
        m_threads = std::max(1, threads);
        while (m_caches.size() > m_max_caches) m_caches.pop_back();
    }

    int Threads() EXCLUSIVE_LOCKS_REQUIRED(!m_mutex) { return WITH_LOCK(m_mutex, return m_threads); }

    std::shared_ptr<KeyCache> Get(const uint256& key) EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        for (auto it = m_caches.begin(); it != m_caches.end(); ++it) {
            if ((*it)->Key() == key) {
                m_caches.splice(m_caches.begin(), m_caches, it);
                return m_caches.front();
            }
        }
        // Drop the least recently used entry first so that its memory can be reused.
        while (m_caches.size() >= m_max_caches) m_caches.pop_back();
        m_caches.push_front(std::make_shared<KeyCache>(key));
        return m_caches.front();
    }

    bool Known(const uint256& id) EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        return WITH_LOCK(m_mutex, return m_known.contains(id));
    }

    void Remember(const uint256& id) EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        if (!m_known.insert(id).second) return;
        m_known_order.push_back(id);
        if (m_known_order.size() > MAX_KNOWN) {
            m_known.erase(m_known_order.front());
            m_known_order.pop_front();
        }
    }

private:
    static constexpr size_t MAX_KNOWN{20'000};

    Mutex m_mutex;
    size_t m_max_caches GUARDED_BY(m_mutex){2};
    int m_threads GUARDED_BY(m_mutex){2};
    std::list<std::shared_ptr<KeyCache>> m_caches GUARDED_BY(m_mutex);
    std::unordered_set<uint256, SaltedUint256Hasher> m_known GUARDED_BY(m_mutex);
    std::deque<uint256> m_known_order GUARDED_BY(m_mutex);
};

Engine& GetEngine()
{
    static Engine engine;
    return engine;
}

} // namespace

int64_t KeyHeight(int64_t height, const Consensus::Params& params)
{
    Assume(height >= 1);
    const int64_t epoch{params.nRxKeyInterval};
    const int64_t lag{params.nRxKeyLag};
    if (height <= epoch + lag) return 0;
    return (height - lag - 1) / epoch * epoch;
}

uint256 KeyForNext(const CBlockIndex* prev, const Consensus::Params& params)
{
    if (!prev) return uint256::ZERO;
    const CBlockIndex* key_block{prev->GetAncestor(KeyHeight(prev->nHeight + 1, params))};
    return Assert(key_block)->GetBlockHash();
}

uint256 Hash(const CBlockHeader& header, const uint256& key)
{
    DataStream ss{};
    ss << header;
    return GetEngine().Get(key)->Hash(MakeUCharSpan(ss));
}

bool Check(const CBlockHeader& header, const uint256& key, const Consensus::Params& params)
{
    if (!DeriveTarget(header.nBits, params.powLimit)) return false;
    const uint256 id{(HashWriter{} << header.GetHash() << key).GetHash()};
    if (GetEngine().Known(id)) return true;
    if (!CheckProofOfWorkImpl(Hash(header, key), header.nBits, params)) return false;
    GetEngine().Remember(id);
    return true;
}

bool CheckMany(std::span<const Job> jobs, const Consensus::Params& params)
{
    std::atomic<size_t> next{0};
    std::atomic<bool> ok{true};
    const auto work{[&] {
        while (ok.load(std::memory_order_relaxed)) {
            const size_t i{next.fetch_add(1)};
            if (i >= jobs.size()) return;
            if (!Check(jobs[i].header, jobs[i].key, params)) ok = false;
        }
    }};
    const size_t count{std::min<size_t>(jobs.size(), GetEngine().Threads())};
    std::vector<std::thread> threads;
    for (size_t i = 1; i < count; ++i) threads.emplace_back(work);
    work();
    for (auto& t : threads) t.join();
    return ok;
}

void Configure(size_t max_caches, int threads) { GetEngine().Configure(max_caches, threads); }

uint64_t HashCount() { return g_hash_count.load(); }

} // namespace rxpow
