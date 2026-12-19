"""Write an :class:`Extraction` to CSV / Markdown / HTML / ICS files."""

from __future__ import annotations

import csv
from datetime import timedelta
from pathlib import Path

from .calendar import render_html, render_ics
from .pipeline import Extraction
from .textutil import WEEKDAY_NAMES_EN, shorten


def _fmt(x, nd=2):
    if x is None:
        return ""
    if isinstance(x, float):
        return f"{round(x, nd):g}"
    return x


def _write(path: Path, header: list[str], rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([_fmt(x) for x in r])


def category_summary(tasks, labels) -> str:
    counts: dict[str, int] = {}
    for t in tasks:
        for c in t.categories:
            counts[c] = counts.get(c, 0) + 1
    return "; ".join(f"{labels.get(k, k)} ({n})" for k, n in sorted(counts.items(), key=lambda kv: -kv[1]))


def write_visits(ex: Extraction, path: Path) -> None:
    labels = {c.key: c.label for c in ex.config.categories} | {"other": "Other"}
    extra: dict = {}
    for e in ex.extra_episodes:
        extra.setdefault(e.date, []).append(f"{e.label} ({e.status.split(' ')[0]})")
    rows = []
    for v in ex.visits:
        rows.append([
            v.date.isoformat(), WEEKDAY_NAMES_EN[v.date.weekday()],
            v.arrival.strftime("%H:%M") if v.arrival else "",
            v.last_msg.strftime("%H:%M") if v.last_msg and v.last_msg.date() == v.date else "",
            v.hours, v.hours_method, v.rate, v.labor_eur, v.shopping_eur or None, ", ".join(sorted(v.stores)),
            v.paid_eur or None, v.balance_after, "yes" if v.planned else "no", "; ".join(v.evidence),
            sum(1 for t in v.tasks if t.role == "household"), sum(1 for t in v.tasks if t.role == "cleaner"), v.photos,
            category_summary(v.tasks, labels), "; ".join(extra.get(v.date, [])),
            " | ".join(shorten(t.text, 90) for t in v.tasks)[:1500],
            "; ".join(dict.fromkeys(v.notes)),
        ])
    _write(path, ["date", "weekday", "arrival_msg_time", "last_msg_time", "hours", "hours_method", "rate_eur_h",
                  "labour_eur", "shopping_eur", "stores", "paid_eur", "balance_after_eur", "announced_in_advance",
                  "evidence", "n_requests", "n_cleaner_updates", "n_photos_by_cleaner", "task_categories", "extraordinary_tasks",
                  "tasks_summary", "notes"], rows)


def write_tasks(ex: Extraction, path: Path) -> None:
    labels = {c.key: c.label for c in ex.config.categories} | {"other": "Other"}
    _write(path, ["visit_date", "message_datetime", "author", "role", "kind", "categories", "status", "text", "replies"],
           ([t.visit_date.isoformat() if t.visit_date else "", t.message.timestamp.isoformat(sep=" "), t.author,
             t.role, t.kind, "; ".join(labels.get(c, c) for c in t.categories), t.status,
             " ".join(t.text.split()), " / ".join(" ".join(r.split()) for r in t.replies)] for t in ex.tasks))


def write_ledger(ex: Extraction, path: Path) -> None:
    _write(path, ["datetime", "visit_date", "event", "paid_eur", "shopping_eur", "labour_eur", "rate_eur_h", "hours",
                  "visits_covered", "balance_after_eur", "balance_meaning", "text", "notes"],
           ([e.timestamp.isoformat(sep=" "), e.visit_date.isoformat() if e.visit_date else "", e.kind, e.paid_eur,
             e.shopping_eur, e.labor_eur, e.rate, e.hours, e.visits_covered, e.balance_after,
             "" if e.balance_after is None else ("credit (prepaid)" if e.balance_after > 0 else
                                                 "owed to cleaner" if e.balance_after < 0 else "settled"),
             " ".join(e.text.split()), e.notes] for e in ex.ledger))


def write_shopping(ex: Extraction, path: Path) -> None:
    _write(path, ["visit_date", "message_datetime", "store", "item", "quantity", "unit", "requested_by", "source",
                  "trip_total_eur", "text"],
           ([i.visit_date.isoformat() if i.visit_date else "", i.timestamp.isoformat(sep=" "), i.store, i.item,
             i.quantity, i.unit, i.requested_by, i.source, i.trip_total_eur or None, " ".join(i.text.split())]
            for i in ex.shopping))


def write_manual(ex: Extraction, csv_path: Path, md_path: Path | None = None) -> None:
    _write(csv_path, ["category", "kind", "instruction", "times_given", "first_date", "last_date", "given_by",
                      "other_wordings"],
           ([e.category, e.kind, " ".join(e.instruction.split()), e.times_given, e.first_date.isoformat(),
             e.last_date.isoformat(), ", ".join(sorted(e.given_by)),
             " || ".join(" ".join(v.split()) for v in e.variants if v != e.instruction)] for e in ex.manual))
    if md_path:
        lines = [f"# House manual — {ex.chat.title or 'household'}", "",
                 "Recurring instructions given to the cleaner, grouped by area. "
                 "`×N` = how many times it was said in the chat.", ""]
        cur = None
        for e in ex.manual:
            if e.category != cur:
                cur = e.category
                lines += ["", f"## {cur}", ""]
            txt = " ".join(e.instruction.split())
            lines.append(f"- {'**Q&A** ' if e.kind == 'Q&A' else ''}{txt}  _(×{e.times_given}, "
                         f"{e.first_date.isoformat()} → {e.last_date.isoformat()})_")
        md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_extraordinary(ex: Extraction, out: Path) -> None:
    _write(out / "extraordinary_tasks.csv",
           ["date", "task", "status", "days_since_previous_same_task", "first_requested", "requested_by",
            "n_mentions", "evidence"],
           ([e.date.isoformat(), e.label, e.status, e.days_since_previous,
             min((m.message.date for m in e.mentions if m.role == "household"), default=None),
             ", ".join(sorted({m.author for m in e.mentions if m.role == "household"})), len(e.mentions),
             " | ".join(f"{m.message.timestamp:%Y-%m-%d} {m.author} [{m.kind}]: {shorten(m.text, 160)}" for m in e.mentions)]
            for e in ex.extra_episodes))
    _write(out / "extraordinary_summary.csv",
           ["task", "times", "done_reported", "partially_done", "requested_only", "first", "last", "days_between",
            "mean_days_between", "median_days_between", "min_days_between", "max_days_between",
            "days_since_last_at_chat_end", "next_due_estimate"],
           ([s.label, s.episodes, s.done, s.partial, s.requested_only, s.first.isoformat(), s.last.isoformat(),
             " ".join(map(str, s.intervals)), s.mean_interval, s.median_interval,
             min(s.intervals) if s.intervals else None, max(s.intervals) if s.intervals else None,
             s.days_since_last, s.next_due.isoformat() if s.next_due else None] for s in ex.extra_summary))
    _write(out / "extraordinary_mentions.csv",
           ["visit_date", "message_datetime", "task", "author", "role", "kind", "text"],
           ([m.date.isoformat(), m.message.timestamp.isoformat(sep=" "), m.type_key, m.author, m.role, m.kind,
             " ".join(m.text.split())] for m in ex.extra_mentions))


def write_schedule(ex: Extraction, out: Path, start, end, max_per_visit: int = 2) -> dict[str, Path]:
    from datetime import datetime, timezone

    from .calendar import _fold, _ics_escape
    from .schedule import CADENCE_POLICY, LABELS_IT, plan
    cads, items, wds, absences = plan(ex, start, end, max_per_visit)
    weight = {k: p.weight for k, p in CADENCE_POLICY.items()}
    it = lambda k, fallback: LABELS_IT.get(k, fallback)  # noqa: E731
    paths = {"schedule": out / "schedule.csv", "schedule_md": out / "schedule.md", "schedule_ics": out / "schedule.ics",
             "cadences": out / "schedule_cadences.csv"}
    _write(paths["schedule"], ["date", "weekday", "task", "task_it", "weight", "occurrence", "every_days", "target_date",
                               "overdue_now", "notes"],
           ([i.date.isoformat(), WEEKDAY_NAMES_EN[i.date.weekday()], i.label, it(i.key, i.label),
             weight.get(i.key, 1.0), i.occurrence, i.cadence_days,
             i.target_date.isoformat(), "yes" if i.overdue_at_start else "", "; ".join(i.notes)] for i in items))
    _write(paths["cadences"], ["task", "task_it", "every_days", "weight", "source", "season_months", "last_occurrence",
                               "rationale", "scheduled_occurrences"],
           ([c.label, it(c.key, c.label), c.days, weight.get(c.key, 1.0), c.source, " ".join(map(str, c.season)) if c.season else "",
             c.last_done.isoformat() if c.last_done else "", c.reason, sum(1 for i in items if i.key == c.key)]
            for c in sorted(cads, key=lambda c: (c.on_demand, c.days or 0))))

    wd_names = ", ".join(WEEKDAY_NAMES_EN[w] for w in wds)
    ab = "; ".join(f"{s[1]:02d}/{s[0]:02d}–{e[1]:02d}/{e[0]:02d}" for s, e in absences)
    lines = [f"# Extraordinary cleaning schedule {start.isoformat()} → {end.isoformat()}", "",
             f"Planned on the cleaner's usual days ({wd_names}), at most {max_per_visit} extraordinary jobs per visit, "
             f"skipping the absence periods seen in the chat ({ab}, repeated yearly).", "",
             "## Cadences", "", "| Task | Every | Basis | Last done/asked |", "|---|---|---|---|"]
    for c in sorted(cads, key=lambda c: (c.on_demand, c.days or 0)):
        every = "on demand" if c.on_demand else f"{c.days} days" + (" (Apr–Sep only)" if c.season else "")
        lines.append(f"| {c.label} | {every} | {c.reason} | {c.last_done.isoformat() if c.last_done else ''} |")
    cur = None
    for i in items:
        mk = i.date.strftime("%B %Y")
        if mk != cur:
            cur = mk
            lines += ["", f"## {mk}", ""]
        flag = " **(overdue)**" if i.overdue_at_start else ""
        lines.append(f"- {WEEKDAY_NAMES_EN[i.date.weekday()]} {i.date.day:02d} — {i.label}{flag}")
    paths["schedule_md"].write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Italian version
    mesi = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
            "novembre", "dicembre"]
    gg = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]
    stag = {4: "apr", 5: "mag", 6: "giu", 7: "lug", 8: "ago", 9: "set", 10: "ott"}
    peso = {1.0: "lungo", 0.5: "breve", 0.25: "impostazione"}
    lines = [f"# Programma lavori straordinari {start:%d/%m/%Y} → {end:%d/%m/%Y}", "",
             f"Nei giorni abituali della collaboratrice ({', '.join(gg[w] for w in wds)}), capacità {max_per_visit:g} "
             "per visita (lavoro lungo = 1, breve = ½, impostazione = ¼), escluse le assenze viste in chat "
             + "; ".join(f"{s[1]:02d}/{s[0]:02d}–{e[1]:02d}/{e[0]:02d}" for s, e in absences) + ".", "",
             "## Frequenze", "", "| Lavoro | Frequenza | Peso | Volte | Ultima volta | Base |", "|---|---|---|---|---|---|"]
    for c in sorted(cads, key=lambda c: (c.on_demand, c.days or 0, it(c.key, c.label))):
        if c.on_demand:
            freq = "quando serve"
        else:
            freq = f"ogni {c.days} giorni" + (f" (solo {', '.join(stag.get(m, str(m)) for m in c.season)})" if c.season else "")
        base = "storico chat" if c.last_done else "suggerito"
        lines.append(f"| {it(c.key, c.label)} | {freq} | {peso.get(weight.get(c.key, 1.0), '')} | "
                     f"{sum(1 for i in items if i.key == c.key) or '–'} | "
                     f"{c.last_done.strftime('%d/%m/%Y') if c.last_done else '–'} | {base} |")
    cur = None
    for i in items:
        mk = f"{mesi[i.date.month - 1].capitalize()} {i.date.year}"
        if mk != cur:
            cur = mk
            lines += ["", f"## {mk}", ""]
        lines.append(f"- {gg[i.date.weekday()]} {i.date.day:02d} — {it(i.key, i.label)}"
                     + (" **(in ritardo)**" if i.overdue_at_start else ""))
    paths["schedule_it"] = out / "programma_straordinari.md"
    paths["schedule_it"].write_text("\n".join(lines) + "\n", encoding="utf-8")

    # One row per task: history from the chat, how often, next date
    import statistics
    stato_it = {"done": "fatto", "partially": "in parte", "requested": "richiesto"}
    eps: dict[str, list] = {}
    for e in ex.extra_episodes:
        eps.setdefault(e.type_key, []).append(e)
    dmy = lambda x: x.strftime("%d/%m/%Y") if x else ""  # noqa: E731
    def motivo(c, es) -> str:
        if c.on_demand:
            return "lavoro occasionale: si fa quando serve"
        gaps = [e.days_since_previous for e in es if e.days_since_previous is not None]
        med = statistics.median(gaps) if gaps else None
        if c.source.startswith("median") or (med and abs(med - c.days) <= 0.1 * c.days):
            return "frequenza ricavata dallo storico della chat (mediana degli intervalli)"
        if c.season and es:
            return "lavoro stagionale: intervallo osservato nella stagione, solo nei mesi indicati"
        if es:
            return "storico poco indicativo (pochi casi o un unico progetto): frequenza scelta"
        if c.season:
            return "suggerito: lavoro stagionale"
        return "suggerito: mai richiesto in chat"

    rows = []
    for c in sorted(cads, key=lambda c: (c.on_demand, c.days or 0, it(c.key, c.label))):
        es = sorted(eps.get(c.key, []), key=lambda e: e.date)
        gaps = [e.days_since_previous for e in es if e.days_since_previous is not None]
        mine = [i for i in items if i.key == c.key]
        nxt = mine[0].date if mine else None
        if c.on_demand:
            freq = "quando serve"
        else:
            freq = f"ogni {c.days} giorni" + (" (solo " + ", ".join(stag.get(m, str(m)) for m in c.season) + ")"
                                             if c.season else "")
        rows.append([
            it(c.key, c.label), len(es), sum(e.status.startswith("done") for e in es),
            "; ".join(f"{dmy(e.date)} ({next((v for k, v in stato_it.items() if e.status.startswith(k)), e.status)})"
                      for e in es),
            dmy(es[-1].date) if es else "", " ".join(map(str, gaps)),
            statistics.median(gaps) if gaps else None,
            c.days, freq, "storico chat" if es else "suggerito", peso.get(weight.get(c.key, 1.0), ""),
            dmy(nxt), (nxt - start).days if nxt else None,
            "sì" if mine and mine[0].overdue_at_start else "", len(mine), motivo(c, es),
        ])
    paths["lavori"] = out / "lavori_straordinari.csv"
    _write(paths["lavori"], ["lavoro", "volte_in_chat", "volte_fatto_confermato", "storico_date", "ultima_volta",
                             "giorni_tra_volte_storico", "mediana_giorni_storico", "frequenza_giorni", "frequenza",
                             "base", "peso", "prossima_data", "giorni_alla_prossima", "in_ritardo",
                             f"volte_programmate_fino_al_{end:%d_%m_%Y}", "motivazione"], rows)

    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ics = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//cleany//extraordinary schedule//EN", "CALSCALE:GREGORIAN",
           "X-WR-CALNAME:Extraordinary cleaning"]
    for i in items:
        ics += ["BEGIN:VEVENT", f"UID:cleany-sched-{i.key}-{i.date.isoformat()}@cleany", f"DTSTAMP:{now}",
                f"DTSTART;VALUE=DATE:{i.date:%Y%m%d}", f"DTEND;VALUE=DATE:{i.date + timedelta(days=1):%Y%m%d}",
                _fold("SUMMARY:" + _ics_escape("★ " + it(i.key, i.label))),
                _fold("DESCRIPTION:" + _ics_escape(f"Every {i.cadence_days} days. " + "; ".join(i.notes))), "END:VEVENT"]
    ics.append("END:VCALENDAR")
    paths["schedule_ics"].write_text("\r\n".join(ics) + "\r\n", encoding="utf-8")
    return paths


