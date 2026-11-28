import hashlib
import hmac
import json
import unittest

from app.bookings.calcom_webhook import handle_event
from tests.helpers import T0, build, run_to_guide

SECRET = "s3cret"


def sign(raw, secret=SECRET):
    return hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def body(event="BOOKING_CREATED", phone="+91 98765 43210", uid="u1", **extra):
    p = {"uid": uid, "startTime": "2026-11-25T10:00:00Z", "attendees": [{"name": "Asha", "email": "a@x.com"}],
         "responses": {"attendeePhoneNumber": {"value": phone}} if phone else {}}
    p.update(extra)
    return json.dumps({"triggerEvent": event, "payload": p}).encode()


class CalcomWebhookTests(unittest.IsolatedAsyncioTestCase):
    async def setup_app(self):
        app = build()
        await run_to_guide(app)                       # lead 1 with phone +919876543210
        app["notifier"].notes.clear()
        return app

    async def call(self, app, raw, sig="ok"):
        return await handle_event(raw, sign(raw) if sig == "ok" else sig, secret=SECRET, engine=app["engine"],
                                  store=app["store"], notifier=app["notifier"], now=T0)

    async def test_bad_or_missing_signature_rejected_and_nothing_changes(self):
        app = await self.setup_app()
        for sig in ("deadbeef", None, ""):
            self.assertEqual((await self.call(app, body(), sig))[0], 401)
        self.assertFalse(app["store"].get_lead(1).booked)

    async def test_booking_matched_by_phone_confirms_and_hands_off(self):
        app = await self.setup_app()
        self.assertEqual(await self.call(app, body()), (200, "confirmed"))
        self.assertTrue(app["store"].get_lead(1).booked)
        self.assertIn("2026-11-25T10:00:00Z", app["notifier"].notes[0])

    async def test_duplicate_delivery_is_ignored(self):
        app = await self.setup_app()
        await self.call(app, body())
        n = len(app["store"].handoffs)
        self.assertEqual(await self.call(app, body()), (200, "duplicate"))
        self.assertEqual(len(app["store"].handoffs), n)

    async def test_unmatched_booking_goes_to_sales_not_guessed(self):
        app = await self.setup_app()
        self.assertEqual(await self.call(app, body(phone="+91 90000 00000", uid="u2")), (200, "unmatched"))
        self.assertFalse(app["store"].get_lead(1).booked)
        self.assertIn("could NOT be matched", app["notifier"].notes[0])
        self.assertEqual(await self.call(app, body(phone=None, uid="u3")), (200, "unmatched"))

    async def test_metadata_tg_match_and_other_events(self):
        app = await self.setup_app()
        self.assertEqual(await self.call(app, body(phone=None, uid="u4", metadata={"tg": "1"})), (200, "confirmed"))
        self.assertEqual((await self.call(app, body("BOOKING_CANCELLED", uid="u5")))[1], "noted")
        self.assertEqual((await self.call(app, body("PING", uid="u6")))[1], "ignored")
        self.assertEqual((await self.call(app, b"not json"))[0], 400)

    async def test_already_booked_or_opted_out_lead_is_not_rematched(self):
        app = await self.setup_app()
        lead = app["store"].get_lead(1)
        lead.booked = True
        self.assertEqual(await self.call(app, body(phone=None, uid="u7", metadata={"tg": "1"})),
                         (200, "unmatched"))
        lead.booked = False
        lead.opted_out = True
        self.assertEqual(await self.call(app, body(phone=None, uid="u8", metadata={"tg": "1"})),
                         (200, "unmatched"))
