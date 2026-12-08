# BrapAI reliability benchmark

- OS: Windows-11-10.0.26200-SP0
- Python: 3.12.7
- CPUs: 8
- SQLite: 3.45.3
- Seed: 20260314
- Mode: quick
- Durability: balanced
- Checkpoint interval: 500

| Metric | Result |
|---|---:|
| Single-process append | 1,135 events/s |
| Four-process append | 171 events/s |
| Checkpoint overhead | 2.212 ms/step |
| Resume (1000 events) | 8.193 ms |
| Resume (10000 events) | 19.252 ms |
| Resume (100000 events) | 171.802 ms |
| Guard latency p50_ms | 0.0079 ms |
| Guard latency p95_ms | 0.0094 ms |
| Guard latency p99_ms | 0.0199 ms |
| Database growth | 294,912 bytes/1,000 events |
