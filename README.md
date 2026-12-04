# Quarry: AI data analyst for plain-English questions over your warehouse

Quarry lets sales and finance people ask a sales warehouse questions in plain English. Claude writes the SQL and a short answer. Everything that decides whether the answer can be trusted is done by code: SQLite's own authorizer refuses any table or column the asker's role may not read, the connection is read-only, runaway queries are stopped, and every number in Claude's answer is checked against the rows the query returned before anyone sees it. Without being asked, code watches every product, region and channel for changes that are both unusual and large enough to matter, and breaks a margin change down into what caused it. A Monday report adds fixed KPI queries, flags what moved, and checks the paragraph Claude writes about it.

The demo runs the real guard: Python and SQLite are loaded into the page, so any SQL you type there goes through the same `guard.py` as the tests.

**Live demo: https://sibrahimpa1.github.io/data-question-agent/**

The demo is a made-up hardware distributor, Harbor Supply, with a year of orders. Switch between Marco (finance lead) and Dana (sales director) on the left, or press `R`. You can:
- start from the signals on the first screen: code found South's October tools discounts, the margin drop they caused, and a bad batch of drills, and linked the first two;
- ask a question, pick a suggestion, or follow the "Next" questions under an answer;
- open "Why? Break it down" on the margin question to see which category caused the drop, split into its own margin moving and its share of revenue moving;
- press "Edit & run" on any answer, or "+ SQL", and run your own SQL through the guard in your browser; click a column on the left to add it;
- switch roles and watch the same question get refused for Dana, because it reads unit cost;
- hover an underlined number to see the result cell it came from;
- open the SQL, the rows, or download the result as CSV;
- read the Monday report, where South's margin and the smaller average order are flagged;
- try the attacks on the Guard page and see which layer stopped each one, then write your own;
- open **Governance** for who asked what and how each question ended, what each person was sent, and new warehouse columns held back until classified;
- open **Admin** for the job queue, retries, the error queue, roles, integrations, the audit chain and logs.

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

## The service

Around the agent is a small production-shaped service (`quarry/service.py`, `quarry/platform/`):

- **Questions as jobs.** Each question is a background job keyed by asker, question and day, so a double submit is answered once and a model outage (529) retries with backoff. Every question is in the audit log with how it ended: answered, refused and why, or a draft held back.
- **Signal alerts, cut by role.** The nightly scan sends each new signal to its subscribers through Slack or email. A signal built on unit cost never reaches the sales role, by the same policy as the queries.
- **The Monday report per recipient.** Built once and delivered to each person. The sales cut drops margin and keeps only the narrative sentences that don't mention it; every number left is still checked. A bounced address goes to the error queue.
- **New columns are quarantined.** A nightly sync lists the warehouse's columns. One the policy has never seen is denied to every role and left out of the schema Claude sees, until an admin classifies it as allowed, finance-only or personal data. Without this, a column added upstream would be readable by default.
- **Roles and a hash-chained audit log.** Each entry carries the hash of the one before, so an edited or deleted entry breaks the chain. What a person may *read* is still decided by the guard's policy for their data role.
- **Adapters with mocks** for the warehouse (Snowflake), Claude, Slack and email; **structured JSON logs**; SQLite for the service's own state.

![Governance: every question with how it ended](docs/screenshots/governance.png)

![Admin: jobs, retries, roles, integrations and the audit chain](docs/screenshots/admin.png)

