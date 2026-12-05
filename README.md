# GraphOps — IT Infrastructure Root Cause Analysis

A self-contained educational operations dashboard that stores an infrastructure dependency graph in Neo4j and uses Cypher traversal to find likely causes and potential downstream impact. Designed as a B.Tech IT / internship portfolio project with a simulated storefront infrastructure. No real monitoring credentials or external telemetry are required.

## Quick start (Windows, macOS, Linux)

### Option A — Real Neo4j graph database (recommended)

1. Extract the ZIP into a folder. Install Docker Desktop from https://www.docker.com/products/docker-desktop/ and start it (Windows: enable WSL 2 if prompted).
2. Open PowerShell/Terminal inside the extracted `GraphOps` folder (the folder containing `compose.yaml`).
3. Run:

   ```sh
   docker compose up --build
   ```

4. When the log says `GraphOps (neo4j) running`, open http://localhost:8000 in your browser. The header must say **Neo4j connected**. The first start needs internet access to pull Docker images. The application waits and retries for database startup.
5. Neo4j Browser: http://localhost:7474. Connect to `neo4j://localhost:7687` with username `neo4j` and password `graphops-demo-2026`. If you set a different password in `.env`, use it instead. These are local demo credentials only.
6. Click **Database outage**. Select **Web storefront** if needed, and click **Highlight evidence path**. Check the incident history and blast radius. Click **Reset demo** to restore the graph.

Stop with Ctrl+C then `docker compose down`. The Neo4j volume persists between restarts. `docker compose down -v` permanently deletes the entire project database volume; use only for an intentional clean reset. Changing a password in `.env` does not change the password in an already initialized database.

### Option B — Instant demo without installing Neo4j

Install Python 3.10+ from https://www.python.org/downloads/ (on Windows, select Add Python to PATH). Open a terminal in the project folder and run:

```powershell
python graphops.py --demo
```

If Windows uses the Python launcher, use `py graphops.py --demo` instead. Open http://127.0.0.1:8000. The header says **In-memory demo**; all data is simulated and lost when the process stops. No pip packages are required. This is not a Neo4j-backed run.

### Option C — Existing self-managed Neo4j 5.26+ database

Use a dedicated empty demo database (not a production database). Neo4j's Query API must be enabled. Run these in PowerShell:

```powershell
$env:NEO4J_HTTP_URL="http://localhost:7474"
$env:NEO4J_USER="neo4j"
$env:NEO4J_PASSWORD="YOUR_DATABASE_PASSWORD"
$env:NEO4J_DATABASE="neo4j"
python graphops.py
```

The application automatically creates a uniqueness constraint and merges the sample assets and relationships. Reopening preserves observed health and incident history. On Linux/macOS set the same variables with `export NAME=value`. Use the HTTP URL, **not** a Bolt URL. To change the web port use `--port 8080`. No Flask, npm, or pip installs are needed.

## Project features

- 12 infrastructure assets and 18 directed dependencies: applications, API gateway, microservices, databases, cache, message queue, DNS and compute host.
- Interactive SVG topology with color-coded health, keyboard selection and evidence-path highlighting.
- Four built-in incident scenarios plus manual health updates.
- Observed status (healthy, degraded, failed) distinguished from derived **impacted** status (healthy asset with an abnormal dependency).
- Root cause candidates, shortest evidence paths, potential blast radius, health metrics and persistent incident events in Neo4j mode.
- JSON REST API, parameterized Cypher, Docker setup, test suite and offline demo mode.

## Architecture

```text
Browser (HTML + CSS + JavaScript + SVG)
                 |
           JSON REST API
                 |
      Python GraphOps backend
         |               |
   RCA ranking      Incident logic
         |               |
         +-------+-------+
                 |
     Neo4j HTTP Query API (Cypher)
                 |
        Neo4j graph database
```

In explicit `--demo` mode, an in-memory graph replaces Neo4j and a breadth-first search supplies the paths. In Neo4j mode, the database performs the traversals; Python deduplicates paths and ranks candidates. The two modes share the same dashboard and analysis logic.

## Graph data model

```text
(:GraphOpsAsset {id, name, kind, team, status, x, y})
   -[:DEPENDS_ON]-> (:GraphOpsAsset)
(:GraphOpsEvent {id, asset, previous, status, reason, at})
   -[:AFFECTS]-> (:GraphOpsAsset)
```

