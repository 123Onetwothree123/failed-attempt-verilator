#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "model.h"

namespace {

constexpr uint64_t kRamBytes = 0x08000000ull;
constexpr int kResetCycles = 20;
constexpr uint32_t kGprA0 = 10;

std::vector<uint8_t> read_file(const char* path) {
  std::FILE* file = std::fopen(path, "rb");
  if (file == nullptr) {
    std::fprintf(stderr, "open %s: %s\n", path, std::strerror(errno));
    std::exit(2);
  }
  std::vector<uint8_t> data;
  uint8_t chunk[4096];
  for (;;) {
    const size_t n = std::fread(chunk, 1, sizeof(chunk), file);
    data.insert(data.end(), chunk, chunk + n);
    if (n < sizeof(chunk)) break;
  }
  const bool bad = std::ferror(file) != 0;
  std::fclose(file);
  if (bad) {
    std::fprintf(stderr, "read %s failed\n", path);
    std::exit(2);
  }
  return data;
}

std::vector<uint64_t> pack_words(const std::vector<uint8_t>& data) {
  std::vector<uint64_t> words((data.size() + 7) / 8, 0);
  for (size_t i = 0; i < data.size(); ++i) {
    words[i / 8] |= static_cast<uint64_t>(data[i]) << ((i % 8) * 8);
  }
  return words;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::fprintf(stderr,
                 "usage: %s <image.bin> [max-cycles] [--uart-out FILE]\n",
                 argv[0]);
    return 2;
  }
  const char* image_path = argv[1];
  uint64_t max_cycles = ~uint64_t(0);
  const char* uart_path = nullptr;
  for (int i = 2; i < argc; ++i) {
    if (std::strcmp(argv[i], "--uart-out") == 0 && i + 1 < argc) {
      uart_path = argv[++i];
    } else {
      max_cycles = std::strtoull(argv[i], nullptr, 0);
    }
  }

  const std::vector<uint8_t> image = read_file(image_path);
  if (image.size() > kRamBytes) {
    std::fprintf(stderr, "image too large for RAM\n");
    return 2;
  }
  const std::vector<uint64_t> words = pack_words(image);

  std::FILE* uart = nullptr;
  if (uart_path != nullptr) {
    uart = std::fopen(uart_path, "wb");
    if (uart == nullptr) {
      std::fprintf(stderr, "open %s: %s\n", uart_path, std::strerror(errno));
      return 2;
    }
  }

  GsimModel model;
  model.set_reset(1);
  model.set_ram_init_valid(1);
  model.set_uart_rx_valid(0);
  model.set_uart_rx_data(0);
  model.set_uart_print_enable(0);
  model.set_debug_gpr_raddr(kGprA0);
  model.set_debug_fpr_raddr(0);

  for (size_t i = 0; i < words.size(); ++i) {
    model.set_ram_init_index(static_cast<uint64_t>(i));
    model.set_ram_init_data(words[i]);
    model.step();
  }
  model.set_ram_init_valid(0);
  for (int i = 0; i < kResetCycles; ++i) model.step();
  model.set_reset(0);

  uint64_t cycles = 0;
  uint64_t instructions = 0;
  while (cycles < max_cycles) {
    model.step();
    ++cycles;
    if (model.get_debug_commit() != 0) ++instructions;
    if (model.get_uart_tx_valid() != 0) {
      const int ch = static_cast<int>(model.get_uart_tx_data() & 0xffu);
      if (uart != nullptr) {
        std::fputc(ch, uart);
      } else {
        std::fputc(ch, stdout);
      }
    }
    if (model.get_trap_valid() != 0) {
      const uint64_t pc =
          (static_cast<uint64_t>(model.get_trap_pc_hi()) << 32) |
          static_cast<uint64_t>(model.get_trap_pc());
      const uint32_t code = static_cast<uint32_t>(model.get_debug_gpr_rdata());
      if (uart != nullptr) std::fflush(uart);
      if (code == 0) {
        std::fprintf(stderr,
                     "HIT GOOD TRAP at pc = 0x%016llx, cycles = %llu, "
                     "instructions = %llu\n",
                     static_cast<unsigned long long>(pc),
                     static_cast<unsigned long long>(cycles),
                     static_cast<unsigned long long>(instructions));
      } else {
        std::fprintf(stderr,
                     "HIT BAD TRAP at pc = 0x%016llx, code = %u, cycles = %llu, "
                     "instructions = %llu\n",
                     static_cast<unsigned long long>(pc),
                     static_cast<unsigned>(code),
                     static_cast<unsigned long long>(cycles),
                     static_cast<unsigned long long>(instructions));
      }
#ifdef GSIM_PROFILE
      std::fprintf(stderr,
                   "GSIM_PROFILE groups_checked=%llu groups_active=%llu "
                   "ops_evaluated=%llu\n",
                   static_cast<unsigned long long>(model.profile_groups_checked()),
                   static_cast<unsigned long long>(model.profile_groups_active()),
                   static_cast<unsigned long long>(model.profile_ops_evaluated()));
#endif
      if (uart != nullptr) std::fclose(uart);
      return code == 0 ? 0 : 1;
    }
  }

  if (uart != nullptr) std::fclose(uart);
  std::fprintf(stderr, "GSIM_PROTO timeout cycles=%llu\n",
               static_cast<unsigned long long>(cycles));
#ifdef GSIM_PROFILE
  std::fprintf(stderr,
               "GSIM_PROFILE groups_checked=%llu groups_active=%llu "
               "ops_evaluated=%llu\n",
               static_cast<unsigned long long>(model.profile_groups_checked()),
               static_cast<unsigned long long>(model.profile_groups_active()),
               static_cast<unsigned long long>(model.profile_ops_evaluated()));
#endif
  return 1;
}
