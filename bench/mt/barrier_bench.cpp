// Barrier microbenchmark for the M1 MT design.
//
// Variants: sense-reversing spin (with and without an OR reduction), spin with
// sched_yield on oversubscription, and a condition-variable barrier for
// comparison. Measures ns/barrier at T=1..8 with 0 and 250 integer ops per
// thread per iteration. SPDX-License-Identifier: LGPL-3.0-only

#include <pthread.h>
#include <sched.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <thread>
#include <vector>

namespace {

constexpr uint64_t kWorkSeed = 0x9e3779b97f4a7c15ull;

struct SpinBarrier {
  alignas(64) std::atomic<uint32_t> count{0};
  alignas(64) std::atomic<uint32_t> sense{0};
  alignas(64) std::atomic<uint32_t> reduce{0};
  alignas(64) uint32_t n = 1;
  bool use_reduce = false;
  bool yield_spin = false;

  explicit SpinBarrier(uint32_t threads) : n(threads) {}

  uint32_t wait(uint32_t& local, uint32_t add) {
    if (use_reduce) reduce.fetch_or(add, std::memory_order_relaxed);
    local ^= 1;
    uint32_t arrived = count.fetch_add(1, std::memory_order_acq_rel) + 1;
    if (arrived == n) {
      count.store(0, std::memory_order_relaxed);
      sense.store(local, std::memory_order_release);
    } else {
      uint32_t spins = 0;
      while (sense.load(std::memory_order_acquire) != local) {
        asm volatile("pause" ::: "memory");
        if (yield_spin && (++spins & 0x3ffu) == 0) sched_yield();
      }
    }
    if (use_reduce) return reduce.exchange(0, std::memory_order_acq_rel);
    return 0;
  }
};

struct DisseminationBarrier {
  struct alignas(64) Slot {
    std::atomic<uint32_t> flag[2][4];
    std::atomic<uint32_t> value{0};
    Slot() {
      for (int a = 0; a < 2; ++a)
        for (int b = 0; b < 4; ++b) flag[a][b].store(0);
    }
  };
  Slot slots[8];
  uint32_t n = 1;
  uint32_t rounds = 0;
  bool use_reduce = false;

  explicit DisseminationBarrier(uint32_t threads) : n(threads) {
    while ((1u << rounds) < n) ++rounds;
  }

  uint32_t wait(uint32_t tid, uint32_t& round, uint32_t add) {
    if (use_reduce) slots[tid].value.store(add, std::memory_order_relaxed);
    uint32_t r = ++round;
    uint32_t p = r & 1u;
    for (uint32_t k = 0; k < rounds; ++k) {
      uint32_t partner = (tid + (1u << k)) % n;
      slots[partner].flag[p][k].store(r, std::memory_order_release);
      uint32_t spins = 0;
      while (slots[tid].flag[p][k].load(std::memory_order_acquire) != r) {
        asm volatile("pause" ::: "memory");
        if ((++spins & 0x3ffu) == 0) sched_yield();
      }
    }
    if (!use_reduce) return 0;
    uint32_t red = 0;
    for (uint32_t i = 0; i < n; ++i)
      red |= slots[i].value.load(std::memory_order_relaxed);
    return red;
  }
};

struct CvBarrier {
  std::mutex m;
  std::condition_variable cv;
  uint32_t n = 1;
  uint32_t count = 0;
  uint32_t gen = 0;

  explicit CvBarrier(uint32_t threads) : n(threads) {}