def write_supplies(ex: Extraction, out: Path) -> dict[str, Path]:
    d = lambda x: x.strftime("%d/%m/%Y") if x else ""  # noqa: E731
    paths = {"scorte": out / "scorte.csv", "scorte_eventi": out / "scorte_eventi.csv"}
    _write(paths["scorte"], ["prodotto", "messaggi", "esaurimenti", "giorni_tra_esaurimenti", "mediana_giorni",
                             "primo_esaurimento", "ultimo_esaurimento", "ultimo_rifornimento", "rifornito_da",
                             "acquisti_collaboratrice", "acquisti_famiglia", "stato", "prossimo_esaurimento_stimato",
                             "scorta_consigliata", "note"],
           ([s.product, s.messages, s.run_outs, " ".join(map(str, s.intervals)), s.median_interval,
             d(s.first_run_out), d(s.last_run_out), d(s.last_purchase), s.last_purchase_by or "",
             s.bought_by_cleaner, s.bought_by_household, s.status, d(s.next_run_out), s.recommended_stock,
             " | ".join(s.notes)] for s in ex.supplies))
    _write(paths["scorte_eventi"], ["data", "prodotto", "autore", "tipo", "testo"],
           ([m.message.timestamp.strftime("%d/%m/%Y %H:%M"), m.product, m.author, m.kind, " ".join(m.text.split())]
            for m in sorted(ex.supply_mentions, key=lambda m: m.message.timestamp)))
    return paths