| Role | Can |
|---|---|
| Finance | Ask (reads costs and margins), subscribe to signals |
| Sales | Ask (unit cost hidden), subscribe to signals |
| Analyst | Ask, subscribe, run the scan and the report, sync the schema |
| Admin | Run the scan, report and sync, classify new columns, manage errors and settings; can't query data |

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
cp .env.example .env
docker compose up --build                               # http://localhost:8005/docs
```

| Endpoint | What it does |
|---|---|
| `POST /api/ask` | Answer a question through the guard, as the asker's role (`X-User` stands in for SSO) |
| `GET /api/answers` | The question log |
| `POST /api/subscriptions` | Signal alerts by Slack or email |
| `POST /api/signals/scan`, `POST /api/report/send` | Queue the scan or the Monday report |
| `POST /api/schema/sync`, `GET /api/schema/columns`, `PUT /api/schema/columns/{table.column}` | Quarantine and classify new columns |
| `GET /api/jobs`, `/api/errors`, `/api/audit`, `/api/logs`, `/api/health` | Admin |
| `POST /api/errors/{job}/retry\|drop`, `PUT /api/settings/{key}`, `POST /api/worker/run` | Admin |

Python 3.9+ with the standard library. The warehouse (`data/harbor.db`) is generated on first run from a fixed seed, so every run gives the same numbers. No API key is needed: Claude's SQL and answers are recorded in `quarry/questions.py` and `quarry/recorded.json`. With `QUARRY_LIVE=1` and `ANTHROPIC_API_KEY` set, Claude writes new SQL for any question, and the same guard and checks apply. To use a real warehouse, point the guard at a read-only replica or an export (see `.env.example`).

## How it works

| Part | File | What it decides |
|---|---|---|
| Guard | `quarry/guard.py` | The policy per role, the authorizer, read-only connection, single statement, cost limit, row cap, and plain-English refusals |
| Agent | `quarry/agent.py` | The schema each role may see, the chart for a result, which numbers an answer may state, and the fallback answer |
| Questions | `quarry/questions.py` | The recorded questions with Claude's SQL, and reference queries a person wrote for the evals |
| Insights | `quarry/insights.py` | The signal scan (robust z-score plus a material change, linked by region and month) and the margin breakdown into rate and mix |
| Browser engine | `quarry/web.py`, `web/engine.js` | Loads Pyodide and SQLite on first use, runs the guard for SQL typed in the demo, and names the layer that stopped a query |
| Report | `quarry/report.py` | Fixed KPI and region queries, week-on-week changes, flags, and the check on the narrative |
| Evals | `quarry/evals.py` | The signal scan must find exactly the planted stories and nothing else, the breakdown must add up and name Tools. Attacks that must be refused, known answers compared with the reference queries (one planted wrong query must be caught), held-back drafts, roles, row cap, report flags |
| Service | `quarry/service.py`, `quarry/api.py`, `quarry/platform/` | Jobs, alerts, the report per recipient, schema quarantine, roles, audit chain and the API |
| Warehouse | `quarry/warehouse.py` | The synthetic data, with two stories planted in it: a South discount promotion that cuts margin, and a batch of defective drills |

## Design choices

- **Code decides, Claude drafts.** Claude is good at turning a question into SQL and a result into a sentence. Whether a query may run, which chart fits, and whether a number may be shown are decided by code that can be tested.
- **Refuse in the engine.** Checking SQL text with patterns misses subqueries, aliases and `SELECT *`. The authorizer sees what SQLite will actually read.
- **Show the work where people look.** Each answer shows the columns it read, the chart, and the checked numbers in one place. A refusal names the column and offers to ask as someone who may see it.
- **Run the real thing in the demo.** A demo that replays recorded answers proves less than one you can push on. Loading the actual guard into the page lets anyone try to get past it.
- **Evals that can fail.** The question set includes a wrong query on purpose. The evals pass only because they catch it.

## Screenshots

| | |
|---|---|
| ![Dana's own SQL, refused in the browser by the real guard because it reads unit cost](docs/screenshots/live-sql.png) | ![South's margin drop broken down by category: Tools explains almost all of it](docs/screenshots/breakdown.png) |
| ![The Monday report: what moved gross margin this week, by region](docs/screenshots/report.png) | ![Your own attack: salaries hidden in a CTE, refused](docs/screenshots/guard.png) |
| ![The same question refused for the sales director](docs/screenshots/refused.png) | ![Return rate by product, one line per product](docs/screenshots/returns.png) |

## License

MIT, see [LICENSE](LICENSE). All data is synthetic.
