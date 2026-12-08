# BrapAI reliability benchmark

- OS: Windows-11-10.0.26200-SP0
- Python: 3.12.7
- CPUs: 8
- SQLite: 3.45.3
- Seed: 20260314
- Mode: quick
- Durability: strict
- Checkpoint interval: 500

| Metric | Result |
|---|---:|
| Single-process append | 364 events/s |
| Four-process append | 151 events/s |
| Checkpoint overhead | 2.417 ms/step |
| Resume (1000 events) | 7.144 ms |
| Resume (10000 events) | 19.901 ms |
| Resume (100000 events) | 173.848 ms |
| Guard latency p50_ms | 0.0129 ms |
| Guard latency p95_ms | 0.0134 ms |
| Guard latency p99_ms | 0.0185 ms |
| Database growth | 294,912 bytes/1,000 events |
