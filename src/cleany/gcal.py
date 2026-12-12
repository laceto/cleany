"""Publish the extraordinary-task schedule to a shared Google Calendar.

* creates (or reuses) a secondary calendar, e.g. "Pulizie straordinarie";
* shares it with a list of e-mail addresses (ACL, default role ``writer``);
* adds one all-day event per visit day that has extraordinary jobs, listing them.

Event ids are derived from the date, so running it again updates events instead of duplicating them.

Authentication: Google Calendar *writes* need OAuth or a service account. A plain API key only reads
public data. Use either
  * an OAuth client file (``client_secret*.json``, "Desktop app"): the calendar belongs to the person who
    signs in, or
  * a service-account key (``"type": "service_account"``): the calendar belongs to the service account
    and is shared with the e-mails.
Install the optional dependencies with ``pip install -e ".[gcal]"``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

API = "https://www.googleapis.com/calendar/v3"
SCOPES = ["https://www.googleapis.com/auth/calendar"]
_PESO = {1.0: "lungo", 0.5: "breve", 0.25: "impostazione"}


@dataclass
class CalendarEvent:
    date: date
    summary: str
    description: str
    tasks: list[str] = field(default_factory=list)

    @property
    def event_id(self) -> str:
        # Google event ids: base32hex characters (0-9, a-v), 5-1024 long.
        return f"cl{self.date:%Y%m%d}"

    @property
    def content_hash(self) -> str:
        return hashlib.sha1((self.summary + self.description).encode()).hexdigest()[:12]

    def body(self, reminder_minutes: int | None, tz: str) -> dict:
        b = {
            "id": self.event_id,
            "summary": self.summary,
            "description": self.description,
            "start": {"date": self.date.isoformat()},
            "end": {"date": (self.date + timedelta(days=1)).isoformat()},
            "transparency": "transparent",          # does not block time
            "extendedProperties": {"private": {"cleany": "1", "hash": self.content_hash}},
        }
        if reminder_minutes is not None:
            b["reminders"] = {"useDefault": False, "overrides": [{"method": "popup", "minutes": reminder_minutes}]}
        return b


def events_from_schedule_csv(path: str | Path, start: date, end: date | None = None) -> list[CalendarEvent]:
    """Group ``schedule.csv`` rows (written by ``cleany``) into one event per day."""
    days: dict[date, list[dict]] = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            d = date.fromisoformat(r["date"])
            if d >= start and (end is None or d <= end):
                days.setdefault(d, []).append(r)
    out = []
    for d in sorted(days):
        rows = days[d]
        names = [r.get("task_it") or r["task"] for r in rows]
        lines = []
        for r, n in zip(rows, names):
            w = _PESO.get(float(r.get("weight") or 1), "")
            lines.append(f"• {n}" + (f" ({w})" if w else ""))
        n = len(rows)
        summary = "★ Pulizie straordinarie: " + (names[0] if n == 1 else f"{n} lavori")
        desc = "\n".join(lines) + "\n\nGenerato da cleany dal programma dei lavori straordinari."
        out.append(CalendarEvent(d, summary, desc, names))
    return out


class GoogleCalendar:
    """Minimal Calendar v3 client over any ``requests``-like session (``AuthorizedSession``)."""

    def __init__(self, session, pause: float = 0.05):
        self.s = session
        self.pause = pause

    def _req(self, method: str, url: str, **kw):
        for attempt in range(5):
            r = self.s.request(method, url, **kw)
            rate_limited = r.status_code == 403 and "rateLimit" in (r.text or "")
            if rate_limited or r.status_code in (429, 500, 503):
                time.sleep(2 ** attempt)
                continue
            return r
        return r

    def find_calendar(self, summary: str) -> str | None:
        token = None
        while True:
            params = {"minAccessRole": "owner", **({"pageToken": token} if token else {})}
            r = self._req("GET", f"{API}/users/me/calendarList", params=params)
            r.raise_for_status()
            data = r.json()
            for c in data.get("items", []):
                if c.get("summary") == summary:
                    return c["id"]
            token = data.get("nextPageToken")
            if not token:
                return None

    def create_calendar(self, summary: str, tz: str, description: str = "") -> str:
        r = self._req("POST", f"{API}/calendars", json={"summary": summary, "timeZone": tz, "description": description})
        r.raise_for_status()
        return r.json()["id"]

    def share(self, cal_id: str, email: str, role: str = "writer", notify: bool = True) -> str:
        body = {"role": role, "scope": {"type": "user", "value": email}}
        r = self._req("POST", f"{API}/calendars/{quote(cal_id)}/acl",
                      params={"sendNotifications": str(notify).lower()}, json=body)
        r.raise_for_status()
        return r.json().get("id", "")

    def upsert_event(self, cal_id: str, body: dict) -> str:
        """Insert, or update when an event with the same id exists. Returns 'created' / 'updated' / 'unchanged'."""
        base = f"{API}/calendars/{quote(cal_id)}/events"
        g = self._req("GET", f"{base}/{body['id']}")
        if g.status_code == 200:
            cur = g.json()
            same = (cur.get("status") != "cancelled" and
                    cur.get("extendedProperties", {}).get("private", {}).get("hash") ==
                    body["extendedProperties"]["private"]["hash"])
            if same:
                return "unchanged"
            r = self._req("PUT", f"{base}/{body['id']}", json={**body, "status": "confirmed"})
            r.raise_for_status()
            return "updated"
        r = self._req("POST", base, json=body)
        if r.status_code == 409:      # id exists but was deleted earlier: revive it
            r = self._req("PUT", f"{base}/{body['id']}", json={**body, "status": "confirmed"})
            r.raise_for_status()
            return "updated"
        r.raise_for_status()
        time.sleep(self.pause)
        return "created"


def authorized_session(credentials: str | Path, token_cache: str | Path = "token.json"):
    """Return a ``google.auth`` AuthorizedSession from a service-account key or an OAuth client file."""
    try:
        from google.auth.transport.requests import AuthorizedSession, Request
    except ImportError as e:  # pragma: no cover
        raise SystemExit('Install the Google libraries first: pip install -e ".[gcal]"') from e
    info = json.loads(Path(credentials).read_text())
    if info.get("type") == "service_account":
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        return AuthorizedSession(creds)
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    tok = Path(token_cache)
    creds = Credentials.from_authorized_user_file(str(tok), SCOPES) if tok.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        flow = InstalledAppFlow.from_client_config(info, SCOPES)
        creds = flow.run_local_server(port=0, open_browser=True)
        tok.write_text(creds.to_json())
    return AuthorizedSession(creds)


def publish(cal: GoogleCalendar, name: str, emails: list[str], events: list[CalendarEvent], *, tz: str = "Europe/Rome",
            role: str = "writer", reminder_minutes: int | None = 360, notify: bool = True, log=print) -> dict:
    cal_id = cal.find_calendar(name)
    if cal_id:
        log(f"Calendario esistente: {name} ({cal_id})")
    else:
        cal_id = cal.create_calendar(name, tz, "Lavori straordinari di pulizia — generato da cleany")
        log(f"Creato calendario: {name} ({cal_id})")
    for e in emails:
        cal.share(cal_id, e, role, notify)
        log(f"Condiviso con {e} ({role})")
    stats = {"created": 0, "updated": 0, "unchanged": 0}
    for i, ev in enumerate(events, 1):
        stats[cal.upsert_event(cal_id, ev.body(reminder_minutes, tz))] += 1
        if i % 25 == 0:
            log(f"  {i}/{len(events)} eventi…")
    log(f"Eventi: {stats['created']} creati, {stats['updated']} aggiornati, {stats['unchanged']} invariati")
    return {"calendar_id": cal_id, **stats}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cleany-gcal", description="Pubblica il programma su un Google Calendar condiviso.")
    p.add_argument("--schedule", default="output/schedule.csv", help="schedule.csv generato da cleany")
    p.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2027, 1, 1))
    p.add_argument("--until", type=date.fromisoformat)
    p.add_argument("--email", action="append", default=[], required=True, help="indirizzo da invitare (ripetibile)")
    p.add_argument("--name", default="Pulizie straordinarie", help="nome del calendario")
    p.add_argument("--role", default="writer", choices=["reader", "writer", "owner"])
    p.add_argument("--tz", default="Europe/Rome")
    p.add_argument("--reminder-minutes", type=int, default=360,
                   help="promemoria popup in minuti prima della mezzanotte del giorno (360 = 18:00 del giorno prima); -1 = nessuno")
    p.add_argument("--no-notify", action="store_true", help="non inviare l'e-mail di condivisione")
    p.add_argument("--credentials", help="JSON del client OAuth o della service account")
    p.add_argument("--token", default="token.json", help="cache del token OAuth")
    p.add_argument("--dry-run", action="store_true", help="mostra cosa verrebbe fatto, senza contattare Google")
    a = p.parse_args(argv)

    events = events_from_schedule_csv(a.schedule, a.start, a.until)
    rem = None if a.reminder_minutes < 0 else a.reminder_minutes
    if a.dry_run:
        plan = {"calendar": a.name, "time_zone": a.tz, "share_with": a.email, "role": a.role, "events": len(events),
                "first": events[0].date.isoformat() if events else None,
                "last": events[-1].date.isoformat() if events else None,
                "sample": [ev.body(rem, a.tz) for ev in events[:3]]}
        json.dump(plan, sys.stdout, ensure_ascii=False, indent=2)
        print()
        return 0
    if not a.credentials:
        p.error("--credentials è obbligatorio (OAuth client o service account); una API key non basta per scrivere")
    cal = GoogleCalendar(authorized_session(a.credentials, a.token))
    publish(cal, a.name, a.email, events, tz=a.tz, role=a.role, reminder_minutes=rem, notify=not a.no_notify)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
