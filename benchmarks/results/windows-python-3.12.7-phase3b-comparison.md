# Phase 3B benchmark comparison

Machine: Windows 11, Python 3.12.7, 8 CPUs, SQLite 3.45.3. All runs used seed
`20260314`. The Phase 3A baseline is the recorded quick run; Phase 3B quick
uses the same 25-event, three-repeat workload. Full runs use 1,000 events per
writer and five repeats. Full results are in
[strict](windows-python-3.12.7-strict.md) and
[balanced](windows-python-3.12.7-balanced.md) result files.
The recorded Phase 3A baseline is [here](windows-python-3.12.7.json); Phase 3B
quick outputs are [strict](phase3b-quick/windows-python-3.12.7-strict.json) and
[balanced](phase3b-quick/windows-python-3.12.7-balanced.json).

## Comparable quick run: Phase 3A strict vs Phase 3B strict

| Metric | Phase 3A strict quick | Phase 3B strict quick |
|---|---:|---:|
| Single-process append | 65.9 events/s | 364.3 events/s |
| Four-process append | 52.2 events/s | 151.3 events/s |
| Checkpoint overhead | 12.257 ms/step | 2.417 ms/step |
| Resume, 1,000 events | 27.164 ms | 7.144 ms |
| Resume, 10,000 events | 176.406 ms | 19.901 ms |
| Resume, 100,000 events | 1,584.508 ms | 173.848 ms |
| Database growth | 294,912 bytes/1,000 events | 294,912 bytes/1,000 events |

## Phase 3B full runs

| Metric | Strict | Balanced |
|---|---:|---:|
| Single-process append | 477.0 events/s | 4,356.3 events/s |
| Four-process append | 460.7 events/s | 3,491.1 events/s |
| Checkpoint overhead | 2.382 ms/step | 2.147 ms/step |
| Resume, 1,000 events | 8.838 ms | 11.367 ms |
| Resume, 10,000 events | 19.952 ms | 22.168 ms |
| Resume, 100,000 events | 173.872 ms | 170.514 ms |
| Guard decision p50 | 0.0091 ms | 0.0095 ms |
| Guard decision p95 | 0.0140 ms | 0.0136 ms |
| Guard decision p99 | 0.0190 ms | 0.0185 ms |
| Database growth | 294,912 bytes/1,000 events | 294,912 bytes/1,000 events |

The Phase 3A quick run is directly comparable to the Phase 3B quick run, but
not to the Phase 3B full workload. Do not interpret the full-run columns as a
before/after percentage comparison.
