# P19 matrix

Synthetic design suite.  Speedup is median wall vs T=1, 100k cycles, 3 interleaved rounds on cores 14/20/21/22 (T=8 adds 16,19,3,4), with idle checks and retries on the shared host.  `cross act` is the fraction of cycles a cross-partition observer changed; `act` is mean active ops / static ops; `busy4` is mean `max slice work / total work` at T=4.

| design | T=1 wall s | T=2 | T=4 | T=8 | cross fields T=4 | cross act | act | busy4 | busy4 p90 | busy8 | RSS MB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 0.7760 | 1.75x | 2.78x | 3.02x | 0 | 0.00% | 100.0% | 0.250 | 0.250 | 0.125 | 74.3 |
| B | 0.4027 | 1.62x | 2.20x | 2.25x | 8 | 0.10% | 98.1% | 0.254 | 0.254 | 0.127 | 113.0 |
| Brc | 0.4040 | 1.57x | 2.18x | 2.23x | 0 | 0.10% | 100.0% | 0.251 | 0.251 | 0.126 | 162.5 |
| C | 0.4085 | 0.87x | 0.69x | 0.45x | 3 | 100.00% | 100.0% | 0.250 | 0.250 | 0.125 | 168.3 |
| D | 0.4049 | 1.63x | 2.23x | 1.25x | 1 | 10.01% | 96.6% | 0.259 | 0.259 | 0.146 | 168.3 |
| Drc | 0.4070 | 1.65x | 2.30x | 1.29x | 0 | 10.01% | 97.2% | 0.257 | 0.257 | 0.145 | 168.3 |
| F | 0.3792 | 1.09x | 1.21x | 1.08x | 0 | 0.00% | 26.5% | 0.299 | 0.334 | 0.178 | 93.3 |

Peak RSS across the suite: 168.3 MB.  Minimum available memory: 7.7 GB.
