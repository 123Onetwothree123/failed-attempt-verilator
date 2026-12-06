// Real-layout cross-slice edge benchmark for the g192 K=64 owner map.
//
//   inbox[4][4][104]  (producer x target x word, ~13 KB, cache-line aligned)
//   fields[5201]      (class-0 field array, ~41 KB, cache-line aligned)
//
// Replays the per-phase edge schedule produced by cross_edge_prepare.py.
// Modes:
//   total    edges + inbox drain + barrier
//   drain    inbox drain + barrier (no edge writes)
//   barrier  barrier only
// The extra cost of the real design per phase is total - barrier; the edge
// part alone is total - drain.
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

constexpr int kT = 4;
constexpr int kMaxWords = 104;
constexpr int kMaxFields = 5201;
constexpr int kReps = 5;

struct Edge {
  uint16_t producer;
  uint16_t target;
  uint16_t group;
  uint16_t field;
};

struct Barrier {
  alignas(64) std::atomic<uint32_t> count{0};
  alignas(64) std::atomic<uint32_t> sense{0};
  uint32_t n = 1;

  void wait(uint32_t& local) {
    local ^= 1u;
    if (count.fetch_add(1, std::memory_order_acq_rel) + 1 == n) {
      count.store(0, std::memory_order_relaxed);
      sense.store(local, std::memory_order_release);
    } else {
      while (sense.load(std::memory_order_acquire) != local) {
        asm volatile("pause" ::: "memory");
      }
    }
  }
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

alignas(64) std::atomic<uint64_t> g_fields[kMaxFields];
alignas(64) std::atomic<uint64_t> g_inbox[kT][kT][kMaxWords];

struct Schedule {
  uint32_t n_phases = 0;
  uint32_t n_groups = 0;
  uint32_t n_words = 0;
  uint32_t n_fields = 0;
  std::vector<uint8_t> owner;
  std::vector<uint16_t> group_field;
  std::vector<std::vector<Edge>> phases;
};

bool load_schedule(const char* path, Schedule& s) {
  FILE* f = std::fopen(path, "rb");
  if (!f) return false;
  char magic[4];
  if (std::fread(magic, 1, 4, f) != 4
      || std::memcmp(magic, "CES1", 4) != 0) {
    std::fclose(f);
    return false;
  }
  uint32_t h[4];
  if (std::fread(h, sizeof(uint32_t), 4, f) != 4) {
    std::fclose(f);
    return false;
  }
  s.n_phases = h[0];
  s.n_groups = h[1];
  s.n_words = h[2];
  s.n_fields = h[3];
  if (s.n_groups > 4096 || s.n_words > kMaxWords || s.n_fields > kMaxFields) {
    std::fclose(f);
    return false;
  }
  s.owner.resize(s.n_groups);
  s.group_field.resize(s.n_groups);
  if (std::fread(s.owner.data(), 1, s.n_groups, f) != s.n_groups
      || std::fread(s.group_field.data(), 2, s.n_groups, f) != s.n_groups) {
    std::fclose(f);
    return false;
  }
  s.phases.resize(s.n_phases);
  for (uint32_t p = 0; p < s.n_phases; ++p) {
    uint32_t n;
    if (std::fread(&n, sizeof(n), 1, f) != 1) {
      std::fclose(f);
      return false;
    }
    s.phases[p].resize(n);
    if (n
        && std::fread(s.phases[p].data(), sizeof(Edge), n, f) != n) {
      std::fclose(f);
      return false;
    }
  }
  std::fclose(f);
  return true;
}

double run_mode(const Schedule& s, const std::vector<int>& cpus,
                const std::string& mode, int rep) {
  uint64_t total_edges = 0;
  std::vector<std::vector<std::vector<Edge>>> by_thread(
      kT, std::vector<std::vector<Edge>>(s.n_phases));
  for (uint32_t p = 0; p < s.n_phases; ++p) {
    for (const Edge& e : s.phases[p]) {
      by_thread[e.producer][p].push_back(e);
      ++total_edges;
    }
  }
  std::vector<std::vector<int>> owned(kT);
  for (uint32_t g = 0; g < s.n_groups; ++g) {
    owned[s.owner[g]].push_back(int(g) / 8);
  }
  for (int q = 0; q < kT; ++q) {
    std::sort(owned[q].begin(), owned[q].end());
    owned[q].erase(std::unique(owned[q].begin(), owned[q].end()),
                   owned[q].end());
  }

  Barrier barrier;
  barrier.n = kT;
  std::atomic<bool> start{false};
  std::vector<uint64_t> sinks(kT, 0);
  std::vector<std::thread> pool;
  for (int tid = 1; tid < kT; ++tid) {
    pool.emplace_back([&, tid] {
      pin_to(cpus[tid % cpus.size()]);
      while (!start.load(std::memory_order_acquire)) {
        asm volatile("pause" ::: "memory");
      }
      uint32_t local = 0;
      uint64_t sink = 0;
      uint64_t v = uint64_t(tid) << 40;
      for (uint32_t p = 0; p < s.n_phases; ++p) {
        if (mode != "barrier") {
          if (mode == "total") {
            for (const Edge& e : by_thread[tid][p]) {
              const uint64_t nv = ++v;
              const uint64_t old =
                  g_fields[e.field].load(std::memory_order_relaxed);
              g_fields[e.field].store(nv, std::memory_order_relaxed);
              if (nv != old) {
                g_inbox[e.producer][e.target][e.group / 8].fetch_or(
                    1ull << (e.group % 8), std::memory_order_release);
              }
            }
          }
          for (int p2 = 0; p2 < kT; ++p2) {
            for (int w : owned[tid]) {
              const uint64_t m =
                  g_inbox[p2][tid][w].exchange(0,
                                               std::memory_order_acquire);
              if (m) {
                for (int b = 0; b < 8; ++b) {
                  if (m & (1ull << b)) {
                    const int g = w * 8 + b;
                    if (g < int(s.n_groups)) {
                      sink += g_fields[s.group_field[g]].load(
                          std::memory_order_relaxed);
                    }
                  }
                }
              }
            }
          }
        }
        barrier.wait(local);
      }
      sinks[tid] = sink;
    });
  }
  pin_to(cpus[0]);
  start.store(true, std::memory_order_release);
  const double t0 = now_ns();
  uint32_t local0 = 0;
  uint64_t sink0 = 0;
  uint64_t v0 = 0;
  for (uint32_t p = 0; p < s.n_phases; ++p) {
    if (mode != "barrier") {
      if (mode == "total") {
        for (const Edge& e : by_thread[0][p]) {
          const uint64_t nv = ++v0;
          const uint64_t old =
              g_fields[e.field].load(std::memory_order_relaxed);
          g_fields[e.field].store(nv, std::memory_order_relaxed);
          if (nv != old) {
            g_inbox[e.producer][e.target][e.group / 8].fetch_or(
                1ull << (e.group % 8), std::memory_order_release);
          }
        }
      }
      for (int p2 = 0; p2 < kT; ++p2) {
        for (int w : owned[0]) {
          const uint64_t m = g_inbox[p2][0][w].exchange(
              0, std::memory_order_acquire);
          if (m) {
            for (int b = 0; b < 8; ++b) {
              if (m & (1ull << b)) {
                const int g = w * 8 + b;
                if (g < int(s.n_groups)) {
                  sink0 += g_fields[s.group_field[g]].load(
                      std::memory_order_relaxed);
                }
              }
            }
          }
        }
      }
    }
    barrier.wait(local0);
  }
  for (auto& t : pool) t.join();
  const double t1 = now_ns();
  volatile uint64_t s0 = sink0;
  for (uint64_t x : sinks) s0 ^= x;
  (void)s0;
  const double per_phase = (t1 - t0) / double(s.n_phases);
  std::printf("%s,%d,%.3f,%.3f,%llu\n", mode.c_str(), rep, per_phase,
              per_phase / 1e3,
              (unsigned long long)(total_edges / s.n_phases));
  return per_phase;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 4) {
    std::fprintf(stderr,
                 "usage: %s <schedule.bin> <total|drain|barrier> <cpus>\n",
                 argv[0]);
    return 2;
  }
  Schedule s;
  if (!load_schedule(argv[1], s)) {
    std::fprintf(stderr, "cannot load %s\n", argv[1]);
    return 2;
  }
  const std::string mode = argv[2];
  std::vector<int> cpus;
  {
    char* copy = strdup(argv[3]);
    for (char* tok = strtok(copy, ","); tok != nullptr;
         tok = strtok(nullptr, ",")) {
      cpus.push_back(atoi(tok));
    }
    free(copy);
  }
  if (cpus.empty()) return 2;
  std::printf("mode,rep,ns_per_phase,us_per_phase,edges_per_phase\n");
  for (int rep = 0; rep < kReps; ++rep) {
    run_mode(s, cpus, mode, rep);
  }
  return 0;
}
