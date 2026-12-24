# Quarry: AI data analyst for plain-English questions over your warehouse

Quarry lets sales and finance people ask a sales warehouse questions in plain English. Claude writes the SQL and a short answer. Everything that decides whether the answer can be trusted is done by code: SQLite's own authorizer refuses any table or column the asker's role may not read, the connection is read-only, runaway queries are stopped, and every number in Claude's answer is checked against the rows the query returned before anyone sees it. Without being asked, code watches every product, region and channel for changes that are both unusual and large enough to matter, and breaks a margin change down into what caused it. A Monday report adds fixed KPI queries, flags what moved, and checks the paragraph Claude writes about it. People pin the answers they rely on, and each pin re-runs after every warehouse load and explains what moved. When analysts keep correcting Claude's SQL the same way, code proposes the correction as a metric definition, shows which answers it would change, and applies it to every later question once an analyst agrees.

The demo runs the real guard: Python and SQLite are loaded into the page, so any SQL you type there goes through the same `guard.py` as the tests.

**Live demo: https://sibrahimpa1.github.io/data-question-agent/**

The demo is a made-up hardware distributor, Harbor Supply, with a year of orders. A five-step tour starts on the first visit (the **Tour** button replays it). Switch between Marco (finance lead) and Dana (sales director) on the left, or press `R`; the sheets at the bottom, or keys `1`–`8`, move between views. You can:
- start from the signals on the first screen: code found South's October tools discounts, the margin drop they caused, and a bad batch of drills, and linked the first two;
- ask a question, pick a suggestion, or follow the "Next" questions under an answer;
- open "Why? Break it down" on the margin question to see which category caused the drop, split into its own margin moving and its share of revenue moving;
- press "Edit & run" on any answer, or "+ SQL", and run your own SQL through the guard in your browser; click a column on the left to add it;
- switch roles and watch the same question get refused for Dana, because it reads unit cost;
- hover an underlined number to see the result cell it came from;
- open the SQL, the rows, or download the result as CSV;
- open the **Pinboard**: the ERP's late cancellations moved Marco's revenue pins by 4% and 8%, explained row by row, while the margin and order value pins moved under the 2% threshold and stayed quiet. As Dana, her coupon pin is paused, because coupon codes became finance-only after the load;
- open **Review**: Ravi corrected two revenue answers by adding `status = 'completed'`; code proposed "revenue counts only completed orders", showed the Q3 Web figure it would change, and he applied it;
- press **Pin** on any answer to add it to your board;
- read the Monday report, where South's margin and the smaller average order are flagged;
- try the attacks on the Guard page and see which layer stopped each one, then write your own;
- open **Governance** for who asked what and how each question ended, what each person was sent, and new warehouse columns held back until classified;
- open **Admin** for the job queue, retries, the error queue, roles, integrations, API keys, webhooks in and out, settings with their ranges, and the audit chain.

