// SPDX-FileCopyrightText: 2026-2026 Wilson Snyder
// SPDX-License-Identifier: LGPL-3.0-only OR Artistic-2.0

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "model.h"

namespace {

int find_port(const std::string& name) {
  const int n = gsim_port_count();
  for (int i = 0; i < n; ++i) {
    if (name == gsim_port_name(i)) return i;
  }
  return -1;
}

void print_cycle(const GsimModel& model) {
  std::printf("cycle %llu", (unsigned long long)model.cycle());
  const int n = gsim_port_count();
  for (int i = 0; i < n; ++i) {
    const int lanes = gsim_port_lane_count(i);
    std::printf(" %s=0x", gsim_port_name(i));
    for (int lane = lanes - 1; lane >= 0; --lane) {
      std::printf("%016llx",
                  (unsigned long long)gsim_port_get_lane(model, i, lane));
    }
  }
  std::printf(" finished=%d\n", model.finished() ? 1 : 0);
}

}

int main(int argc, char** argv) {
  if (argc != 2) {
    std::fprintf(stderr, "usage: %s <plan>\n", argv[0]);
    return 2;
  }
  std::ifstream plan(argv[1]);
  if (!plan) {
    std::fprintf(stderr, "cannot open plan: %s\n", argv[1]);
    return 2;
  }
  GsimModel model;
  std::string line;
  while (std::getline(plan, line)) {
    const std::size_t hash = line.find('#');
    if (hash != std::string::npos) line.erase(hash);
    std::istringstream ls(line);
    std::string cmd;
    if (!(ls >> cmd)) continue;
    if (cmd == "setx") {
      std::string name;
      if (!(ls >> name)) {
        std::fprintf(stderr, "bad setx: %s\n", line.c_str());
        return 2;
      }
      const int port = find_port(name);
      if (port < 0 || !gsim_port_is_input(port)) {
        std::fprintf(stderr, "no input port: %s\n", name.c_str());
        return 2;
      }
      std::vector<uint64_t> lanes;
      std::string token;
      while (ls >> token) {
        lanes.push_back(std::strtoull(token.c_str(), nullptr, 16));
      }
      gsim_port_set_lanes(model, port, lanes.data(), (int)lanes.size());
    } else if (cmd == "step") {
      unsigned long long count = 1;
      if (!(ls >> count)) count = 1;
      for (unsigned long long i = 0; i < count; ++i) model.step();
    } else if (cmd == "print") {
      print_cycle(model);
    } else if (cmd == "finished") {
      std::printf("finished %d\n", model.finished() ? 1 : 0);
    } else {
      std::fprintf(stderr, "bad command: %s\n", cmd.c_str());
      return 2;
    }
  }
#ifdef GSIM_PROFILE
  std::printf("profile checked=%llu active=%llu ops=%llu\n",
              (unsigned long long)model.profile_groups_checked(),
              (unsigned long long)model.profile_groups_active(),
              (unsigned long long)model.profile_ops_evaluated());
#endif
  return 0;
}
