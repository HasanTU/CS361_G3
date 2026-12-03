# Load test results (2026-11-18 16:07)

Host: `https://xtdjq24gch.execute-api.us-east-1.amazonaws.com`. Each step 2m. Line: failures > 1% or p95 > 5000 ms.

## All requests per step

| Step | Users | Requests | req/s | p50 (ms) | p95 (ms) | Max (ms) | Fail % | p95 vs baseline |
|---|---|---|---|---|---|---|---|---|
| baseline | 1 | 35 | 0.30 | 860 | 2600 | 3574 | 0.0 | 1.0x |
| step1 | 10 | 40 | 2.01 | 1900 | 13000 | 13033 | 0.0 | 5.0x |

## p95 (ms) per endpoint

| Endpoint | baseline (1u) | step1 (10u) |
|---|---|---|
| GET /documents (list) | 3600 | 13000 |
| GET /documents/[id] (detail) | 620 | 560 |
| PATCH /documents/[id] (write) | 860 | 820 |
| POST /auth/login | 1800 | 1900 |

## Line

Crossed at **step1**: p95 13000 ms > 5000 ms. Bigger steps were skipped.
