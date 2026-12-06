// SPDX-FileCopyrightText: 2026-2026 Wilson Snyder
// SPDX-License-Identifier: LGPL-3.0-only OR Artistic-2.0

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "model.h"

namespace {

int find_port(const std::string& name) {
  for (int i = 0; i < gsim_port_count(); ++i) {
    if (name == gsim_port_name(i)) return i;
  }
  return -1;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::fprintf(stderr, "usage: %s <trace> [output...]\n", argv[0]);
    return 2;
  }
  std::ifstream trace(argv[1]);
  if (!trace) {
    std::fprintf(stderr, "cannot open trace: %s\n", argv[1]);
    return 2;
  }
  std::string line;
  if (!std::getline(trace, line)) {
    std::fprintf(stderr, "empty trace: %s\n", argv[1]);
    return 2;
  }
  std::vector<std::string> names;
  std::vector<int> ports;
  {
    std::istringstream header(line);
    std::string token;
    header >> token;
    while (header >> token) {
      const int port = find_port(token);
      if (port < 0 || !gsim_port_is_input(port)) {
        std::fprintf(stderr, "no input port: %s\n", token.c_str());
        return 2;
      }
      names.push_back(token);
      ports.push_back(port);
    }
  }
  std::vector<int> compare;
  for (int i = 2; i < argc; ++i) {
    const int port = find_port(argv[i]);
    if (port < 0 || gsim_port_is_input(port)) {
      std::fprintf(stderr, "no output port: %s\n", argv[i]);
      return 2;
    }
    compare.push_back(port);
  }

  GsimModel model;
  unsigned long long cycle = 0;
  while (std::getline(trace, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::istringstream values(line);
    for (std::size_t i = 0; i < names.size(); ++i) {
      unsigned long long value = 0;
      if (!(values >> value)) {
        std::fprintf(stderr, "short trace row at cycle %llu\n", cycle);
        return 2;
      }
      gsim_port_set(model, ports[i], value);
    }
    model.step();
    std::printf("%llu", cycle);
    for (std::size_t i = 0; i < compare.size(); ++i) {
      const int port = compare[i];
      const int lanes = gsim_port_lane_count(port);
      std::printf(" %s=0x", gsim_port_name(port));
      for (int lane = lanes - 1; lane >= 0; --lane) {
        std::printf("%016llx",
                    static_cast<unsigned long long>(
                        gsim_port_get_lane(model, port, lane)));
      }
    }
    std::printf("\n");
    ++cycle;
  }
  return 0;
}
