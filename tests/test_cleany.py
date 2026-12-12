from datetime import date

import pytest

from cleany import Config, extract_chat, parse_text
from cleany.ledger import parse_report
from cleany.manual import split_instructions
from cleany.shopping import extract_items
from cleany.textutil import weekday_targets
from cleany.visits import is_arrival, planned_dates

CHAT = """\
[01/09/25, 06:00:00] Casa Test: ‎I messaggi e le chiamate sono crittografati end-to-end.
[01/09/25, 13:00:00] Pulizie: Da adesso chiedo 12€/h
[01/09/25, 18:00:00] Mamma: Domani per favore cambia le lenzuola del nostro letto
[01/09/25, 18:01:00] Pulizie: Ok
[02/09/25, 12:30:00] Pulizie: Tra poco arrivo
‎[02/09/25, 13:00:00] Pulizie: Buttare? ‎immagine omessa
[02/09/25, 13:01:00] Mamma: Si
[02/09/25, 16:00:00] Pulizie: Sono 36
[03/09/25, 21:00:00] Papa: Ciao domani passa da unes e prendi 2 finocchi e una verza.
Le verza va sbollentata 10 minuti
[03/09/25, 21:05:00] Pulizie: Ok
[04/09/25, 12:30:00] Pulizie: Tra poco arrivo
[04/09/25, 16:00:00] Pulizie: Al Unes -6
Sono 78, pagato 100, rimane 22 in più
[04/09/25, 16:02:00] Pulizie: Ho pulito i caloriferi <Questo messaggio è stato modificato>
[05/09/25, 12:30:00] Pulizie: Tra poco arrivo
[08/09/25, 11:00:00] Pulizie: Rimane 0
[08/09/25, 12:30:00] Pulizie: Tra poco arrivo
[08/09/25, 16:00:00] Pulizie: Rimane da dare 36
"""


@pytest.fixture(scope="module")
def ex():
    chat = parse_text(CHAT, title="Casa Test")
    return extract_chat(chat, Config(initial_rate=10))


def test_parser_multiline_media_edit():
    chat = parse_text(CHAT, title="Casa Test")
    assert chat.messages[0].system
    photo = [m for m in chat.messages if m.media == "image"][0]
    assert photo.text == "Buttare?"
    multi = [m for m in chat.messages if "sbollentata" in m.text][0]
    assert "\n" in multi.text and multi.author == "Papa"
    assert any(m.edited and m.text == "Ho pulito i caloriferi" for m in chat.messages)


def test_cleaner_detection(ex):
    assert ex.cleaner == "Pulizie"
    assert set(ex.household) == {"Mamma", "Papa"}


def test_visits_and_hours(ex):
    by = {v.date: v for v in ex.visits}
    assert sorted(by) == [date(2025, 9, d) for d in (2, 4, 5, 8)]
    assert by[date(2025, 9, 2)].hours is None          # opening balance: unknown
    v4 = by[date(2025, 9, 4)]
    # -36 -> pre-payment -78 with 6€ shopping => labour 36€ at 12€/h
    assert (v4.labor_eur, v4.hours, v4.shopping_eur, v4.paid_eur, v4.balance_after) == (36, 3, 6, 100, 22)
    # the 08/09 11:00 report is posted before arrival -> belongs to 05/09
    assert by[date(2025, 9, 5)].hours == pytest.approx(22 / 12, abs=0.01)
    assert by[date(2025, 9, 8)].hours == 3


def test_tasks_assignment(ex):
    by = {v.date: v for v in ex.visits}
    t2 = [t.text for t in by[date(2025, 9, 2)].tasks]
    assert any("lenzuola" in t for t in t2)
    assert any(t.startswith("Buttare") for t in t2)
    req = [t for t in by[date(2025, 9, 4)].tasks if t.role == "household"][0]
    assert "shopping" in req.categories and req.status in ("acknowledged", "done (reported)")
    done = [t for t in by[date(2025, 9, 4)].tasks if t.kind == "cleaner_done"]
    assert done and "radiators" in done[0].categories


def test_shopping(ex):
    items = {(i.item, i.quantity) for i in ex.shopping if i.visit_date == date(2025, 9, 4)}
    assert ("finocchi", 2) in items and ("verza", 1) in items


