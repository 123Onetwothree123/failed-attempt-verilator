#define _GNU_SOURCE
#include <linux/perf_event.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

static int open_event(unsigned type, unsigned long long config) {
  struct perf_event_attr attr;
  memset(&attr, 0, sizeof(attr));
  attr.type = type;
  attr.size = sizeof(attr);
  attr.config = config;
  attr.disabled = 1;
  attr.exclude_kernel = 1;
  attr.exclude_hv = 1;
  attr.inherit = 1;
  return (int)syscall(__NR_perf_event_open, &attr, 0, -1, -1, 0);
}

int main(int argc, char** argv) {
  if (argc < 2) {
    fprintf(stderr, "usage: %s cmd args...\n", argv[0]);
    return 2;
  }
  const unsigned types[6] = {
      PERF_TYPE_HARDWARE, PERF_TYPE_HARDWARE, PERF_TYPE_HARDWARE,
      PERF_TYPE_HARDWARE, PERF_TYPE_HARDWARE, PERF_TYPE_HARDWARE};
  const unsigned long long cfgs[6] = {
      PERF_COUNT_HW_CPU_CYCLES, PERF_COUNT_HW_INSTRUCTIONS,
      PERF_COUNT_HW_BRANCH_INSTRUCTIONS, PERF_COUNT_HW_BRANCH_MISSES,
      PERF_COUNT_HW_CACHE_REFERENCES, PERF_COUNT_HW_CACHE_MISSES};
  const char* names[6] = {"cycles", "instructions", "branches",
                          "branch_misses", "cache_refs", "cache_misses"};
  int fds[6];
  for (int i = 0; i < 6; ++i) {
    fds[i] = open_event(types[i], cfgs[i]);
    if (fds[i] < 0) {
      fprintf(stderr, "perf_event_open %s failed\n", names[i]);
      return 3;
    }
  }
  for (int i = 0; i < 6; ++i) ioctl(fds[i], PERF_EVENT_IOC_RESET, 0);
  for (int i = 0; i < 6; ++i) ioctl(fds[i], PERF_EVENT_IOC_ENABLE, 0);
  pid_t pid = fork();
  if (pid == 0) {
    for (int i = 0; i < 6; ++i) close(fds[i]);
    execvp(argv[1], argv + 1);
    _exit(127);
  }
  int status = 0;
  waitpid(pid, &status, 0);
  for (int i = 0; i < 6; ++i) ioctl(fds[i], PERF_EVENT_IOC_DISABLE, 0);
  for (int i = 0; i < 6; ++i) {
    unsigned long long v = 0;
    if (read(fds[i], &v, sizeof(v)) != sizeof(v)) v = 0;
    printf("%s %llu\n", names[i], v);
  }
  return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
