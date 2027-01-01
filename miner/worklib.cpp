// Small C interface over RandomX for the miner and the test tools. Build: tools/build_lib.sh
#include "randomx.h"
#include <atomic>
#include <cstdint>
#include <cstring>
#include <thread>
#include <vector>
struct Ctx { randomx_flags f; randomx_cache* c; randomx_dataset* d; std::vector<randomx_vm*> vm; std::atomic<bool> stop{false}; std::atomic<uint64_t> done{0}; };
extern "C" {
void wl_close(Ctx* x) { if (!x) return; for (auto v : x->vm) randomx_destroy_vm(v); if (x->d) randomx_release_dataset(x->d); if (x->c) randomx_release_cache(x->c); delete x; }
// full=1 uses the 2 GiB dataset. Returns null if memory is not available.
Ctx* wl_open(const void* key, int full, int threads) {
    auto* x = new Ctx{}; x->f = randomx_get_flags(); if (full) x->f = (randomx_flags)(x->f | RANDOMX_FLAG_FULL_MEM);
    if (!(x->c = randomx_alloc_cache(x->f))) { wl_close(x); return nullptr; }
    randomx_init_cache(x->c, key, 32);
    if (full) {
        if (!(x->d = randomx_alloc_dataset(x->f))) { wl_close(x); return nullptr; }
        unsigned long n = randomx_dataset_item_count(), each = n / threads; std::vector<std::thread> t;
        for (int i = 0; i < threads; ++i) { unsigned long s = i * each, c = i == threads - 1 ? n - s : each; t.emplace_back([=] { randomx_init_dataset(x->d, x->c, s, c); }); }
        for (auto& i : t) i.join();
        randomx_release_cache(x->c); x->c = nullptr;
    }
    for (int i = 0; i < threads; ++i) { auto* v = randomx_create_vm(x->f, x->c, x->d); if (!v) { wl_close(x); return nullptr; } x->vm.push_back(v); }
    return x;
}
void wl_hash(Ctx* x, const void* in, int len, void* out) { randomx_calculate_hash(x->vm[0], in, len, out); }
void wl_stop(Ctx* x) { x->stop = true; }
uint64_t wl_done(Ctx* x) { return x->done; }
// Search nonces [start, start+count) of an 80 byte header. target: 32 bytes little endian. Returns nonce or -1.
int64_t wl_grind(Ctx* x, const uint8_t* header, const uint8_t* target, uint32_t start, uint32_t count) {
    x->stop = false; std::atomic<int64_t> found{-1}; std::atomic<uint64_t> next{0}; std::vector<std::thread> t;
    for (auto* vm : x->vm) t.emplace_back([&, vm] {
        uint8_t h[80], o[32]; memcpy(h, header, 80);
        while (!x->stop && found < 0) {
            uint64_t i = next++; if (i >= count) return; uint32_t n = start + (uint32_t)i;
            for (int b = 0; b < 4; ++b) h[76 + b] = n >> (8 * b);
            randomx_calculate_hash(vm, h, 80, o); x->done++;
            int c = 0; for (int b = 31; b >= 0 && !c; --b) c = (int)o[b] - (int)target[b];
            if (c <= 0) { int64_t e = -1; found.compare_exchange_strong(e, n); }
        }
    });
    for (auto& i : t) i.join();
    return found;
}
}
