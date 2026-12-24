# Quarry

Ask a sales warehouse in plain English. Quarry shows what the question was taken to mean, the value every other meaning would have given, why the number moved, and what it would be otherwise. Each person gets only the rows and columns they may read.

**[Open the demo](https://sibrahimpa1.github.io/data-question-agent/)**. Python and SQLite run in the page, so it uses this repository's own code, not a copy of its rules. The data is a made-up hardware distributor.

![A question read as a sentence whose parts can be changed, the answer, a chart, and the other things it could mean with their values](docs/screenshots/ask.png)

## What it does

- **Reads a question into a checked spec.** No model is needed for that. Click any part of the sentence to change it. Words it didn't use are listed.
- **Explains a change.** The change is split by region, category, product and so on into parts that add up to it, then down to discount, cost, volume or mix.
- **Works back from a target.** Name a margin, profit or revenue figure and see the discount, volume or unit cost that would reach it alone, in the corner the change came from and across the board, or that nothing would.
- **What if and what next.** What-ifs re-price the real order lines and give the break-even volume. Forecasts use whichever simple method missed least on past months, and show that miss.
- **Defines metrics once.** One person proposes a new version and sees every number it would move. Someone else approves it.
- **Certified answers lapse.** When a load adds an order status or a metric changes version, the board says which certified answers no longer hold and why.
- **Limits rows as well as columns.** Priya sees South only. The compare view runs one question as each role and checks that Priya's answer equals the South part of finance's.
- **Checks a model's draft.** A drafted query is compared with the metric layer's own result, and a drafted sentence is held back if it states a number that isn't in the rows.

![What it would take to bring gross margin back to the month before](docs/screenshots/target.png)

![The board after a load: certified answers that lapsed, with the reason](docs/screenshots/board.png)

![A proposed change to net revenue with every number it would move](docs/screenshots/metrics.png)

![Which tables, rows and columns each role may read](docs/screenshots/access.png)

## Try in the demo

1. Open **Why** on the first question and follow the fall in margin to South, then Tools.
2. Open **Target** next to it to see what would bring the margin back, then open one of the answers in **What if**.
3. On **Board**, run the three loads. The third one brings a status nobody has decided how to count.
4. On **Metrics**, choose "Change what counts", add the new status, propose it, then approve it as someone else.
5. On **Access**, open SQL and try to get past the guard, as Marco or as Priya.

## Run it

```bash
python -m quarry demo                                   # questions as both roles, the report, the evals
python -m quarry ask "Return rate for tools, last three months" --as sales
python -m quarry eval
python -m quarry site                                   # rebuild the demo page
pip install -r requirements.txt && python -m pytest -q
npm install --no-save --prefix tests pyodide@0.27.7 jsdom@24.1.3   # optional: tests of the browser engine and the page
```

As a service:

```bash
cp .env.example .env                                    # set QUARRY_LOAD_SECRET to accept warehouse loads
docker compose up --build -d                            # API on http://localhost:8005/docs, plus the worker
docker compose exec quarry python -m quarry key lena "First key"
```

Python 3.9 or later. The core uses the standard library only. No API key is needed: the drafted SQL and answers in `quarry/questions.py` and `quarry/sample.json` are samples, not saved output from a model call. With `QUARRY_LIVE=1` and `ANTHROPIC_API_KEY`, Claude drafts instead, and the same checks apply. That path has not been run against the real API here.

## How it is built

| Part | Files |
|---|---|
| Guard: policy, authorizer, row views, limits | `quarry/guard.py` |
| Metric layer: definitions compiled to SQL | `quarry/semantic.py`, `quarry/reader.py` |
| Why, what if, target, forecast | `quarry/explain.py` |
| Certificates, comparing loads, impact, role proof | `quarry/live.py` |
| Drafts and number checks | `quarry/agent.py` |
| Signals, Monday report, corrections, pins | `quarry/insights.py`, `report.py`, `learn.py`, `pins.py` |
| Service: jobs, webhooks, keys, roles, audit, API | `quarry/service.py`, `quarry/api.py`, `quarry/platform/` |
| Demo page | `web/`, built by `quarry/sitebuild.py` |

- **Code decides, the model drafts.** Whether a query may run, what a metric means and whether a number may be shown are all decided by code.
- **Refuse in the engine.** SQLite asks the guard about every table and column a query touches, so subqueries, aliases and `SELECT *` don't get around it.
- **One engine.** The same cases run in the browser build and in CPython, and must give identical answers.
- **Evals that can fail.** Wrong queries are planted on purpose and have to be caught.

## Security

`tests/test_security.py` covers each of these:

- A regional manager's tables are replaced by views of their region's rows. Reading the tables underneath is refused, by schema name or by a CTE with the same name.
- A logged answer's numbers and SQL are shown only to people whose own role could have run it. Pins and exports close as soon as a column does.
- The API takes keys only, unless `AUTH=dev`. Failed sign-ins are rate limited by address, bodies are capped, and each person has a daily share of warehouse work.
- A load is identified by its signed body, so a captured request can't be replayed under a new id.
- Jobs are claimed under a lease, so a dead worker's job is picked up by the next one and its late result is ignored.
- Outgoing webhooks go to public HTTPS addresses only. The address that was checked is the one connected to, and redirects aren't followed.

## Limits

- The warehouse is SQLite. Snowflake, Slack and email are mocks behind adapters.
- The reader knows the metrics and dimensions in `quarry/semantic.py`. Other questions need a model or your own SQL.
- What-ifs and targets assume everything else stays the same. How strongly buyers react to price is the asker's guess, not an estimate from the data.
- The Monday report covers one fixed week of the sample data.
- What the page saves stays in that browser. The page doesn't talk to the service.
- SQLite's limit on the size of one value needs Python 3.11. Older versions have the work and time limits only.

## License

MIT, see [LICENSE](LICENSE). All data is synthetic. The page embeds DM Sans (SIL Open Font License, `web/fonts/`) and Lucide icons (ISC).
