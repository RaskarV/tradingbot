"""Cal.com booking webhook -> FlowEngine.confirm_booking().

Security: every request must carry a valid x-cal-signature-256 (HMAC-SHA256 hex of the raw body, keyed with
CAL_WEBHOOK_SECRET). No secret configured = the server is not started (fail closed).
Matching a booking to a Telegram lead: by phone number (last 10 digits) from the booking form
(responses.attendeePhoneNumber / attendees[].phoneNumber), or by metadata.tg = Telegram user id if present.
Anything that cannot be matched uniquely is forwarded to the sales team instead of being guessed.
STATUS: written, tested offline with sample payloads, NOT tested against a real Cal.com account."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from datetime import datetime, timezone

from app.leads.sheets_sink import booking_row

log = logging.getLogger("calcom_webhook")
MAX_BODY = 256 * 1024


def verify_signature(raw: bytes, header, secret: str) -> bool:
    if not header or not secret:
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.strip().lower())


def _digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))[-10:]


def extract_phones(payload: dict) -> set:
    found = []
    resp = payload.get("responses") or {}
    if isinstance(resp, dict):
        for key in ("attendeePhoneNumber", "phone", "phoneNumber"):
            v = resp.get(key)
            found.append(v.get("value") if isinstance(v, dict) else v)
    for a in payload.get("attendees") or []:
        if isinstance(a, dict):
            found.append(a.get("phoneNumber"))
    return {d for d in (_digits(x) for x in found) if len(d) == 10}


def find_lead(store, payload: dict):
    """Return (lead, reason). Exactly one unbooked match required; otherwise (None, reason)."""
    meta = payload.get("metadata") or {}
    tg = meta.get("tg") if isinstance(meta, dict) else None
    if tg is not None and str(tg).isdigit():
        lead = store.get_lead(int(tg))
        if lead is None:
            return None, "metadata user not found"
        if lead.booked:
            return None, "metadata lead is already booked"
        if lead.opted_out:
            return None, "metadata lead opted out"
        if lead.stage == "declined" or not lead.consent_given:
            return None, "metadata lead has not given consent"
        return lead, "metadata"
    phones = extract_phones(payload)
    if not phones:
        return None, "no phone number in the booking"
    matches = [l for l in store.leads.values()
               if l.phone and l.consent_given and not l.booked and not l.opted_out
               and l.stage != "declined" and _digits(l.phone) in phones]
    if len(matches) == 1:
        return matches[0], "phone"
    return None, ("no lead has this phone number" if not matches else "several leads share this phone number")


async def handle_event(raw: bytes, signature, *, secret, engine, store, notifier, now=None):
    """Returns (http_status, message). Pure of any web framework so it can be tested directly."""
    if len(raw) > MAX_BODY:
        return 413, "too large"
    if not verify_signature(raw, signature, secret):
        log.warning("calcom webhook rejected: bad signature")
        return 401, "bad signature"
    try:
        body = json.loads(raw)
        event, payload = body.get("triggerEvent"), body.get("payload") or {}
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, AttributeError):
        return 400, "bad json"
    now = now or datetime.now(timezone.utc)
    start = payload.get("startTime")
    who = ", ".join(str(a.get("name")) for a in payload.get("attendees") or [] if isinstance(a, dict)) or "unknown"

    def record(lead, note=""):
        rec = getattr(engine, "record_booking", None)
        if rec is not None:
            rec(booking_row(event, payload, now, lead=lead, note=note))

    if event == "BOOKING_CREATED":
        uid = payload.get("uid")
        if uid and store.seen_update(("calcom", uid)):
            return 200, "duplicate"
        lead, why = find_lead(store, payload)
        if lead is None:
            store.audit("calcom_unmatched", reason=why, uid=uid)
            record(None, why)                                   # still visible in the Bookings tab
            await notifier.notify(f"Cal.com booking could NOT be matched to a Telegram lead ({why}).\n"
                                  f"Attendee: {who}\nSlot: {start}\nPlease check manually.")
            return 200, "unmatched"
        await engine.confirm_booking(lead.user_id, now, slot=str(start) if start else None)
        store.booking_leads[str(uid)] = lead.user_id
        record(lead, f"matched by {why}")
        return 200, "confirmed"
    if event in ("BOOKING_CANCELLED", "BOOKING_RESCHEDULED"):
        uid, old_uid = payload.get("uid"), payload.get("rescheduleUid")
        owner = store.booking_leads.get(str(old_uid)) or store.booking_leads.get(str(uid))
        lead = store.get_lead(owner) if owner is not None else None
        if event == "BOOKING_RESCHEDULED" and lead is not None:
            store.booking_leads[str(uid)] = lead.user_id
            await engine.update_booking_slot(lead.user_id, str(start) if start else None, now)
        record(lead, "" if lead else "not linked to a known lead")
        if event == "BOOKING_RESCHEDULED" and old_uid:       # mark the old slot as replaced
            old = dict(payload, uid=old_uid)
            rec = getattr(engine, "record_booking", None)
            if rec is not None:
                rec(booking_row("BOOKING_CANCELLED", old, now, lead=lead, note=f"replaced by {uid}"))
        await notifier.notify(f"Cal.com: {event.split('_')[1].lower()} booking.\nAttendee: {who}\nSlot: {start}")
        return 200, "noted"
    return 200, "ignored"


async def start_server(settings, engine, store, notifier):
    """Start the HTTP listener inside the bot's event loop. Returns the runner (or None if disabled)."""
    secret = settings.get("CAL_WEBHOOK_SECRET")
    if not secret:
        log.warning("CAL_WEBHOOK_SECRET not set: Cal.com webhook server NOT started")
        return None
    from aiohttp import web

    async def post(request):
        raw = await request.read()
        status, msg = await handle_event(raw, request.headers.get("x-cal-signature-256"), secret=secret,
                                         engine=engine, store=store, notifier=notifier)
        return web.json_response({"status": msg}, status=status)

    app = web.Application(client_max_size=MAX_BODY)
    app.router.add_post("/webhooks/calcom", post)
    runner = web.AppRunner(app)
    try:
        await runner.setup()
        port = int(settings.get("WEBHOOK_PORT") or 8080)
        await web.TCPSite(runner, "0.0.0.0", port).start()
    except (OSError, ValueError) as exc:
        await runner.cleanup()
        log.error("Cal.com webhook could not start on port %s: %s",
                  settings.get("WEBHOOK_PORT") or 8080, type(exc).__name__)
        log.error("Telegram polling will continue, but Cal.com booking confirmations will be unavailable")
        return None
    log.info("Cal.com webhook listening on port %s at /webhooks/calcom", port)
    return runner