A `DEPENDS_ON` arrow points **from a consumer to its dependency**. Example: Web storefront → API gateway → Auth service → PostgreSQL → Compute host. Impact analysis traverses incoming relationships from the failing asset. `GraphOpsAsset` and `GraphOpsEvent` labels scope the demo data. The reset action restores all GraphOps assets and removes all GraphOps events in the selected database.

## Root cause algorithm

1. Find all reachable dependencies of the selected target (including the target itself), using simple paths of up to 12 hops.
2. Identify those with observed `failed` or `degraded` status.
3. Prefer abnormal dependencies without another reachable abnormal dependency (terminal abnormal candidates). If there are abnormal candidates but no terminal candidate, fall back to the abnormal set and mark the ranking as ambiguous.
4. Rank failed ahead of degraded, then larger potential blast radius, shorter evidence path and stable ID order.
5. Return one shortest evidence path per asset, with duplicate paths removed. Reverse traversal gives the number and identity of dependent assets; the root itself is excluded.

This is a deterministic graph heuristic, not machine learning, and not proof of causality. For example, a shared database may fail for reasons unrelated to an observed host failure; real RCA requires timestamps, traces, logs and metrics. The demo topology is a fixed DAG. Cyclic or very large production graphs need a stronger ranking approach and optimized traversal.

## Neo4j Browser queries

Run these after starting the app in Neo4j mode. Additional queries are in `queries.cypher`.

```cypher
MATCH (a:GraphOpsAsset)-[r:DEPENDS_ON]->(b:GraphOpsAsset)
RETURN a,r,b;
```

Potential blast radius of PostgreSQL:

```cypher
MATCH (a:GraphOpsAsset)-[:DEPENDS_ON*1..12]->(b:GraphOpsAsset {id:'db'})
RETURN DISTINCT a.name AS affectedAsset ORDER BY affectedAsset;
```

Expected after clicking Database outage: 1 failed asset, 7 potentially impacted assets, 4 healthy assets. The Web storefront's probable root is PostgreSQL, with one evidence path Web storefront → API gateway → Auth service → PostgreSQL. Other equal-length paths can also exist.

## REST endpoints

| Method | Path | Purpose / example JSON body |
| --- | --- | --- |
| GET | /api/health | Verify backend and configured data store |
| GET | /api/graph | Nodes, edges, counts and latest events |
| GET | /api/analyze/web | Root cause candidates, evidence and blast radius for `web` |
| POST | /api/scenario | `{"scenario":"database"}` (database, host, cache, dns) |
| POST | /api/status | `{"id":"db","status":"healthy","reason":"Restored"}` |
| POST | /api/reset | `{}` — reset all demo assets and clear incident history |

All POST requests require `Content-Type: application/json`. Unknown assets/scenarios return 404, invalid values 400, and database failures 503. Do not expose these write endpoints to public networks.

## Tests

Run from the project root:

```sh
python -m unittest discover -s tests -v
```

This runs logic, HTTP integration and mocked Neo4j Query API tests. An additional live Neo4j test is skipped unless enabled. To run it with the dedicated Docker demo database active:

```powershell
$env:GRAPHOPS_LIVE_TEST="1"
$env:NEO4J_PASSWORD="graphops-demo-2026"
python -m unittest discover -s tests -v
```

The live test changes and resets demo health and deletes demo incident history, so do not use a database containing valuable GraphOps data. A successful run verifies the Cypher queries against your own Neo4j instance.

## Verification performed during creation

- 12 automated tests passed (logic, local HTTP integration and mocked Neo4j HTTP response handling).
- One real Neo4j integration test was skipped because no Neo4j/Docker runtime was available.
- JavaScript syntax check passed (`node --check static/app.js`). Browser rendering has not been visually verified in an actual browser.
- Default deployment is configured for Neo4j 5.26 Community with Query API v2. See https://neo4j.com/docs/query-api/current/query/ and https://neo4j.com/docs/query-api/current/ for the API contract.

## Scope / production improvements

This is a local, simulated portfolio application, not a production monitoring platform. It uses Python's standard HTTP server instead of Flask to avoid unavailable third-party packages. It is intentionally bound to localhost for normal use and Docker publishes ports only on loopback. There is no user login, authorization, TLS termination, automatic health polling, real log ingestion, or alert delivery. Do not expose it publicly. For an enterprise version add authenticated FastAPI/Flask endpoints, RBAC, a production WSGI/ASGI server, OpenTelemetry/Prometheus integration, secret management, audited changes, and scalable traversal. Use actual infrastructure only with permission.
