"""Cleaning supplies: what runs out, how often, who buys it, and when it will run out next.

Every message naming a supply is classified:
    esaurito    - "serve da comprare", "è finito", "quasi finito", "manca", "non c'è più", "non ho trovato"
    da_portare  - "serve da portare su" (in stock in the cellar, needs bringing up)
    comprato    - "ho preso anche ...", "ho comprato ...", "avete preso ..." (with who bought it)
    previsto    - "prenderò ..." (purchase announced)
    altro       - any other mention
Running-out mentions within ``gap_days`` of each other form one *esaurimento* (run-out event).
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from .config import Config
from .parser import Message
from .textutil import norm

# canonical Italian name -> regex
DEFAULT_SUPPLIES: tuple[tuple[str, str], ...] = (
    ("Acido citrico", r"acido citrico"),
    ("Viakal", r"viakal"),
    ("Guanti", r"\bguanti\b"),
    ("Detersivo pavimenti", r"detersivo per (?:i )?paviment\w*|(?:detersivo )?(?:per )?(?:i )?pavimenti(?= e per la lavatrice)"),
    ("Detersivo lavatrice", r"detersivo (?:per |della )?(?:la )?lavatric\w*|(?:pavimenti )?e per la lavatrice"),
    ("Sacchetti plastica", r"sacchett\w* (?:per |della )?(?:la )?plastica"),
    ("Swiffer", r"swiffer"),
    ("Sgrassatore", r"sgrassator\w*"),
    ("Ammorbidente", r"ammorbident\w*"),
    ("Candeggina", r"candeggin\w*"),
    ("Sale lavastoviglie", r"sale (?:per |della )?(?:la )?lavastovigli\w*"),
    ("Pastiglie lavastoviglie", r"pastigli\w*|detersivo (?:per |della )?(?:la )?lavastovigli\w*"),
    ("Spugne", r"spugn\w*"),
    ("Panni / stracci", r"\bpann[oi] (?:nuov|in microfibra|per pulire)\w*"),
    ("Secchio e mocio", r"\bsecchio\b|\bmocio\b|\bmoccio\b|bastone (?:del |della )?(?:moccio|mocio|scopa)"),
)

_EMPTY = re.compile(r"serve da compr|\bè finit|sono finit|\bfinit[oaie]\b|quasi finit|\bmanca|mancano|non c'è più|"
                    r"non ho trovato|devo andare a comprare|si è rott|è rott|serve da compare|da comprare")
_BRING = re.compile(r"portare su|da portare(?! in cantina| giù)")
_BOUGHT = re.compile(r"\bho pres+o\b|\bho comprat|\bli ho pres|\bl'ho pres|\babbiamo pres|\bavete pres|\bho preso anche|"
                     r"\bcomprat[oi]\b|\bordinat[oi]\b|\bl'ho ordinat|\btrovi [^.]{0,40}in cucina|ho portato su|l'ho portat")
_PLANNED = re.compile(r"\bprenderò\b|\blo compro\b|\bli compro\b|\bcompro da\b|vado al \w+ a prendere")
_PREF = re.compile(r"non è così forte|quello normale|preferisc|meglio quell|non funziona")


@dataclass
class SupplyMention:
    product: str
    message: Message
    author: str
    role: str
    kind: str
    text: str


@dataclass
class RunOut:
    product: str
    date: date
    mentions: list[SupplyMention] = field(default_factory=list)
    resolved_by: str | None = None      # who bought / brought it, if seen in the chat
    resolved_on: date | None = None


@dataclass
class SupplySummary:
    product: str
    messages: int
    run_outs: int
    intervals: list[int]
    first_run_out: date | None
    last_run_out: date | None
    last_purchase: date | None
    last_purchase_by: str | None
    bought_by_cleaner: int
    bought_by_household: int
    status: str
    next_run_out: date | None
    recommended_stock: str
    notes: list[str]

    @property
    def median_interval(self):
        return statistics.median(self.intervals) if self.intervals else None


def _kind(clause: str) -> str:
    if _BOUGHT.search(clause):
        return "comprato"
    if _BRING.search(clause) and not re.search(r"serve da compr", clause):
        return "da_portare"
    if _EMPTY.search(clause):
        return "esaurito"
    if _PLANNED.search(clause):
        return "previsto"
    return "altro"


def find_supply_mentions(messages: list[Message], cleaner: str, config: Config,
                         supplies: tuple[tuple[str, str], ...] = DEFAULT_SUPPLIES) -> list[SupplyMention]:
    out = []

    def who(msg: Message) -> str:
        return f"collaboratrice ({config.name(msg.author)})" if msg.author == cleaner else f"famiglia ({config.name(msg.author)})"

    for m in messages:
        if m.system or not m.has_text:
            continue
        t = norm(m.text)
        role = "cleaner" if m.author == cleaner else "household"
        seen: set[str] = set()
        # walk clauses so "ho preso anche i guanti" vs "serve da comprare viakal" get the right verb;
        # a clause without its own verb inherits the previous clause's.
        state = "altro"
        for clause in re.split(r"[,;.\n(]| ma | perché ", t):
            k = _kind(clause)
            if k != "altro":
                state = k
            for name, pat in supplies:
                if name not in seen and re.search(pat, clause):
                    seen.add(name)
                    out.append(SupplyMention(name, m, who(m), role, state if k == "altro" else k, m.text))
        # product named across clause boundaries (rare): fall back to whole text
        for name, pat in supplies:
            if name not in seen and re.search(pat, t):
                out.append(SupplyMention(name, m, who(m), role, _kind(t), m.text))
    return out


def build_supplies(mentions: list[SupplyMention], end: date, gap_days: int = 14) -> tuple[list[RunOut], list[SupplySummary]]:
    runouts: list[RunOut] = []
    summaries: list[SupplySummary] = []
    for product in dict.fromkeys(m.product for m in mentions):
        ms = sorted((m for m in mentions if m.product == product), key=lambda m: m.message.timestamp)
        evs: list[RunOut] = []
        for m in ms:
            d = m.message.date
            if m.kind in ("esaurito", "da_portare"):
                if evs and (d - evs[-1].mentions[-1].message.date).days <= gap_days and evs[-1].resolved_on is None:
                    evs[-1].mentions.append(m)
                else:
                    evs.append(RunOut(product, d, [m]))
            elif m.kind == "comprato":
                target = evs[-1] if evs and evs[-1].resolved_on is None else None
                if target:
                    target.mentions.append(m)
                    target.resolved_by, target.resolved_on = m.author, d
        runouts += evs

        ivs = [(b.date - a.date).days for a, b in zip(evs, evs[1:])]
        buys = [m for m in ms if m.kind == "comprato"]
        med = statistics.median(ivs) if ivs else None
        last = evs[-1] if evs else None
        if last is None:
            status = "nessun esaurimento segnalato"
        elif last.resolved_on:
            status = f"ok: rifornito da {last.resolved_by} il {last.resolved_on:%d/%m/%Y}"
        elif any(_PLANNED.search(norm(m.text)) and m.message.date >= last.date for m in ms):
            status = "acquisto annunciato, non confermato in chat"
        elif last.mentions[0].kind == "da_portare":
            status = "da portare su dalla cantina (non confermato)"
        else:
            status = "da verificare: nessun acquisto confermato in chat"
        nxt = last.date + timedelta(days=round(med)) if last and med else None
        if nxt and nxt < end and last.resolved_on:
            status += "; data stimata di esaurimento già passata senza nuove segnalazioni"
        notes = list(dict.fromkeys(" ".join(m.text.split()) for m in ms if _PREF.search(norm(m.text))))
        if med is None:
            stock = "1 di riserva"
        elif med <= 45:
            stock = "2–3 di riserva"
        elif med <= 90:
            stock = "2 di riserva"
        else:
            stock = "1 di riserva"
        summaries.append(SupplySummary(
            product, len(ms), len(evs), ivs, evs[0].date if evs else None, last.date if last else None,
            buys[-1].message.date if buys else None, buys[-1].author if buys else None,
            sum(1 for b in buys if b.role == "cleaner"), sum(1 for b in buys if b.role == "household"),
            status, nxt, stock, notes))
    summaries.sort(key=lambda s: (-s.run_outs, -s.messages, s.product))
    runouts.sort(key=lambda r: (r.date, r.product))
    return runouts, summaries
