"""Example text threads from the demo run: what patients actually received and how the replies went.

One thread per kind of message (a cleaning due, treatment follow-up, lab work ready, a new patient not back yet,
someone gone 18 months, a balance, a confirmation, a review request), picked from the run itself: the first
patient of each kind who replied, preferring one who booked, and one thread in Spanish when there is one. Nothing
is written for the page: every line is a message the product sent or a reply the simulated patient gave. Demo
only: the patients are simulated, and the page shows no names (the product keeps none).
"""

from __future__ import annotations

from datetime import date, timedelta
from html import escape
from typing import Any

from sqlalchemy import Connection, text

from sadhana.reports.html import CSS

Row = dict[str, Any]

KINDS: tuple[tuple[str, str], ...] = (
    ("recall", "A cleaning due"),
    ("treatment", "Treatment the dentist diagnosed"),
    ("lab_ready", "Lab work ready to be placed"),
    ("new_return", "A new patient who has not come back"),
    ("win_back", "A patient gone 18 months or more"),
    ("balance", "A balance on the account"),
    ("confirm", "Confirming a visit likely to be missed"),
)
MAX_LINES = 8


def _pick(conn: Connection, purpose: str) -> tuple[str, str, date] | None:
    """One example: a text for this purpose that the patient answered before any other text came, a booking first.
    Returns (contact, message, day sent)."""
    row = conn.execute(
        text(
            "SELECT m.contact_id, m.message_id, m.sent_on FROM messages m "
            "JOIN outreach_targets t ON t.target_id = m.target_id "
            "JOIN inbound_messages i ON i.contact_id = m.contact_id AND i.received_on >= m.sent_on "
            "AND i.received_on <= m.sent_on + 7 AND i.action = 'reply' "
            "WHERE t.purpose = :p AND m.kind = 'outreach' AND m.channel = 'sms' AND NOT EXISTS (SELECT 1 FROM messages "
            "n WHERE n.contact_id = m.contact_id AND n.kind NOT IN ('reply') AND n.message_id <> m.message_id "
            "AND n.sent_on >= m.sent_on AND n.sent_on <= i.received_on) "
            "ORDER BY (i.intent = 'choose') DESC, (i.intent = 'accept') DESC, m.sent_on, m.message_id LIMIT 1"
        ),
        {"p": purpose},
    ).first()
    return (row[0], row[1], row[2]) if row else None


def _thread(conn: Connection, contact: str, message_id: str, on: date) -> list[Row]:
    """The example text, then the conversation it started: each patient reply followed by the office's answer to
    it, until the next text about something else (or a week)."""
    first = conn.execute(text("SELECT body FROM messages WHERE message_id = :m"), {"m": message_id}).scalar()
    nxt = conn.execute(
        text(
            "SELECT min(sent_on) FROM messages WHERE contact_id = :c AND kind <> 'reply' AND message_id <> :m "
            "AND sent_on > :d AND channel = 'sms'"
        ),
        {"c": contact, "m": message_id, "d": on},
    ).scalar()
    end = min(nxt, on + timedelta(days=7)) if nxt else on + timedelta(days=7)
    window = {"c": contact, "s": on, "e": end}
    replies = conn.execute(
        text(
            "SELECT sent_on, body FROM messages WHERE contact_id = :c AND kind = 'reply' AND channel = 'sms' "
            "AND sent_on >= :s AND sent_on < :e ORDER BY sent_on, sent_at, message_id"
        ),
        window,
    ).all()
    inbound = conn.execute(
        text(
            "SELECT received_on, body FROM inbound_messages WHERE contact_id = :c AND channel = 'sms' "
            "AND received_on >= :s AND received_on < :e ORDER BY id"
        ),
        window,
    ).all()
    out: list[Row] = [{"on": on, "who": "office", "body": first}]
    answers = list(replies)
    for got_on, body in inbound:
        out.append({"on": got_on, "who": "patient", "body": body})
        if answers and answers[0][0] <= got_on:  # the office's answer to this reply
            a_on, a_body = answers.pop(0)
            out.append({"on": got_on, "who": "office", "body": a_body})
    out += [{"on": a_on, "who": "office", "body": a_body} for a_on, a_body in answers]
    return out[:MAX_LINES]


def examples(conn: Connection) -> list[Row]:
    """One thread per kind of message, plus one in Spanish and a review request, from the run itself."""
    chosen: set[str] = set()
    found: list[tuple[str, tuple[str, str, date]]] = []
    for purpose, title in KINDS:
        pick = _pick(conn, purpose)
        if not pick or pick[0] in chosen:
            continue
        chosen.add(pick[0])
        found.append((title, pick))
    spanish = conn.execute(
        text(
            "SELECT m.contact_id, m.message_id, m.sent_on FROM messages m JOIN inbound_messages i "
            "ON i.contact_id = m.contact_id AND i.received_on >= m.sent_on AND i.received_on <= m.sent_on + 7 "
            "AND i.action = 'reply' WHERE m.kind = 'outreach' AND m.channel = 'sms' AND m.language = 'Spanish' "
            "ORDER BY (i.intent = 'choose') DESC, m.sent_on, m.message_id LIMIT 1"
        )
    ).first()
    if spanish and spanish[0] not in chosen:
        chosen.add(spanish[0])
        found.append(("In the patient's language", (spanish[0], spanish[1], spanish[2])))
    review = conn.execute(
        text(
            "SELECT contact_id, message_id, sent_on FROM messages WHERE kind = 'review' AND channel = 'sms' "
            "ORDER BY (body LIKE '%mention your name%') DESC, sent_on, message_id LIMIT 1"
        )
    ).first()
    if review and review[0] not in chosen:
        found.append(("After a visit: a review request", (review[0], review[1], review[2])))
    return [
        {"title": title, "first_name": "", "lines": _thread(conn, *pick)}  # the product keeps no patient names
        for title, pick in found
    ]


def texts_page(office_name: str, threads: list[Row]) -> str:
    """The threads as phone-style bubbles: the office on the left, the patient on the right."""
    blocks = []
    for t in threads:
        bubbles = "".join(
            f"<div class='b {r['who']}'><span class=d>{r['on']:%b %d}</span>{escape(r['body'])}</div>"
            for r in t["lines"]
        )
        who = f" ({escape(t['first_name'])})" if t["first_name"] else ""
        blocks.append(f"<section><h3>{escape(t['title'])}{who}</h3><div class=thread>{bubbles}</div></section>")
    css = (
        CSS + ".thread{display:flex;flex-direction:column;gap:6px;max-width:520px}"
        ".b{padding:8px 12px;border-radius:14px;max-width:80%;white-space:pre-wrap;line-height:1.35}"
        ".b.office{background:#eef1f5;align-self:flex-start}.b.patient{background:#2b6cb0;color:#fff;"
        "align-self:flex-end}.b .d{display:block;font-size:11px;opacity:.6;margin-bottom:2px}section{margin:18px 0}"
    )
    body = "".join(blocks) or "<p class=flag>No texts were sent in this run.</p>"
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
        f'content="width=device-width,initial-scale=1"><title>Texts: {escape(office_name)}</title><style>{css}'
        f"</style></head><body><main><h1>What patients got</h1><p class=muted>{escape(office_name)}: real "
        "threads from this demo run, one of each kind. Simulated patients; no names are kept. Every line is what "
        "the product sent or what the patient replied.</p>"
        f"{body}</main></body></html>"
    )
