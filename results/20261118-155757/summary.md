# Load test results (2026-11-18 15:58)

Host: `https://xtdjq24gch.execute-api.us-east-1.amazonaws.com`. Each step 2m. Line: failures > 1% or p95 > 5000 ms.

## All requests per step

| Step | Users | Requests | req/s | p50 (ms) | p95 (ms) | Max (ms) | Fail % | p95 vs baseline |
|---|---|---|---|---|---|---|---|---|
| baseline | 1 | 3 | 0.12 | 9000 | 13000 | 12910 | 0.0 | 1.0x |

## p95 (ms) per endpoint

| Endpoint | baseline (1u) |
|---|---|
| GET /documents (list) | 13000 |
| POST /auth/login | 9000 |

## Line

Crossed at **baseline**: p95 13000 ms > 5000 ms. Bigger steps were skipped.