def write_all(ex: Extraction, outdir: str | Path, schedule_from=None, schedule_until=None) -> dict[str, Path]:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "visits": out / "visits.csv", "tasks": out / "tasks.csv", "ledger": out / "ledger.csv",
        "shopping": out / "shopping.csv", "manual": out / "house_manual.csv", "manual_md": out / "house_manual.md",
        "calendar_html": out / "calendar.html", "calendar_ics": out / "calendar.ics",
    }
    write_visits(ex, paths["visits"])
    write_tasks(ex, paths["tasks"])
    write_ledger(ex, paths["ledger"])
    write_shopping(ex, paths["shopping"])
    write_manual(ex, paths["manual"], paths["manual_md"])
    write_extraordinary(ex, out)
    paths["extraordinary"] = out / "extraordinary_tasks.csv"
    paths["extraordinary_summary"] = out / "extraordinary_summary.csv"
    paths["extraordinary_mentions"] = out / "extraordinary_mentions.csv"
    paths |= write_supplies(ex, out)
    if schedule_from and schedule_until:
        paths |= write_schedule(ex, out, schedule_from, schedule_until)
    paths["calendar_html"].write_text(render_html(ex), encoding="utf-8")
    paths["calendar_ics"].write_text(render_ics(ex), encoding="utf-8")
    return paths
