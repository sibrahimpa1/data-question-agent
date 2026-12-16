# Round 2 audit: gaps against a production BI assistant

Audit of 2026-12-16: tests, evals and the offline demo pass; the service runs through `demo_run`. What a client
would still find missing, biggest first.

## Demo vs API

- **Saved questions and dashboards exist nowhere.** The notebook answers a question once; nothing can be pinned,
  re-run on a schedule or watched. The original brief promised saved dashboards and scheduled KPI reports per
  person; only the one Monday report exists, and its recipients are a setting.
- **Corrections go nowhere.** When an analyst sees a wrong query (the planted Q-10 counts cancelled orders as
  revenue), the evals catch it, but the product has no way to fix an answer, mark one verified, or learn from it.
  The next person asking the same thing gets the same wrong SQL.
- **The question log has no paging, search or filters** (`GET /api/answers` returns the latest 200), and there are
  no CSV exports of the log, the audit trail or an answer's rows from the API (the browser has a CSV button only).

## Jobs

- Retries, backoff, idempotency keys and the dead-letter queue are tested for questions, alerts and the report.
  There is **no worker process**: Docker runs the API only, so queued jobs run only when a request calls the worker
  endpoint.
- Nothing runs on a schedule: the nightly scan and Monday report are triggered by hand.

## Auth, roles, audit

- Roles are enforced in the service (good), and the audit log is hash-chained and verified.
- **No API keys**: `X-User` is the only identity, so a script or BI tool can't call the API as itself, and nothing
  can be revoked. **No rate limits** on `/api/ask`, which spends model tokens.
- Settings accept any value (`max_rows` could be set to a million; recipients to garbage).

## Integrations

- No **signed incoming webhook**: a dbt or Fivetran "load finished" event can't trigger the schema sync or a
  refresh; the sync is a button.
- No **outgoing webhooks** (signal found, column quarantined): alerts reach Slack and email only.
- **Migrations**: one schema list with a version row; no ordered migrations.

## UI

- The page uses the same frame as the other demos: a dark left rail plus a row of six top tabs. The notebook is
  the strongest part, but there is nowhere that feels like "my dashboards", and the first-time visitor gets no
  guided path through signals, a refusal and the guard.
- Governance and Admin are tables of the service run; nothing there can be acted on.

## Plan for tonight

1. Platform: ordered migrations, API keys (hashed, revocable, acting as a user), token-bucket rate limits, settings
   with ranges, paged and filtered question log, CSV exports, a worker process in Docker Compose with a schedule.
2. **Pinboard** (smart feature): pin any answer; every warehouse load re-runs each pin as its owner's role. A pin
   whose numbers move beyond its threshold is explained row by row (what changed, by how much) and its owner is
   alerted once per load; a pin the owner may no longer read is paused, not leaked.
3. **Corrections that teach** (smart feature): an analyst verifies or corrects an answer. The corrected SQL runs
   through the guard, the before/after difference is stored, and the verified query answers that question for
   everyone from then on. When corrections keep adding the same condition to the same metric (revenue counts
   completed orders only), code proposes a metric definition with a what-if over the question log; once the
   analyst lead applies it, any answer that breaks the definition is held back.
4. Signed incoming warehouse-load webhook (HMAC, age window, once per load id) that syncs the schema and refreshes
   pins; signed outgoing webhooks with retries.
5. UI: replace the tab row with a workspace built around the notebook (a pinboard, a review queue for
   corrections, a first-run tour), and make the new parts reachable by hash for screenshots.
