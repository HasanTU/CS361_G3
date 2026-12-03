# Load-Test Data Guide

How to fill the deployed e-Mailbox with **fake** accounts and documents before the
load-test class, and how to remove all of it afterwards.

Script: [`loadtest_data.py`](loadtest_data.py)

---

## Why we need this

The class sends thousands of requests per round, about 20% of them writes. An almost
empty database answers every request instantly, so it would show no bottleneck at all.
The course asks for:

- **5–10 test accounts**: we create 8.
- **Hundreds of rows in the main table**: our main table is the MongoDB `documents`
  collection. We add 500 by default.
- **No real user data, plus a way to delete it later**: everything is fake and tagged,
  and `cleanup` removes it.

---

## What the script creates

Our data lives in three places, so the script writes to all three:

| Where | What | How it's marked |
|---|---|---|
| **Cognito** (users) | `loadtest01@example.com` … `loadtest08@example.com`. 01–02 are `ADMIN`, 03–08 are `USER` | the `loadtest` email prefix |
| **MongoDB Atlas** `documents` | 500 fake documents: Thai titles, dates over the past year, mixed statuses, each assigned to one `USER` test account | `loadtest: true` field and `[LOADTEST]` in the title |
| **S3** document bucket | one tiny real PDF (~600 B) per document, so preview/download do real work | key starts with `uploads/loadtest_` |

All test accounts use the same password, `LoadTest123!`. It's a test-only value, and
you can override it with the `LOADTEST_PASSWORD` environment variable.

---

## Before you run it

