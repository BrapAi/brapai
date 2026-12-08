# BrapAI reliability benchmark

- OS: Windows-11-10.0.26200-SP0
- Python: 3.12.7
- CPUs: 8
- SQLite: 3.45.3
- Seed: 20260314
- Mode: quick

| Metric | Result |
|---|---:|
| Single-process append | 66 events/s |
| Four-process append | 52 events/s |
| Checkpoint overhead | 12.257 ms/step |
| Resume (1000 events) | 27.164 ms |
| Resume (10000 events) | 176.406 ms |
| Resume (100000 events) | 1584.508 ms |
| Guard latency p50_ms | 0.0065 ms |
| Guard latency p95_ms | 0.0067 ms |
| Guard latency p99_ms | 0.0073 ms |
| Database growth | 294,912 bytes/1,000 events |