def test_parse_report_variants():
    stores = Config().stores
    r = parse_report("Rimane-361", stores)
    assert r.balance == 361 and r.notes
    r = parse_report("Al Unes -5\nSono 11, pagato 200, rimane 159", stores)
    assert r.shopping == 5 and r.pre_payment_balance == -11 and r.balance == 159
    assert "does not add up" in r.notes[0]
    r = parse_report("Ho perso lo scontrino ma sono 6€ più meno , ho preso anche detersivo, sono 94", stores)
    assert r.shopping == 6 and r.balance == -94
    r = parse_report("Giovedì mi sono dimenticata di contare anche Unes , sono più meno 7€", stores)
    assert r.balance is None and r.shopping == 7
    assert parse_report("Oggi ho fatto 4h\nSono 97", stores).reported_hours == 4
    assert parse_report("Ok grazie", stores) is None


def test_text_helpers():
    assert is_arrival("Tra poco arrivo") and is_arrival("Più meno 14.00")
    assert not is_arrival("Ciao, vengo martedì, giovedì e venerdì")
    sun = date(2025, 9, 21)  # Sunday
    assert planned_dates("Ciao , vengo domani , giovedì e venerdì", sun) == [date(2025, 9, 22), date(2025, 9, 25), date(2025, 9, 26)]
    assert planned_dates("Vengo giovedì non domani", sun) == [date(2025, 9, 25)]
    assert weekday_targets("Giovedì cambia le lenzuola", sun) == [date(2025, 9, 25)]
    assert extract_items("3 mazzi di cime di rapa e un iceberg", Config()) == [
        ("insalata iceberg", 1, ""), ("cime di rapa", 3, "mazzi")]
    assert split_instructions("Ciao Valeria. Per favore domani: - fare brodino - lavare iceberg") == [
        "Fare brodino", "Lavare iceberg"]


def test_extraordinary():
    from cleany.extraordinary import build_episodes, find_mentions, summarize
    text = """\
[02/03/26, 18:00:00] Mamma: Domani per favore pulisci i caloriferi e i davanzali
[03/03/26, 12:30:00] Pulizie: Tra poco arrivo
[03/03/26, 16:00:00] Pulizie: Ho pulito i caloriferi, mi è rimasto per la settimana prossima i davanzali
[03/03/26, 16:01:00] Pulizie: Sono 36
[03/03/26, 18:00:00] Mamma: C'è una lattuga da lavare in frigo
[05/05/26, 12:30:00] Pulizie: Tra poco arrivo
[05/05/26, 16:00:00] Pulizie: Oggi ho pulito i caloriferi
[05/05/26, 16:01:00] Pulizie: Sono 72
"""
    ex = extract_chat(parse_text(text, title="T"), Config(initial_rate=12))
    kinds = {(m.type_key, m.kind) for m in ex.extra_mentions if m.role == "cleaner"}
    assert ("radiators", "done") in kinds and ("window_sills", "partial/deferred") in kinds
    assert not any(m.type_key == "fridge" for m in ex.extra_mentions)       # lettuce in the fridge is not a clean-out
    rad = [s for s in ex.extra_summary if s.key == "radiators"][0]
    assert (rad.episodes, rad.done, rad.intervals) == (2, 2, [63])
    sills = [e for e in ex.extra_episodes if e.type_key == "window_sills"][0]
    assert sills.status.startswith("partially")


def test_schedule():
    from cleany.schedule import Cadence, absence_windows, build_schedule
    cads = [Cadence("a", "A", 30, "x", None, False, date(2026, 10, 1), ""),
            Cadence("s", "Screens", 60, "x", (4, 5, 6, 7, 8, 9), False, date(2026, 7, 1), ""),
            Cadence("o", "On demand", None, "x", None, True, None, "")]
    gaps = absence_windows([date(2026, 7, 30), date(2026, 8, 25), date(2026, 12, 22), date(2027, 1, 7)])
    items = build_schedule(cads, date(2026, 11, 25), date(2027, 12, 31), [1, 3, 4], gaps, max_per_visit=1)
    assert all(i.date.weekday() in (1, 3, 4) for i in items)
    assert not any(i.key == "o" for i in items)
    assert all(i.date.month in (4, 5, 6, 7, 8, 9) for i in items if i.key == "s")
    assert not any(date(2026, 12, 23) <= i.date <= date(2027, 1, 6) for i in items)
    assert not any(date(2027, 7, 31) <= i.date <= date(2027, 8, 24) for i in items)
    assert items[0].key == "a" and items[0].overdue_at_start and items[0].date == date(2026, 11, 26)
    assert len({i.date for i in items}) == len(items)        # max 1 per visit


