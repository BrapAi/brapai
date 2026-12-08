# BrapAI reliability benchmark

- OS: Windows-11-10.0.26200-SP0
- Python: 3.12.7
- CPUs: 8
- SQLite: 3.45.3
- Seed: 20260314
- Mode: full
- Durability: balanced
- Checkpoint interval: 500

| Metric | Result |
|---|---:|
| Single-process append | 4,356 events/s |
| Four-process append | 3,491 events/s |
| Checkpoint overhead | 2.147 ms/step |
| Resume (1000 events) | 11.367 ms |
| Resume (10000 events) | 22.168 ms |
| Resume (100000 events) | 170.514 ms |
| Guard latency p50_ms | 0.0095 ms |
| Guard latency p95_ms | 0.0136 ms |
| Guard latency p99_ms | 0.0185 ms |
| Database growth | 294,912 bytes/1,000 events |
