# cleany

Turn a WhatsApp chat with your house cleaner into structured data: **which days the cleaner came, how many hours,
what was done, what was bought, what was paid**, plus a **house manual** of recurring instructions and a
**calendar** (HTML + iCalendar).

Works on the raw WhatsApp export (`.zip` or `_chat.txt`, iOS or Android format). Defaults are tuned for
Italian-language chats, and all vocabulary is configurable.

## Install & run

```bash
pip install -e .            # or: pip install -e ".[test]" && pytest
cleany "WhatsApp Chat - Casa Luigi e Fabrizia.zip" -o output/
```

Options: `--cleaner NAME` (otherwise auto-detected), `--alias "Display name=Friendly name"` (repeatable),
`--initial-rate 10` (€/h before the first rate change found in the chat; otherwise inferred),
`--rate 2026-01-01=13` (extra rate change), `--schedule-from 2026-11-25 --schedule-until 2028-12-31`
(window for the forward schedule; defaults to today → 31 Dec two years later), `--monthfirst` (US date order).

```python
from cleany import extract, write_all, Config

ex = extract("export.zip", Config(aliases={"Luis": "Luigi"}))
for v in ex.visits:
    print(v.date, v.hours, [t.text for t in v.tasks])
write_all(ex, "output/")
```

## Outputs (`output/`)

| file | one row per | key columns |
|---|---|---|
| `visits.csv` | cleaner visit | date, weekday, hours, how hours were derived, rate, labour €, shopping €, paid €, balance after, task categories, task summary, notes/anomalies |
| `tasks.csv` | task message | visit_date, author, role (household/cleaner), kind (`request`, `cleaner_done`, `cleaner_question`, `cleaner_deferred`, `cleaner_note`), categories, status, text, replies |
| `ledger.csv` | money event | balance reports, payments, shopping expenses, rate changes, cash left by the household; derived labour/hours per step; arithmetic checks |
| `shopping.csv` | requested grocery item | visit_date, store, item, quantity, unit, requested_by, source, trip total € |
| `house_manual.csv` / `.md` | recurring instruction | category, instruction, times given, first/last date, other wordings; includes Q&A pairs |
| `extraordinary_summary.csv` | extraordinary task type | times, done / partial / requested-only, first & last date, days between occurrences (list, mean, median, min, max), days since last, next due estimate |
| `extraordinary_tasks.csv` | occurrence (episode) | date, task, status, days since previous same task, who asked, evidence messages |
| `extraordinary_mentions.csv` | message mentioning such a job | visit_date, task, author, kind (request / done / partial/deferred / remark) |
| `schedule.csv` / `.md` / `.ics`, `programma_straordinari.md` | future due date | forward plan for extraordinary jobs: date, weekday, task, cadence, original target, overdue flag |
| `schedule_cadences.csv` | extraordinary task type | cadence used (days), basis (observed median or policy), season, last occurrence, rationale |
| `scorte.csv` | cleaning supply | times it ran out, days between run-outs, last restock and by whom, purchases by cleaner/household, status, estimated next run-out, recommended spare stock, preference notes |
| `scorte_eventi.csv` | message about a supply | date, product, author, type (`esaurito`, `da_portare`, `comprato`, `previsto`, `altro`), text |
| `calendar.html` | — | self-contained month calendar; click a day for hours, money and all tasks; filter by category |
| `calendar.ics` | visit | import into Google/Apple Calendar |

## Shared Google Calendar

`cleany-gcal` publishes the extraordinary-task plan (`output/schedule.csv`) to a Google Calendar shared with
several people. It creates (or reuses) a secondary calendar, shares it, and adds one all-day event per visit day
that lists the jobs. The events don't block time and come with an 18:00 reminder the day before. Event ids are
derived from the date, so re-running updates events instead of duplicating them.

```bash
pip install -e ".[gcal]"
cleany-gcal --dry-run --email a@example.com --email b@example.com --email c@example.com   # preview
cleany-gcal --credentials client_secret.json --from 2027-01-01 \
            --email a@example.com --email b@example.com --email c@example.com
```

Writing to Google Calendar needs **OAuth** or a **service account**: an API key alone only reads public data.
* OAuth client (Desktop app) from Google Cloud Console → APIs & Services → Credentials, with the Calendar API
  enabled. A browser opens once to sign in, and the token is cached in `token.json`. The calendar belongs to
  whoever signs in.
* Service account key: the calendar belongs to the service account and is shared with the e-mails.