![The Pinboard: Marco's revenue pins moved by the ERP's late cancellations, explained row by row, next to the day's signed loads](docs/screenshots/pinboard.png)

![Review: two corrections that add the same condition, and the definition code proposed from them with its what-if](docs/screenshots/review.png)

![The first screen: signals code found without being asked, and a question answered with its columns, a chart chosen by code and checked numbers](docs/screenshots/notebook.png)

## What it does

- **Permissions enforced by the database, not the prompt.** The guard registers an authorizer callback with SQLite. SQLite calls it for every table and column a query touches, including inside subqueries and `SELECT *`, and for every function. Anything outside the policy is denied before the query runs. HR tables are never connected, personal data (customer email and phone) is refused for everyone, and unit cost is hidden from the sales role.
- **Claude sees only what the role can read.** The schema in the prompt is built from the same policy, so the model rarely writes a query the guard will refuse. When it does, the refusal says exactly which column and why.
- **Every number checked.** Each number in the drafted answer must come from the result: a cell, a rounding of one, a value in thousands, or a difference within a row. If one doesn't, the draft is held back and a plain answer built from the result is shown instead, with the reason. In the demo, Claude's answer about order value by channel states a figure that isn't in the result, and you can see it held back.
- **Charts picked by code.** One value shows as a number, a period column as a line, a period plus a series as one line per series, a label with numbers as bars. The chart never depends on the model's opinion of the data.
- **Signals nobody asked for.** Each month, every product's return rate, every region and category's average discount, every region's margin, and every channel's revenue and cancellations are compared with that series' own last 12 months. A signal needs both a robust z-score of 4 or more and a change large enough to matter, so a quiet series with one odd month doesn't raise noise. Signals in the same region and month are linked as one story. Signals built on unit cost are hidden from the sales role, by the same policy as the queries.
- **Why a number moved.** A change in gross margin is split into what each segment contributed: its own margin moving, and its share of revenue moving toward or away from the average. The parts add up to the total. In the demo, Tools explains almost all of South's drop; in the weekly report, South's margin recovered but its growing share still pulled the total down.
- **The real guard in the browser.** The demo loads Pyodide (Python compiled to WebAssembly) with SQLite, writes this repository's own `quarry/*.py` into it, and builds the same warehouse. SQL typed into the demo is checked by the same authorizer, cost limit and row cap, with no JavaScript copy of any rule. CI runs the same cases in Pyodide and in CPython and requires identical answers.
- **Asks when the question is vague.** "How are we doing?" gets a question back with the three most useful options, not a guess.
- **Limits.** One statement per query, a cost limit on the work a query may do, and a row cap with a note when a result is cut.
- **A Monday report you can trust.** KPIs come from fixed, reviewed queries, compared week on week. Code flags anything past its threshold and any region below 35% margin. Claude writes the paragraph, and every number in it must match a KPI or a region figure.

## The metric layer

- **Metrics defined once.** Revenue, margin, return rate and the rest are defined in `quarry/semantic.py` and compiled to SQL there. Metrics built on net revenue follow its rules. An analysis is a small checked spec, so a link or an API call can only pick from what exists.
- **Every reading, with its number.** A plain question is read into a spec without a model. When a word has several meanings ("revenue", "last quarter"), each one comes back with the value it would have given. Words the reader didn't use are reported.
- **Why, what if, what next.** A change is split by region, category and so on into parts that add up exactly, down to discount or cost. What-ifs re-price the real order lines and give the break-even volume. Forecasts use whichever simple method missed least on past months, with an 80% range.
- **Definitions change with two people.** One proposes a version and sees every number it would move; someone else approves it.
- **Certifications lapse.** A certified analysis remembers the metric version, the columns and the order statuses it rested on, and says so when one changes.
- **A second opinion on Claude's SQL** that isn't a second model: the draft's result is compared with the metric layer's own.

## The service

Around the agent is a small production-shaped service (`quarry/service.py`, `quarry/platform/`):

- **Questions as jobs.** Each question is a background job keyed by asker, question and day, so a double submit is answered once and a model outage (529) retries with backoff. Every question is in the audit log with how it ended: answered, refused and why, or a draft held back.
- **Signal alerts, cut by role.** The nightly scan sends each new signal to its subscribers through Slack or email. A signal built on unit cost never reaches the sales role, by the same policy as the queries.
- **The Monday report per recipient.** Built once and delivered to each person. The sales cut drops margin and keeps only the narrative sentences that don't mention it; every number left is still checked. A bounced address goes to the error queue.
- **New columns are quarantined.** A nightly sync lists the warehouse's columns. One the policy has never seen is denied to every role and left out of the schema Claude sees, until an admin classifies it as allowed, finance-only or personal data. Without this, a column added upstream would be readable by default.
- **Roles and a hash-chained audit log.** Each entry carries the hash of the one before, so an edited or deleted entry breaks the chain. What a person may *read* is still decided by the guard's policy for their data role.
- **Pins that re-run on each load.** The warehouse (dbt, Fivetran or the ERP) calls `POST /api/hooks/warehouse` when a load finishes. The call is signed with HMAC-SHA256 over the timestamp and body, refused outside a five-minute window, and handled once per load id, so a retry from the sender does nothing. Every pin then re-runs as its owner. Results are compared row by row on their label columns; a change of 2% or more (a setting) sends the owner one Slack message and fires the `pin.changed` webhook once, with the rows that moved most. A smaller change is recorded quietly.
- **A pin never shows what its owner may no longer read.** If a column it reads is reclassified (here, a new `coupon_code` column classified finance-only), the pin is paused and its owner told why, instead of failing every night or leaking.
- **Corrections that teach.** Analysts mark an answer verified or correct its SQL; the correction runs through the same guard, and from then on that question is answered with the verified query for everyone. Code compares each correction's conditions with the original: when corrections to two different questions add the same condition to the same metric, it is proposed as a definition. The what-if re-runs every past query of that metric with the condition added and lists the answers it would change. Once an analyst applies it, code adds the condition to any later query of that metric that lacks it, before the query runs, and the answer says so. Only analysts apply definitions.
- **API keys and rate limits.** Scripts and BI tools use keys (`qy_…`, shown once, stored hashed, revocable) that act as a user, so the same role checks and guard policy apply. Every caller has a token-bucket limit (429 with `Retry-After`).
- **Outgoing webhooks** for `pin.changed`, `pin.paused`, `definition.applied` and `column.quarantined`, signed the same way and retried with backoff. **CSV exports** of the question log, the error queue, the audit log and any pin. **Settings** are checked against allowed ranges, and the secret ones are never returned. The service's own tables are created by ordered **migrations**.
- **A worker** (`python -m quarry worker`) runs queued jobs and the schedule: the signal scan every night, the Monday report on Monday morning. Docker Compose starts it next to the API.
- **Adapters with mocks** for the warehouse (Snowflake), Claude, Slack and email; **structured JSON logs**; SQLite for the service's own state.

![Governance: every question with how it ended](docs/screenshots/governance.png)

![Admin: jobs, retries, roles, integrations and the audit chain](docs/screenshots/admin.png)

| Role | Can |
|---|---|
| Finance | Ask (reads costs and margins), pin, subscribe to signals, export |
| Sales | Ask (unit cost hidden), pin, subscribe to signals |
| Analyst | Ask, pin, subscribe, review answers, apply definitions, run the scan and the report, sync the schema, export |
| Admin | Run the scan, report and sync, classify new columns, manage errors, settings, API keys and webhooks, export; can't query data |

## Run it

```bash
python -m quarry demo                                   # questions as both roles, the report, the evals
python -m quarry ask "Return rate for tools, last three months" --as sales
python -m quarry eval                                   # attacks, known answers, held-back drafts, report flags
python -m quarry site                                   # rebuild the live demo
pip install -r requirements.txt && python -m pytest -q
npm install --no-save --prefix tests pyodide@0.27.7     # optional: also check the browser engine against CPython
```

As a service, with Docker:

```bash
cp .env.example .env                                    # set QUARRY_LOAD_SECRET to accept warehouse loads
docker compose up --build -d                            # API on http://localhost:8005/docs, plus the worker
docker compose exec quarry python -m quarry key lena "First key"   # prints an API key for the admin
python -m quarry worker --once                          # or run queued jobs and the schedule once by hand
```

| Endpoint | What it does |
|---|---|
| `POST /api/ask` | Answer a question through the guard, as the asker's role (`X-API-Key`; with `AUTH=dev` a bare `X-User` header works too, for local use only) |
| `GET /api/answers`, `GET /api/answers/{key}` | The question log, paged and filtered; one answer with its SQL, rows and review |
| `POST /api/answers/{key}/review` | Verify or correct an answer (analysts) |
| `GET /api/definitions/suggestions`, `GET /api/definitions/{id}/what-if`, `POST /api/definitions/{id}/apply\|dismiss` | Definitions learned from corrections |
| `GET /api/pins`, `POST /api/pins`, `DELETE /api/pins/{id}` | Pins |
| `POST /api/hooks/warehouse` | Signed "load finished" from the warehouse; re-runs every pin |
| `GET\|POST /api/keys`, `DELETE /api/keys/{id}`, `GET\|POST /api/webhooks`, `DELETE /api/webhooks/{id}` | API keys and outgoing webhooks (admin) |
| `GET /api/export/{answers\|errors\|audit\|pin-<id>}.csv` | CSV exports |
| `POST /api/subscriptions` | Signal alerts by Slack or email |
| `POST /api/signals/scan`, `POST /api/report/send` | Queue the scan or the Monday report |
| `POST /api/schema/sync`, `GET /api/schema/columns`, `PUT /api/schema/columns/{table.column}` | Quarantine and classify new columns |
| `GET /api/jobs`, `/api/errors`, `/api/audit`, `/api/logs`, `/api/integrations` | Analysts and admins |
| `GET /api/health`, `/api/ready` | Liveness and readiness |
| `POST /api/errors/{job}/retry\|drop`, `PUT /api/settings/{key}`, `POST /api/worker/run` | Admin |

Python 3.9+ with the standard library. The warehouse (`data/harbor.db`) is generated on first run from a fixed seed, so every run gives the same numbers. No API key is needed: Claude's SQL and answers are recorded in `quarry/questions.py` and `quarry/recorded.json`. With `QUARRY_LIVE=1` and `ANTHROPIC_API_KEY` set, Claude writes new SQL for any question, and the same guard and checks apply. To use your own data, point `WAREHOUSE_PATH` at a SQLite copy of it and edit the policy in `quarry/guard.py`.

## How it works

| Part | File | What it decides |
|---|---|---|
| Guard | `quarry/guard.py` | The policy per role, the authorizer, read-only connection, single statement, cost limit, row cap, and plain-English refusals |
| Agent | `quarry/agent.py` | The schema each role may see, the chart for a result, which numbers an answer may state, and the fallback answer |
| Questions | `quarry/questions.py` | The recorded questions with Claude's SQL, and reference queries a person wrote for the evals |
| Insights | `quarry/insights.py` | The signal scan (robust z-score plus a material change, linked by region and month) and the margin breakdown into rate and mix |
| Browser engine | `quarry/web.py`, `web/engine.js` | Loads Pyodide and SQLite on first use, runs the guard for SQL typed in the demo, and names the layer that stopped a query |
| Report | `quarry/report.py` | Fixed KPI and region queries, week-on-week changes, flags, and the check on the narrative |
| Learning | `quarry/learn.py` | Which conditions a correction added, when they become a definition, the what-if, and adding the condition to a later query |
| Pins | `quarry/pins.py` | The row-by-row diff between two runs, what counts as material, and the alert text |
| Evals | `quarry/evals.py` | The signal scan must find exactly the planted stories and nothing else, the breakdown must add up and name Tools. Attacks that must be refused, known answers compared with the reference queries (one planted wrong query must be caught), held-back drafts, roles, row cap, report flags. Two planted wrong revenue queries must lead to exactly one definition, and every query it fixes must then match its reference. After a planted load of late cancellations, the revenue pins must alert and the margin and order value pins must stay quiet |
| Service | `quarry/service.py`, `quarry/api.py`, `quarry/platform/` | Jobs, alerts, the report per recipient, schema quarantine, pins and loads, reviews and definitions, keys, rate limits, webhooks, migrations, roles, audit chain and the API |
| Warehouse | `quarry/warehouse.py` | The synthetic data, with two stories planted in it: a South discount promotion that cuts margin, and a batch of defective drills. Two loads replay on a copy: late cancellations of October Web orders plus two new columns, then a routine refresh |

## Security and failure handling

`tests/test_security.py` covers each of these:

- **Rows as well as columns.** A regional manager's tables are replaced by views with only their region's rows. The authorizer refuses reads of the tables underneath unless they come from inside those views, whose names are random per query, so `main.orders` or a CTE called `orders` gets nowhere.
- **The log doesn't leak.** A logged answer's numbers and SQL are shown only to people whose own role could have run it. Pins and exports close the moment a column does, not at the next load.
- **API keys only**, unless `AUTH=dev`. Failed sign-ins are rate limited by address, bodies are capped at 64 KB, and each person has a daily share of warehouse work.
- **Loads are identified by their signed body**, so a captured request can't be replayed under a new id, and one that fails halfway can be sent again.
- **Two processes, one store.** Jobs are claimed under a lease: a job whose worker died is picked up by the next one, and a late result is ignored. The audit chain and record versions hold with several writers.
- **Outgoing webhooks** go to public HTTPS addresses only. The name is resolved at delivery, the checked address is the one connected to, and redirects aren't followed.

SQLite's limit on the size of a single value needs Python 3.11 or later; on older versions only the work and time limits apply.

## Design choices

- **Code decides, Claude drafts.** Claude is good at turning a question into SQL and a result into a sentence. Whether a query may run, which chart fits, and whether a number may be shown are decided by code that can be tested.
- **Refuse in the engine.** Checking SQL text with patterns misses subqueries, aliases and `SELECT *`. The authorizer sees what SQLite will actually read.
- **Show the work where people look.** Each answer shows the columns it read, the chart, and the checked numbers in one place. A refusal names the column and offers to ask as someone who may see it.
- **Run the real thing in the demo.** A demo that replays recorded answers proves less than one you can push on. Loading the actual guard into the page lets anyone try to get past it.
- **Evals that can fail.** The question set includes wrong queries on purpose. The evals pass only because they catch them.
- **Learn from people, through code.** Corrections are the best signal a data team has about what its metrics mean. Turning them into a definition is a comparison of SQL, not a model's guess, and nothing changes until an analyst has seen the what-if.
- **Tell people when their number moves, once.** A pin that changes quietly is worse than no pin. One message per load, with the rows that moved, and silence under the threshold.

## Screenshots

| | |
|---|---|
| ![Dana's pinboard: her coupon pin paused after coupon codes became finance-only](docs/screenshots/pinboard-sales.png) | ![The evals, including corrections that teach and pins after the planted load](docs/screenshots/evals.png) |
| ![Dana's own SQL, refused in the browser by the real guard because it reads unit cost](docs/screenshots/live-sql.png) | ![South's margin drop broken down by category: Tools explains almost all of it](docs/screenshots/breakdown.png) |
| ![The Monday report: what moved gross margin this week, by region](docs/screenshots/report.png) | ![Your own attack: salaries hidden in a CTE, refused](docs/screenshots/guard.png) |
| ![The same question refused for the sales director](docs/screenshots/refused.png) | ![Return rate by product, one line per product](docs/screenshots/returns.png) |

## License

MIT, see [LICENSE](LICENSE). All data is synthetic.
