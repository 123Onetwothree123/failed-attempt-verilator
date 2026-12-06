// Cross-slice field + pending inbox marginal-cost microbenchmark.
//
// Producer: atomic relaxed store of a 64-bit field, then
//   if (_t) inbox.fetch_or(mask, release)   (_t = value changed)
// Consumer: inbox.exchange(0, acquire), then read the field.
//
// Modes:
//   local <cpu>                     one thread, same operations, hot cache
//   pair  <cpu0,cpu1>               one producer / one consumer
//   four  <cpu0,cpu1,cpu2,cpu3> <E> <spread|hot>
// Four-thread mode: each thread produces E edges to other slices and drains
// its own inbox once per iteration; E=44 gives 176 edges per phase, close to
// the g192 K=64 rate of 174.8.
//
// SPDX-License-Identifier: LGPL-3.0-only

#include <pthread.h>
#include <sched.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>
#include <vector>

namespace {

constexpr int kReps = 3;
constexpr int kPairEdges = 200000;
constexpr int kFourEdges = 200000;

struct alignas(64) AU64 {
  std::atomic<uint64_t> v{0};
};

struct alignas(64) AU32 {
  std::atomic<uint32_t> v{0};
};

void pin_to(int cpu) {
  cpu_set_t set;
  CPU_ZERO(&set);
  CPU_SET(cpu, &set);
  pthread_setaffinity_np(pthread_self(), sizeof(set), &set);
}

double now_ns() {
  return std::chrono::duration<double, std::nano>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}

std::vector<int> parse_cpus(const char* spec) {
  std::vector<int> cpus;
  char* copy = strdup(spec);
  for (char* tok = strtok(copy, ","); tok != nullptr;
       tok = strtok(nullptr, ",")) {
    cpus.push_back(atoi(tok));
  }
  free(copy);
  return cpus;
}

// Returns per-edge wall ns for N edges per iteration, med 3 reps.
void run_pair(int c1, int c2, int N, int iters) {
  for (int rep = 0; rep < kReps; ++rep) {
    AU64 field;
    AU32 inbox;
    std::atomic<bool> start{false};
    std::atomic<bool> done{false};
    uint64_t sink = 0;
    uint64_t masks = 0;
    std::thread cons([&] {
      pin_to(c2);
      while (!start.load(std::memory_order_acquire)) {
        asm volatile("pause" ::: "memory");
      }
      uint64_t s = 0;
      uint64_t mcount = 0;
      for (;;) {
        uint32_t m = inbox.v.exchange(0, std::memory_order_acquire);
        if (m) {
          s += field.v.load(std::memory_order_relaxed);
          ++mcount;
        }
        if (done.load(std::memory_order_acquire)
            && inbox.v.load(std::memory_order_relaxed) == 0) {
          break;
        }
        asm volatile("pause" ::: "memory");
      }
      sink = s;
      masks = mcount;
    });
    pin_to(c1);
    start.store(true, std::memory_order_release);
    const double t0 = now_ns();
    uint64_t v = 0;
    for (int it = 0; it < iters; ++it) {
      for (int i = 0; i < N; ++i) {
        const uint64_t nv = ++v;
        const uint64_t old = field.v.load(std::memory_order_relaxed);
        field.v.store(nv, std::memory_order_relaxed);
        if (nv != old) inbox.v.fetch_or(1u, std::memory_order_release);
      }
    }
    const double t1 = now_ns();
    done.store(true, std::memory_order_release);
    cons.join();
    const double ns = (t1 - t0) / (double(iters) * N);
    std::printf("pair,%d-%d,%d,%d,%.3f,%.1f,%llu,%llu\n", c1, c2, N, rep,
                ns, (t1 - t0) / 1e3, (unsigned long long)masks,
                (unsigned long long)sink);
  }
}

void run_local(int cpu, int N, int iters) {
  for (int rep = 0; rep < kReps; ++rep) {
    AU64 field;
    AU32 inbox;
    pin_to(cpu);
    const double t0 = now_ns();
    uint64_t v = 0;
    uint64_t s = 0;
    uint64_t masks = 0;
    for (int it = 0; it < iters; ++it) {
      for (int i = 0; i < N; ++i) {
        const uint64_t nv = ++v;
        const uint64_t old = field.v.load(std::memory_order_relaxed);
        field.v.store(nv, std::memory_order_relaxed);
        if (nv != old) inbox.v.fetch_or(1u, std::memory_order_release);
        const uint32_t m = inbox.v.exchange(0, std::memory_order_acquire);
        if (m) {
          s += field.v.load(std::memory_order_relaxed);
          ++masks;
        }
      }
    }
    const double t1 = now_ns();
    const double ns = (t1 - t0) / (double(iters) * N);
    std::printf("local,%d,%d,%d,%.3f,%.1f,%llu,%llu\n", cpu, N, rep, ns,
                (t1 - t0) / 1e3, (unsigned long long)masks,
                (unsigned long long)s);
  }
}

void run_four(const std::vector<int>& cpus, int E, bool hot) {
  const int T = 4;
  for (int rep = 0; rep < kReps; ++rep) {
    AU64 field[4][4];
    AU32 inbox[4];
    std::atomic<bool> start{false};
    uint64_t sinks[4] = {0, 0, 0, 0};
    uint64_t masks[4] = {0, 0, 0, 0};
    std::vector<std::thread> pool;
    for (int tid = 0; tid < T; ++tid) {
      pool.emplace_back([&, tid] {
        pin_to(cpus[tid % cpus.size()]);
        while (!start.load(std::memory_order_acquire)) {
          asm volatile("pause" ::: "memory");
        }
        uint64_t s = 0;
        uint64_t v = uint64_t(tid) << 32;
        uint64_t mcount = 0;
        for (int it = 0; it < (kFourEdges / (4 * E)) + 1; ++it) {
          for (int e = 0; e < E; ++e) {
            int c;
            if (hot) {
              c = (tid == 0) ? 1 : 0;
            } else {
              c = (tid + 1 + (e % (T - 1))) % T;
            }
            const uint64_t nv = ++v;
            const uint64_t old =
                field[tid][c].v.load(std::memory_order_relaxed);
            field[tid][c].v.store(nv, std::memory_order_relaxed);
            if (nv != old) {
              inbox[c].v.fetch_or(1u << tid, std::memory_order_release);
            }
          }
          const uint32_t m =
              inbox[tid].v.exchange(0, std::memory_order_acquire);
          if (m) {
            for (int p = 0; p < T; ++p) {
              if (m & (1u << p)) {
                s += field[p][tid].v.load(std::memory_order_relaxed);
              }
            }
            ++mcount;
          }
        }
        sinks[tid] = s;
        masks[tid] = mcount;
      });
    }
    const double t0 = now_ns();
    start.store(true, std::memory_order_release);
    for (auto& t : pool) t.join();
    const double t1 = now_ns();
    const int iters = (kFourEdges / (4 * E)) + 1;
    const double ns_edge = (t1 - t0) / (double(iters) * 4 * E);
    const double phase_us = (t1 - t0) / 1e3 / iters;
    std::printf("four,%s,E=%d,%d,%.3f,%.3f,%llu,%llu\n",
                hot ? "hot" : "spread", E, rep, ns_edge, phase_us,
                (unsigned long long)(masks[0] + masks[1] + masks[2] + masks[3]),
                (unsigned long long)(sinks[0] ^ sinks[1] ^ sinks[2] ^ sinks[3]));
  }
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 3) {
    std::fprintf(stderr,
                 "usage: %s local <cpu> | pair <c0,c1> | four <c0,c1,c2,c3> "
                 "<E> <spread|hot>\n",
                 argv[0]);
    return 2;
  }
  const std::string mode = argv[1];
  if (mode == "local") {
    const std::vector<int> cpus = parse_cpus(argv[2]);
    if (cpus.empty()) return 2;
    for (int N : {1, 10, 50, 175, 500}) {
      const int iters = std::max(1, kPairEdges / N);
      run_local(cpus[0], N, iters);
    }
    return 0;
  }
  if (mode == "pair") {
    const std::vector<int> cpus = parse_cpus(argv[2]);
    if (cpus.size() < 2) return 2;
    for (int N : {1, 10, 50, 175, 500}) {
      const int iters = std::max(1, kPairEdges / N);
      run_pair(cpus[0], cpus[1], N, iters);
    }
    return 0;
  }
  if (mode == "four") {
    if (argc < 5) return 2;
    const std::vector<int> cpus = parse_cpus(argv[2]);
    if (cpus.size() < 4) return 2;
    const int E = atoi(argv[3]);
    const bool hot = std::strcmp(argv[4], "hot") == 0;
    run_four(cpus, E, hot);
    return 0;
  }
  std::fprintf(stderr, "unknown mode %s\n", mode.c_str());
  return 2;
}