Options: `--name`, `--role reader|writer|owner`, `--tz`, `--until`, `--reminder-minutes` (-1 = none), `--no-notify`.

## How it works

* **Parsing** (`parser.py`): handles multi-line messages, omitted media, edited/deleted markers and the invisible
  Unicode marks WhatsApp inserts.
* **Visits** (`visits.py`): a visit day is one with an arrival message ("Tra poco arrivo", "Più meno 14.00", …)
  or a balance report. A report posted *before* that day's arrival, or one that says "ieri", is attributed to the
  previous visit. An ETA sent after 19:00 counts for the next day. Announcements such as "vengo martedì, giovedì
  e venerdì" give the *planned* days, and newer announcements override older ones.
* **Ledger** (`ledger.py`, `visits.py`): the cleaner keeps a running balance in her messages:
  * `Sono N` / `rimane da dare N` means N is owed to her (balance −N).
  * `Rimane N (in più)` means the household has N in credit (balance +N).
  * `pagato N` is a payment, and `Al Unes -N` is shopping she paid for.

  Labour per step = `prev_balance + paid − shopping − new_balance`, and hours = labour ÷ hourly rate. Rate changes
  ("Da adesso chiedo 12€/h") are detected. The rate before the first change is inferred as the one that makes
  hours whole half-hours. When one report covers several visits, the labour is split evenly between them. Typos
  and internal arithmetic errors in the cleaner's messages are flagged in `notes`.
* **Tasks** (`tasks.py`): household messages that match a category (laundry, bed linen, cooking, shopping, …) are
  attached to the next visit that hasn't ended. A day named at the start of the message ("Domani…", "Giovedì…")
  overrides that. The cleaner's own messages during a visit become questions, done-reports or notes. A request's
  status comes from the cleaner's reply (ack, "ho fatto…", "farò domani").
* **Shopping** (`shopping.py`): grocery vocabulary plus quantities ("3 mazzi di cime di rapa") from shopping
  requests and from messages exchanged while the cleaner is at the shop.
* **Extraordinary tasks** (`extraordinary.py`): non-routine deep-cleaning jobs (mosquito screens, windows, sills,
  radiators, dishwasher filter, tops of doors and wardrobes, inside cupboards, skirting boards, sofas, rugs,
  balcony, tiles, fridge, …). Each mention is classified as a request, a done report, partial/deferred or a remark,
  with clause-level parsing ("Ho fatto i vetri, zanzariere… farò i battiscopa"). Mentions of the same job within
  14 days are merged into one *episode*, and intervals are measured between episodes. They're marked ★ in the
  calendar.
* **Schedule** (`schedule.py`): the next due date is last occurrence + cadence. The cadence is the observed median
  interval, unless `CADENCE_POLICY` overrides it (too little data, seasonal jobs such as mosquito screens
  Apr–Sep, or on-demand jobs such as spills). Dates are moved to the cleaner's usual weekdays (the 3 most frequent
  in the history). They skip absence gaps of 12–35 days seen in the history (repeated yearly, e.g. August and
  Christmas). Each job has a weight (long job 1, short job ½, a machine setting ¼). A visit holds at most 2 weight units, so
  overdue jobs are spread over the first visits. Jobs with no history are staggered across their first cycle.
  `CADENCE_POLICY` also holds suggested jobs that never appear in the chat (oven, hood filters, descaling, …).
  The Italian version of the plan is `programma_straordinari.md`, and `schedule.csv` has a `task_it` column.
* **Supplies** (`supplies.py`): detects cleaning products (acido citrico, Viakal, guanti, detergents, bin bags, swiffer,
  mop and bucket, …) in messages such as "serve da comprare…", "è finito…", "serve da portare su…" and
  "ho preso anche…". Clause-level parsing separates "ho preso X" from "serve Y" in the same message. Run-out
  mentions within 14 days form one event, and a later purchase closes it. Output columns are in Italian.
* **House manual** (`manual.py`): splits messages into single instructions and keeps the procedural ones
  (temperatures, minutes, programmes, "attenta", "sempre", …). Near-duplicates are merged and counted.

Everything is rule-based and deterministic (no network, no LLM). Adapt it by passing a `Config` with your own
`categories`, `groceries`, `stores` or rate schedule.

## Limitations

The output is inferred from chat text. Tasks the household asked for are not proof the work was done; check the
`status` column. Visits with no message at all are invisible, and the hours for the last visit are unknown until
the next balance report.
