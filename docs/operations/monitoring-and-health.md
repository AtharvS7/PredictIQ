Status: Active | Applies to: 2.0.0-rc.3 | Verified against commit: a68eae4 | Date: 2027-01-01

# Health probes and response to slow requests

## Current behavior

The [health router](../../backend/app/api/v1/health.py) exposes three public GET routes. The Docker image and Compose backend health checks use readiness.

| Route | Meaning | Operator action |
| --- | --- | --- |
| `/api/v1/live` | Returns HTTP 200 with status `alive` when the API can respond. It makes no dependency calls. | Investigate sustained timeouts for event loop stalls, resource exhaustion or process failure before restarting. |
| `/api/v1/ready` | Returns HTTP 200 with status `healthy` or HTTP 503 with status `degraded` for the configured release mode. | Use for traffic admission. Inspect `services`, `release_mode` and `capabilities` before restoring traffic. |
| `/api/v1/health` | Runs the same handler and checks as readiness. | Use for diagnosis. Polling both endpoints duplicates the work. |

The five-second deadline covers the PostgreSQL check, including pool acquisition, a connectivity query and read probes for required columns. The probes cover managed roles in `profiles`, `budgets`, `estimates`, `proposals`, `current_actuals`, `completed_projects` and `workspace_members`. They include the import ordering column from migration `010_history_order`. They do not perform writes or verify every migration. The full HTTP request can take longer than five seconds.

Both modes require a connected database and an initialized Firebase Admin SDK. Initialization alone cannot establish that token verification, revocation checks or downstream APIs work. In `prediction` mode, readiness also requires the model service to be ready. If the model fails, the manual budget capability can still be true while readiness returns 503. In `manual_budget` mode, model checks are disabled and automatic prediction is false. A healthy manual-only instance can report `services.ml_model` as `not_loaded`.

Use separate synthetic checks for authenticated requests, document storage, parsing and exports. Model readiness does not establish prediction accuracy. The process uptime field resets on restart. Monthly availability requires independent monitoring.

## Local measurements and targets

The [development evidence](../evidence/dev3-planning-010.md) records two Windows loopback bursts. Each used 100 separate Firebase emulator accounts requesting empty estimate lists. Each returned 100 HTTP 200 responses. Both missed the standard API p95 target of less than 500 ms.

| Burst | p95 | Throughput | Conditions |
| --- | ---: | ---: | --- |
| First | 1,409 ms | 68.51 requests/s | An image build shared the 8 GB host. |
| Second | 3,141 ms | 30.59 requests/s | The build was paused. The database pool was warm. |

The runs do not isolate a cause or establish a speedup. Neither exercised extraction or PDF generation under concurrent load. The remaining proposed p95 targets are under two seconds for manual estimation, ten seconds for typical extraction and five seconds for PDF generation. Single-request timings cannot establish those percentiles. The unexpected 5xx target is below 0.5% at 100 concurrent test users. The monthly availability objective is 99.9%. Sustained production performance and availability remain unmeasured.

## Proposed monitoring and response

The [audit middleware](../../backend/app/middleware/audit_log.py) emits structured request events with method, route template, status, duration, user identifier and request ID. It skips some paths, including `/api/v1/health`. The following controls are recommendations. No external alert delivery, shared limiter or durable processing queue is established by these checks.

1. **Protect telemetry.** Keep request and user IDs in access-controlled logs with a defined retention period. Aggregate by route template, method, status class and release mode. Exclude raw URLs, query strings, tokens, passwords, document text, filenames, project details and personal identifiers from metrics and notifications. Check reverse proxy and application logs with synthetic secrets before enabling an exporter.
2. **Diagnose the list endpoint first.** Repeat the burst on an idle host with fixed concurrency and workload. Compare empty and populated portfolios. Measure client latency, event loop delay, Firebase verification time, database acquisition wait and query duration separately. Record throughput, sample counts, timeouts, cancellations, 429 responses, busy responses and unexpected 5xx. Keep rejected requests visible alongside successful-request latency. Verify a change with repeated comparable runs before changing pool or worker counts.
3. **Alert on persistent symptoms.** Track readiness failures separately from liveness. For repeated 503 responses, inspect the failing dependency and schema first. For a model load failure, verify the pinned artifact and preserve the integrity check. For sustained latency or unexpected error rates above target, route an aggregate alert to the responsible operator with the observation window, route template, request count, percentile and error counts. Set minimum sample sizes and escalation windows using observed traffic. Exercise delivery and recovery with synthetic failures.
4. **Share rate limits before scaling out.** The [launcher](../../backend/serve.py) uses one worker. The [limiter](../../backend/app/core/rate_limit.py) defaults to 200 requests per minute by remote address with route overrides. Before adding workers or replicas, use a shared backend with atomic counters and expiry. Validate trusted proxy handling, per-route limits, concurrent increments, expiration and behavior when the counter store is unavailable. Keep sensitive operations protected during outages.
5. **Bound expensive work.** The [isolated parser](../../backend/app/services/isolated_parser.py) has two process-local slots, a 30-second response wait and a one-million-character extraction limit. Stored documents are limited to 10 MiB. A busy parser returns HTTP 503 through the document service. Measure saturation and wait time before adding a durable queue. If needed, cap queue length and per-owner concurrency, enqueue opaque references, recheck authorization at execution, expire stale jobs, honor deletion and cancellation, and limit retries to transient failures. Test worker termination, duplicate delivery and cleanup. Queueing extraction alone cannot resolve the measured list latency.