def test_policy_task_without_history():
    from cleany.schedule import Policy, cadences
    cads = cadences([], {"washing_machine_filter": Policy(days=90)})
    assert [(c.key, c.days, c.last_done) for c in cads] == [("washing_machine_filter", 90, None)]


def test_supplies():
    from cleany.supplies import build_supplies, find_supply_mentions
    text = """\
[01/03/26, 17:00:00] Pulizie: Serve da comprare i guanti e il Viakal
[03/03/26, 16:00:00] Pulizie: Al Unes 5, ho preso anche i guanti
[10/03/26, 16:00:00] Pulizie: Serve da portare su acido citrico
[11/03/26, 16:00:00] Pulizie: Lo swiffer da portare in cantina ?
[05/05/26, 16:00:00] Pulizie: Serve da comprare i guanti
[06/05/26, 09:00:00] Mamma: Ho comprato i guanti
"""
    chat = parse_text(text, title="T")
    ms = find_supply_mentions(chat.messages, "Pulizie", Config())
    kinds = {(m.product, m.kind) for m in ms}
    assert ("Guanti", "esaurito") in kinds and ("Guanti", "comprato") in kinds
    assert ("Acido citrico", "da_portare") in kinds and ("Swiffer", "da_portare") not in kinds
    _, summ = build_supplies(ms, date(2026, 6, 1))
    g = next(s for s in summ if s.product == "Guanti")
    assert (g.run_outs, g.intervals, g.bought_by_cleaner, g.bought_by_household) == (2, [65], 1, 1)
    assert g.status.startswith("ok")
    v = next(s for s in summ if s.product == "Viakal")
    assert v.status.startswith("da verificare")


def test_gcal_publish_is_idempotent(tmp_path):
    from cleany.gcal import GoogleCalendar, events_from_schedule_csv, publish
    sched = tmp_path / "schedule.csv"
    sched.write_text("date,weekday,task,task_it,weight\n"
                     "2026-12-01,Tue,Rugs,Tappeti,1.0\n"
                     "2027-01-05,Tue,Doors,Porte,1.0\n2027-01-05,Tue,Bins,Pattumiere,0.5\n"
                     "2027-01-07,Thu,Oven,Forno,1.0\n", encoding="utf-8")
    evs = events_from_schedule_csv(sched, date(2027, 1, 1))
    assert [e.date for e in evs] == [date(2027, 1, 5), date(2027, 1, 7)]
    assert evs[0].summary.endswith("2 lavori") and "• Pattumiere (breve)" in evs[0].description
    assert evs[0].event_id == "cl20270105"

    class R:
        def __init__(self, code, data=None):
            self.status_code, self._d, self.text = code, data or {}, ""
        def json(self):
            return self._d
        def raise_for_status(self):
            assert self.status_code < 400, self.status_code

    class FakeSession:
        def __init__(self):
            self.cals, self.events, self.acl = {}, {}, []
        def request(self, method, url, params=None, json=None):
            if url.endswith("/users/me/calendarList"):
                return R(200, {"items": [{"id": k, "summary": v} for k, v in self.cals.items()]})
            if method == "POST" and url.endswith("/calendars"):
                self.cals["cal1"] = json["summary"]
                return R(200, {"id": "cal1"})
            if url.endswith("/acl"):
                self.acl.append(json["scope"]["value"])
                return R(200, {"id": "user:" + json["scope"]["value"]})
            eid = url.rsplit("/", 1)[-1]
            if method == "GET":
                return R(200, self.events[eid]) if eid in self.events else R(404)
            if method in ("POST", "PUT"):
                self.events[json["id"]] = json
                return R(200, json)
            raise AssertionError((method, url))

    fs = FakeSession()
    cal = GoogleCalendar(fs, pause=0)
    out = publish(cal, "Pulizie", ["a@x.it", "b@x.it", "c@x.it"], evs, log=lambda *_: None)
    assert out["created"] == 2 and fs.acl == ["a@x.it", "b@x.it", "c@x.it"]
    out = publish(cal, "Pulizie", [], evs, log=lambda *_: None)
    assert (out["calendar_id"], out["created"], out["unchanged"]) == ("cal1", 0, 2)
