"""Per-lead booking link. Adds the Telegram id (and name/phone) as Cal.com pre-fill parameters so a
booking can be matched to the right lead even if the person types a different phone number."""
from __future__ import annotations

from urllib.parse import urlencode


def personal_booking_url(base, lead) -> str:
    if not base or lead is None or not str(base).startswith(("http://", "https://")):
        return base or "[BOOKING_URL not configured]"
    params = {"metadata[tg]": str(lead.user_id)}
    if getattr(lead, "name", None):
        params["name"] = lead.name
    if getattr(lead, "phone", None):
        params["attendeePhoneNumber"] = lead.phone
    sep = "&" if "?" in base else "?"
    return base + sep + urlencode(params)