  void wait() {
    std::unique_lock<std::mutex> lock(m);
    uint32_t my = gen;
    if (++count == n) {
      count = 0;
      ++gen;
      cv.notify_all();
    } else {
      cv.wait(lock, [&] { return gen != my; });
    }
  }
};

uint64_t work(uint64_t seed, int ops) {
  uint64_t x = seed;
  for (int i = 0; i < ops; ++i) {
    x ^= x >> 17;
    x *= kWorkSeed;
    x += static_cast<uint64_t>(i);
    x ^= x << 13;
  }
  return x;
}

void pin_to(int cpu) {
  cpu_set_t set;
  CPU_ZERO(&set);
  CPU_SET(cpu, &set);
  pthread_setaffinity_np(pthread_self(), sizeof(set), &set);
}

struct Args {
  SpinBarrier* spin = nullptr;
  DisseminationBarrier* diss = nullptr;
  CvBarrier* cv = nullptr;
  std::vector<int>* cpus = nullptr;
  int tid = 0;
  int iterations = 0;
  int work_ops = 0;
  int kind = 0;
  uint32_t round = 0;
  uint64_t sink = 0;
};

void run_worker(Args* a) {
  pin_to((*a->cpus)[a->tid % a->cpus->size()]);
  uint32_t local = 0;
  uint64_t acc = a->tid + 1;
  for (int i = 0; i < a->iterations; ++i) {
    if (a->work_ops) acc = work(acc, a->work_ops);
    if (a->kind <= 2) {
      uint32_t red = a->spin->wait(local, static_cast<uint32_t>(a->tid + 1));
      acc ^= red;
    } else if (a->kind == 3) {
      a->cv->wait();
    } else {
      uint32_t red = a->diss->wait(static_cast<uint32_t>(a->tid), a->round,
                                   static_cast<uint32_t>(a->tid + 1));
      acc ^= red;
    }
  }
  a->sink = acc;
}

double bench(int threads, int iterations, int work_ops, int variant,
             std::vector<int>& cpus) {
  SpinBarrier spin(static_cast<uint32_t>(threads));
  spin.use_reduce = (variant == 1);
  spin.yield_spin = (variant == 2);
  CvBarrier cv(static_cast<uint32_t>(threads));
  DisseminationBarrier diss(static_cast<uint32_t>(threads));
  diss.use_reduce = (variant == 5);
  std::vector<Args> args(static_cast<size_t>(threads));
  for (int i = 0; i < threads; ++i) {
    args[i].spin = &spin;
    args[i].cv = &cv;
    args[i].diss = &diss;
    args[i].cpus = &cpus;
    args[i].tid = i;
    args[i].iterations = iterations;
    args[i].work_ops = work_ops;
    args[i].kind = variant;
  }
  auto start = std::chrono::steady_clock::now();
  std::vector<std::thread> pool;
  pool.reserve(static_cast<size_t>(threads));
  for (int i = 1; i < threads; ++i) pool.emplace_back(run_worker, &args[i]);
  pin_to(cpus[0]);
  run_worker(&args[0]);
  for (auto& t : pool) t.join();
  auto end = std::chrono::steady_clock::now();
  double ns = std::chrono::duration<double, std::nano>(end - start).count();
  volatile uint64_t sink = 0;
  for (int i = 0; i < threads; ++i) sink ^= args[i].sink;
  (void)sink;
  return ns / iterations;
}

}  // namespace

int main(int argc, char** argv) {
  std::vector<int> cpus;
  const char* spec = (argc > 1) ? argv[1] : "3,4,5";
  {
    char* copy = strdup(spec);
    for (char* tok = strtok(copy, ","); tok != nullptr;
         tok = strtok(nullptr, ",")) {
      cpus.push_back(atoi(tok));
    }
    free(copy);
  }
  if (cpus.empty()) {
    std::fprintf(stderr, "no cpus\n");
    return 2;
  }
  pin_to(cpus[0]);
  const int ncpu = static_cast<int>(cpus.size());
  std::printf("cpus=%s n_cpus=%d\n", spec, ncpu);
  std::printf("threads,work_ops,variant,ns_per_barrier,iterations,oversubscribed\n");
  const char* names[] = {"spin_padded", "spin_padded_or", "spin_yield", "cv",
                         "dissemination", "dissemination_or"};
  for (int threads : {1, 2, 3, 4, 8}) {
    for (int work_ops : {0, 250}) {
      const bool over = threads > ncpu;
      for (int variant : {0, 1, 2, 3, 4, 5}) {
        if (over && (variant == 0 || variant == 1)) continue;
        if (variant >= 4 && threads >= 4) continue;
        int iterations = work_ops == 0 ? 20000 : 2000;
        if (threads == 3) iterations = work_ops == 0 ? 10000 : 1000;
        if (over) iterations = 300;
        bench(threads, 10, work_ops, variant, cpus);
        double ns = bench(threads, iterations, work_ops, variant, cpus);
        std::printf("%d,%d,%s,%.2f,%d,%d\n", threads, work_ops,
                    names[variant], ns, iterations, over ? 1 : 0);
        std::fflush(stdout);
      }
    }
  }
  return 0;
}
