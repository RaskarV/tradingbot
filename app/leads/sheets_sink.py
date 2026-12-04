"""Save leads to a Google Sheet through a small Google Apps Script web app (see GOOGLE_SHEET_SETUP.md).
No Google libraries or service-account keys are needed: the bot POSTs JSON to the script's URL together
with a shared secret, and the script adds or updates one row per Telegram user.
Only leads who gave consent (or later opted out, to mark the row) are ever sent.
STATUS: written, tested offline against a local fake server; NOT tested against a real Google Sheet."""
from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger("sheets_sink")

COLUMNS = ["updated_at", "telegram_id", "name", "phone", "source", "campaign", "experience_level",
           "learning_goal", "time_commitment", "other_answers", "stage", "guide_sent", "said_yes_to_call",
           "asked_for_person", "booked", "booking_slot", "opted_out"]
BOOKING_COLUMNS = ["updated_at", "booking_uid", "status", "attendee_name", "attendee_email", "attendee_phone",
                   "slot_start", "slot_end", "event_title", "telegram_id", "matched_lead", "note"]
KNOWN_ANSWERS = {"experience_level", "learning_goal", "time_commitment"}


def snapshot(lead, now) -> dict:
    """The row for one lead. Plain strings/bools only."""
    a = lead.answers or {}
    return {
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "telegram_id": str(lead.user_id), "name": lead.name or "", "phone": lead.phone or "",
        "source": lead.source or "", "campaign": lead.campaign or "",
        "experience_level": a.get("experience_level", ""), "learning_goal": a.get("learning_goal", ""),
        "time_commitment": a.get("time_commitment", ""),
        "other_answers": "; ".join(f"{k}={v}" for k, v in a.items() if k not in KNOWN_ANSWERS),
        "stage": lead.stage, "guide_sent": "yes" if lead.guide_delivered else "no",
        "said_yes_to_call": "yes" if lead.yes_alerted else "no",
        "asked_for_person": "yes" if lead.human_requested_at else "no",
        "booked": "yes" if lead.booked else "no", "booking_slot": getattr(lead, "booking_slot", None) or "",
        "opted_out": "yes" if lead.opted_out else "no",
    }


def booking_row(event: str, payload: dict, now, *, lead=None, note: str = "") -> dict:
    """One row for the 'Bookings' tab: every Cal.com booking, matched to a Telegram lead or not."""
    att = next((a for a in (payload.get("attendees") or []) if isinstance(a, dict)), {})
    resp = payload.get("responses") if isinstance(payload.get("responses"), dict) else {}
    ph = resp.get("attendeePhoneNumber")
    phone = (ph.get("value") if isinstance(ph, dict) else ph) or att.get("phoneNumber") or ""
    status = {"BOOKING_CREATED": "confirmed", "BOOKING_CANCELLED": "cancelled",
              "BOOKING_RESCHEDULED": "rescheduled"}.get(event, str(event).lower())
    return {
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "booking_uid": str(payload.get("uid") or ""), "status": status,
        "attendee_name": str(att.get("name") or ""), "attendee_email": str(att.get("email") or ""),
        "attendee_phone": str(phone), "slot_start": str(payload.get("startTime") or ""),
        "slot_end": str(payload.get("endTime") or ""), "event_title": str(payload.get("title") or ""),
        "telegram_id": str(lead.user_id) if lead is not None else "",
        "matched_lead": "yes" if lead is not None else "no", "note": note,
    }


def comparable(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "updated_at"}


class SheetsSink:
    def __init__(self, url: str, secret: str, timeout: float = 30.0):
        self.url, self.secret, self.timeout = url, secret, timeout

    def _post(self, row: dict, kind: str = "lead") -> None:
        req = urllib.request.Request(
            self.url, data=json.dumps({"secret": self.secret, kind: row}).encode(), method="POST",
            headers={"content-type": "application/json", "User-Agent": "trading-agent-platform/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read()
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(type(exc).__name__) from exc            # never include the URL/secret
        try:
            ok = json.loads(body).get("ok")
        except (ValueError, AttributeError):
            ok = False
        if not ok:
            raise RuntimeError("script_rejected_request")              # wrong secret, or not deployed for "Anyone"

    async def push(self, row: dict) -> None:
        await asyncio.to_thread(self._post, row)

    async def push_booking(self, row: dict) -> None:
        await asyncio.to_thread(self._post, row, "booking")
