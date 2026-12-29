# Grid metering

Each site keeps a trustworthy usage ledger, and everything else builds on it. One site records model queries, Python function runs and simulated pod leases in an append-only PostgreSQL ledger. No pricing or billing.

## Local architecture

![Local metering architecture](docs/local-architecture.svg)

The executors run locally; PostgreSQL runs in kind. Energy is modeled and pod leases are simulated.

## Setup

Requires running Docker, kind, kubectl, Python 3.14, Bash, curl, tar and shasum. Run commands from the repository root.

Terminal 1 — PostgreSQL on Kubernetes:

```sh
if ! kind get clusters | grep -qx grid-demo; then
  kind create cluster --name grid-demo --wait 120s
fi
kind export kubeconfig --name grid-demo
kubectl apply -f deploy/k8s/postgres.yaml
kubectl rollout status deployment/grid-postgres --timeout=180s
kubectl port-forward svc/grid-postgres 15432:5432
```

Keep the port forward running.

Terminal 2 — local executors:

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
export DATABASE_URL=postgresql://grid:grid-dev-only@127.0.0.1:15432/grid
grid-metering init
```

Initialize once before running workloads; ordinary commands do not execute schema DDL.

## Run individual workloads

Each command records its own events and prints their JSON. The customer is created automatically if needed.

### 1. Model inference

Download the local model and runtime once (model approximately 491 MB).

```sh
bash scripts/download.sh
grid-metering inference --customer acme "What is distributed computing?" --max-tokens 48
```

For other models, download by name and pass the same name to inference.

```sh
bash scripts/download.sh smollm2-1.7b qwen-3b
grid-metering inference --customer acme --model smollm2-1.7b "What is distributed computing?"
```

All three downloads are pinned Q4_K_M GGUF files with SHA-256 checks. The default remains Qwen 2.5 0.5B. Set `GRID_MODEL_DIR` to share a model directory across checkouts. `--context-size` defaults to 4096, and sampling can be configured with `--temperature` and `--seed`.

Python callers can pass `json_output=True` to `ModelExecutor.query()` to request a JSON object. Output defaults to plain text. The inference HTTP timeout defaults to 300 seconds and can be changed with `timeout_seconds`. Both settings are recorded in the ledger.

Records `inference.started` before execution, then `inference.completed` or `inference.failed`. Successful inference includes input/output tokens, CPU time and elapsed time. Terminal inference events split elapsed time into `startup_wall_seconds` (through server readiness, or startup failure), `inference_wall_seconds` (readiness through request completion or failure), and `shutdown_wall_seconds` (cleanup). CPU and modeled energy remain whole-run totals.

### 2. Python function

```sh
cat > /tmp/grid-handler.py <<'PY'
def handler(payload):
    return sum(i*i for i in range(payload["n"]))
PY
grid-metering function --customer acme /tmp/grid-handler.py --input '{"n":200000}'
```

The JSON passed via `--input` is decoded and passed to `handler` as `payload`.

Records `function.started` before execution, then `function.completed` or `function.failed` (errors and timeouts) with CPU time, elapsed time, exit code and output. Non-finite JSON numbers are stored as null and NUL characters as replacement characters. Run trusted code only: handlers execute with local user permissions.

### 3. Pod lease

```sh
grid-metering pod --customer acme --seconds 3
```

Records `pod.leased` and `pod.released` with the same subject ID. The lease is simulated; no actual workload pod is created.

## Query results

List recent events for the local node:

```sh
grid-metering events
```

Query PostgreSQL directly using the client inside the database deployment:

```sh
kubectl exec -i deployment/grid-postgres -- psql -U grid -d grid <<'SQL'
SELECT created, type, customer_id, subject_id,
       metrics->>'prompt_tokens' AS input_tokens,
       metrics->>'completion_tokens' AS output_tokens,
       metrics->>'cpu_seconds' AS cpu_seconds,
       metrics->>'wall_seconds' AS wall_seconds,
       metrics->>'lease_seconds' AS lease_seconds,
       metrics->>'total_energy_wh' AS modeled_energy_wh
FROM events
WHERE type IN ('inference.started', 'inference.completed', 'inference.failed',
               'function.started', 'function.completed', 'function.failed', 'pod.leased', 'pod.released')
ORDER BY created DESC;
SQL
```

Energy and cooling are modeled, not measured. Per-job estimates include the 15 W node baseline; summing overlapping jobs double-counts baseline energy. Missing metrics appear as NULL.

Export the entire events table (all rows and columns) to a local CSV file:

```sh
kubectl exec deployment/grid-postgres -- \
  psql -U grid -d grid --csv -c "SELECT * FROM events;" \
  > events.csv
```

Start and terminal events share a subject ID. An unmatched start (or lease) indicates a running workload or an unknown outcome; it does not recover missing final metrics.

Aggregation and reporting are outside the local metering layer. See [the proposed unifying layer](UNIFYING_LAYER_PLAN.md).

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests use temporary PostgreSQL schemas.

## Events table — data dictionary

| Column name | Explanation | Source of data |
|---|---|---|
| id | Unique event ID | Generated UUIDv7 with event prefix |
| type | Event category | Executor |
| created | Event insertion timestamp (UTC) | PostgreSQL clock |
| site_id | Computing site identifier | SITE_ID environment variable or demo constant |
| timezone | Site IANA time zone | SITE_TIMEZONE or Asia/Jerusalem demo default |
| location_name | Computing site name | LOCATION_NAME or Tel Aviv, Israel (demo) |
| location_lat | Site latitude in decimal degrees | LOCATION_LAT or demo city coordinate 32.0853 |
| location_lon | Site longitude in decimal degrees | LOCATION_LON or demo city coordinate 34.7818 |
| node_id | Computing node identifier | NODE_ID or demo constant |
| customer_id | Stable customer identifier | Customers table, generated UUIDv7 |
| customer | Customer name at event insertion | Customers table, populated from CLI --customer |
| subject_id | Workload identifier shared by related events | Executor-generated UUIDv7 |
| data | Workload-specific payload | Executor (prompt, response, handler data or lease request) |
| metrics | Raw usage and modeled energy | Runtime measurements, model usage response and energy model |
| metadata | Additional event attributes | Executor, e.g. simulated lease flag |

Site geography is configured, not automatically geolocated. Set actual site values before running workloads, for example:

```sh
export SITE_TIMEZONE=Asia/Jerusalem
export LOCATION_NAME="Tel Aviv, Israel (demo)"
export LOCATION_LAT=32.0853
export LOCATION_LON=34.7818
```

This demo expects the current schema; no automatic migrations are performed. Event IDs are generated before insertion and can be reused to safely retry delivery. Rerunning a CLI workload creates a new event ID. Automatic delivery retries and durable pending events across process crashes are not implemented.