1. **Start the AWS Learner Lab** and copy fresh credentials into `.env` (see
   [README.md → Prerequisites](README.md#prerequisites)). Lab credentials expire every
   session, so update them each time.
2. Check that `.env` contains:
   - `MONGO_URI`: the **Atlas** connection string, not `localhost`
   - `COGNITO_USER_POOL_ID`: written there by `setup_cognito.py`
3. The system should already be deployed (`deploy_v2.py`), so the S3 bucket
   `cs361-g3-documents-<ACCOUNT_ID>` exists.
4. Install [`uv`](https://docs.astral.sh/uv/). It installs `boto3` and `pymongo` for the
   script automatically.

Run every command from the **project root** (`CS361_G3/`).

---

## Step 1: Seed the data

```bash
uv run aws_deploy/loadtest_data.py seed
```

What happens:

1. Checks your AWS credentials (prints account and region).
2. Creates or refreshes the 8 Cognito accounts, sets their password, and adds each one
   to its `ADMIN` or `USER` group.
3. Builds 500 documents and uploads one PDF per document to S3 (16 uploads in parallel).
4. Inserts the documents into MongoDB in one batch.
5. Prints how many test documents exist and the collection's total size.

Want more rows? Run it again or pass a number. It **adds** documents and doesn't
duplicate the users:

```bash
uv run aws_deploy/loadtest_data.py seed --documents 1000
```

## Step 2: Check it worked

```bash
uv run aws_deploy/loadtest_data.py status
```

This only reads data. It shows how many test accounts exist, how many seeded documents
there are, and how many documents `cleanup` would delete.

You can also log in on the website as `loadtest01@example.com` (admin, sees all
documents) or `loadtest03@example.com` (user, sees only the documents assigned to them).

## Step 3: Run the load test (in class)

> **Class ground rules:** your own API URL only; test accounts only; 80% reads and
> 20% writes; no uploads, no deletes, no paid APIs; **max 80 users, 2 minutes per step**;
> stop as soon as you cross your line. The scripts follow these rules.

### What the test does: one staff flow

Every simulated user is a **staff member** (admin test account `loadtest01`/`02`). It
logs in once, then repeats these three actions with 1–3 s of "thinking" between them:

| Action | Type | Share | Endpoint |
|---|---|---|---|
| View the document list | read (list page) | 40% | `GET /api/v1/documents`: returns **all** documents |
| Open one document | read (detail page) | 40% | `GET /api/v1/documents/<id>` |
| Edit a document's sender and date | write | 20% | `PATCH /api/v1/documents/<id>` with JSON, on `[LOADTEST]` documents only |

That's 80% reads and 20% writes. Nothing is uploaded or deleted, and real documents are
only read, never changed. Login (`POST /api/v1/auth/login`) happens once per user and
shows up separately in the results.

### Option A: baseline + all steps, compared automatically (recommended)

Use the **API URL**, not the website URL. `monitoring.py check` and `deploy_v2.py`
both print it:

```bash
python3 aws_deploy/run_loadtest.py --host https://<api-id>.execute-api.us-east-1.amazonaws.com
```

It runs these steps, 2 minutes each (about 10 minutes in total):

| Step | Users | Ramp up | Purpose |
|---|---|---|---|
| warmup (30 s) | 2 | 2 | wakes the Lambdas so cold starts (6–13 s) don't spoil the baseline; not counted |
| baseline | 1 | 1 | best-case speed with no load: what everything is compared to (the line never stops it) |
| step1 | 10 | 2 | light load |
| step2 | 20 | 4 | |
| step3 | 40 | 5 | |
| step4 | 80 (max) | 10 | |

**Your line:** a load step (step1–4) stops **immediately**, and no bigger step runs,
if failures go above **1%** or p95 goes above **5000 ms**, once the step has at least
20 requests. Change it with `--line-fail-pct` and
`--line-p95-ms`. Run only some steps with, for example,
`--steps baseline,step1,step2`.

At the end it prints, and saves to `results/<date-time>/summary.md`:
- one row per step: requests/s, p50, p95, max, fail %, and **p95 vs baseline** (for
  example `3.2x` means 3.2 times slower than with 1 user);
- p95 per endpoint per step, which shows *which* action degrades first;
- whether and where the line was crossed.

The same folder has Locust's CSVs for each step. Paste `summary.md` into your report.

### Option B: by hand, with live graphs

```bash
locust -f aws_deploy/locustfile.py --host https://<api-id>.execute-api.us-east-1.amazonaws.com
```

Open **http://localhost:8089**, enter the **number of users** and the **ramp up**,
press **Start**, and open the **Charts** tab. Use the same steps as the table above
(1 user first as the baseline), 2 minutes each, and stop yourself when you cross your
line. Save each step's numbers from the **Download Data** tab.

You can also run Option A and keep the CloudWatch dashboard open at the same time.

Everything the test changes belongs to the test data, so Step 4 removes it.

> **Likely bottleneck:** for admins, `GET /api/v1/documents` loads the **whole**
> collection with no pagination (`find_all()`). It gets slower as rows grow. Watch the
> Lambda duration and MongoDB in CloudWatch while the test runs.

## Monitoring with CloudWatch

Script: [`monitoring.py`](monitoring.py)

**Before class**, check that CloudWatch can see our resources. This only reads:

```bash
uv run aws_deploy/monitoring.py check
```

It checks:
- CloudWatch access.
- Each of the 3 Lambdas (`documents`, `search`, `auth`): memory, timeout, the last 24h of
  invocations, errors and throttles, and whether its logs exist.
- The API Gateway URL.
- The **Lambda account concurrency limit**: how many Lambda containers can run at once,
  shared by all 3 functions. Our account showed **400**.

It ends with `CloudWatch is usable` or lists what's missing. A `WARN` about empty logs
only means that function hasn't been called yet. Open the website once and run it again.

Then create the dashboard. Run it again any time to update it:

```bash
uv run aws_deploy/monitoring.py dashboard
```

It prints the link to the `cs361-g3-loadtest` dashboard. **While Locust runs**, set the
time range to **15m** and auto-refresh to **10s**. The dashboard shows:

| Row | Widgets | What to look for |
|---|---|---|
| API Gateway | requests/min, latency p50/p95/p99, 4xx/5xx | p95 climbing as users increase means something is saturating |
| Lambda | invocations, duration p95 and max per function | which function is slow: `documents` list is the usual suspect |
| Lambda scaling | concurrent executions, throttles, errors | **Throttles > 0** means we hit the concurrency cap, not slow code |
| Logs | cold starts, init time, p95, memory per minute | many cold starts means new containers spinning up; memory near 256 MB means increase it |

How to read the results:
- **Latency rises, no errors:** slow code or a slow database. Compare Lambda duration
  with MongoDB Atlas metrics.
- **Throttles or 429/503 errors:** Lambda concurrency limit. Scaling means more
  concurrency, not more memory.
- **5xx errors with duration near the timeout (15–20 s):** the database connection is
  struggling. Check Atlas **Connections**.

> **Likely scaling limit: MongoDB, not Lambda.** Each Lambda container opens one MongoDB
> connection (`maxPoolSize=1`). With up to 400 containers, Atlas M0's limit of about 500
> connections is close. Watch Atlas **Connections** as the user count goes up.

**Not in CloudWatch:**
- MongoDB Atlas: open the Atlas UI, then your cluster, then **Metrics** (connections,
  operations, query time).
- AWS credits left: the Learner Lab page (top bar). There's no API for this.

## Step 4: Clean up (after class)

```bash
uv run aws_deploy/loadtest_data.py cleanup
```

The script lists what it will delete, then asks you to type `delete`. It removes:

1. Every document tagged `loadtest: true`.
2. Every document **created during the load test**: uploaded by a test account, or
   assigned only to test accounts. Locust's writes have no tag, so this step catches them.
3. The S3 file of each deleted document.
4. The 8 Cognito test accounts.

A real document is **never** deleted just because a test account was added alongside
real recipients. The script lists those documents and keeps them.

Use `--yes` to skip the prompt, for example in a script. Run `status` afterwards to confirm
everything shows 0.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `AWS Authentication Failed` | The lab session expired. Copy new credentials into `.env` |
| `COGNITO_USER_POOL_ID is not set` | Run `uv run aws_deploy/setup_cognito.py` first |
| Prompt asks for a MongoDB URI | `MONGO_URI` in `.env` is missing or points to `localhost`. Use the Atlas string |
| MongoDB timeout | In Atlas **Network Access**, allow your current IP (or `0.0.0.0/0`) |
| `AccessDenied` on S3 | The bucket only allows `LabRole`. Use the Learner Lab credentials, not personal ones |
