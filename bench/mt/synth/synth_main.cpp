// SPDX-FileCopyrightText: 2026-2026 Wilson Snyder
// SPDX-License-Identifier: LGPL-3.0-only OR Artistic-2.0
//
// Driver for the synthetic independent-bank benchmark.  It only uses the
// gsim_port_* ABI so the same binary source builds against every T model.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "model.h"

namespace {

int find_port(const char* name) {
  const int n = gsim_port_count();
  for (int i = 0; i < n; ++i) {
    if (std::strcmp(name, gsim_port_name(i)) == 0) return i;
  }
  return -1;
}

uint64_t port_value(const GsimModel& model, int port) {
  const int lanes = gsim_port_lane_count(port);
  uint64_t value = 0;
  for (int lane = 0; lane < lanes; ++lane) {
    value ^= gsim_port_get_lane(model, port, lane) << (lane & 63);
  }
  return value;
}

}  // namespace

int main(int argc, char** argv) {
  uint64_t cycles = 20000;
  uint64_t every = 64;
  bool stream_on = false;
  for (int i = 1; i < argc; ++i) {
    if (std::strncmp(argv[i], "--every=", 8) == 0) {
      every = std::strtoull(argv[i] + 8, nullptr, 0);
    } else if (std::strcmp(argv[i], "--stream") == 0) {
      stream_on = true;
    } else {
      cycles = std::strtoull(argv[i], nullptr, 0);
    }
  }
  if (every == 0) every = 1;

  const int clock = find_port("clock");
  const int reset = find_port("reset");
  if (clock < 0 || reset < 0 || !gsim_port_is_input(clock) ||
      !gsim_port_is_input(reset)) {
    std::fprintf(stderr, "missing clock/reset input ports\n");
    return 2;
  }

  std::vector<int> outputs;
  for (int i = 0; i < gsim_port_count(); ++i) {
    if (!gsim_port_is_input(i)) outputs.push_back(i);
  }

  GsimModel model;
  gsim_port_set(model, reset, 0);
  gsim_port_set(model, clock, 1);

  uint64_t checksum = 0;
  uint64_t stream = 1469598103934665603ull;  // FNV-1a over every output/cycle
  for (uint64_t c = 1; c <= cycles; ++c) {
    model.step();
    const bool snap = (c % every) == 0;
    for (int port : outputs) {
      const uint64_t value = port_value(model, port);
      if (stream_on) {
        stream ^= value;
        stream *= 1099511628211ull;
      }
      if (snap) checksum ^= value;
    }
  }
  uint64_t final_xor = 0;
  for (int port : outputs) final_xor ^= port_value(model, port);

  std::printf("cycles=%llu checksum=%016llx stream=%016llx final=%016llx "
              "ports=%d\n",
              static_cast<unsigned long long>(cycles),
              static_cast<unsigned long long>(checksum),
              static_cast<unsigned long long>(stream),
              static_cast<unsigned long long>(final_xor),
              static_cast<int>(outputs.size()));
  return 0;
}
