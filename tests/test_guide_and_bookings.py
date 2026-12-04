import asyncio
import json
import unittest

from app.bookings.calcom_webhook import handle_event
from app.bookings.links import personal_booking_url
from app.leads.sheets_sink import BOOKING_COLUMNS, booking_row
from tests.helpers import T0, build, run_to_guide
from tests.test_calcom import SECRET, body, sign
from tests.test_sheets import FakeSink, attach, drain


class _Reply:
    ok, escalated, actions = True, False, []

    def __init__(self, text):
        self.text = text


class FakeAgent:
    def __init__(self, text):
        self.text = text

    async def run(self, lead, text, now):
        return _Reply(self.text)


class GuideTruthTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_guide_file_is_not_reported_as_sent(self):
        app = build(env={"FREE_GUIDE_PATH": "PLACEHOLDER"})
        await run_to_guide(app)
        lead = app["store"].get_lead(1)
        self.assertFalse(lead.guide_delivered)
        self.assertTrue(any("will share your free guide" in m["text"] for m in app["gw"].sent))
        self.assertTrue(any("FREE GUIDE NOT DELIVERED" in n for n in app["notifier"].notes))

    async def test_guide_file_that_does_not_exist_on_disk(self):
        app = build(); app["engine"]._file_exists = lambda p: False
        await run_to_guide(app)
        self.assertFalse(app["store"].get_lead(1).guide_delivered)
        self.assertFalse(any(m["attachment"] for m in app["gw"].sent))

    async def test_real_guide_marks_delivered(self):
        app = build(); await run_to_guide(app)
        self.assertTrue(app["store"].get_lead(1).guide_delivered)

    async def test_llm_claiming_guide_was_sent_is_replaced(self):
        app = build(env={"FREE_GUIDE_PATH": "PLACEHOLDER"}); await run_to_guide(app)
        app["engine"].agent = FakeAgent("Sure! I've sent you the free guide just now.")
        n = len(app["gw"].sent)
        await app["engine"].handle(1, "did you send the guide?", now=T0)
        out = " ".join(m["text"] for m in app["gw"].sent[n:])
        self.assertNotIn("sent you the free guide", out)
        self.assertIn("will share your free guide", out)

    async def test_prompt_and_tool_tell_the_truth(self):
        from app.agents.tools import AgentTools
        from app.ai.prompt import build_system_prompt
        app = build(env={"FREE_GUIDE_PATH": "PLACEHOLDER"}); await run_to_guide(app)
        lead = app["store"].get_lead(1)
        self.assertIn("no guide file has been sent", build_system_prompt(app["client"], lead, allow_general_education=True))
        r = await AgentTools(app["store"], app["client"], app["notifier"], lead, T0).execute(
            "send_approved_resource", {"resource_id": "free_guide"})
        self.assertEqual(r["status"], "unavailable")


class BookingToSheetTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, app, raw):
        r = await handle_event(raw, sign(raw), secret=SECRET, engine=app["engine"], store=app["store"],
                               notifier=app["notifier"], now=T0)
        await drain(app)
        return r

    async def test_booking_updates_lead_row_and_bookings_tab(self):
        app = build(); sink = FakeSink(); sink.bookings = []
        async def pb(row): sink.bookings.append(row)
        sink.push_booking = pb; attach(app, sink)
        await run_to_guide(app); await drain(app)
        self.assertEqual(await self.call(app, body()), (200, "confirmed"))
        self.assertEqual((sink.rows[-1]["booked"], sink.rows[-1]["booking_slot"]), ("yes", "2026-11-25T10:00:00Z"))
        b = sink.bookings[-1]
        self.assertEqual((b["status"], b["matched_lead"], b["telegram_id"], b["attendee_name"]),
                         ("confirmed", "yes", "1", "Asha"))
        self.assertEqual(list(b), BOOKING_COLUMNS)

    async def test_unmatched_booking_still_lands_in_bookings_tab(self):
        app = build(); sink = FakeSink(); sink.bookings = []
        async def pb(row): sink.bookings.append(row)
        sink.push_booking = pb; attach(app, sink)
        await run_to_guide(app)
        await self.call(app, body(phone="+91 90000 00000", uid="zz"))
        self.assertEqual((sink.bookings[-1]["matched_lead"], sink.bookings[-1]["booking_uid"]), ("no", "zz"))

    async def test_reschedule_and_cancel(self):
        app = build(); sink = FakeSink(); sink.bookings = []
        async def pb(row): sink.bookings.append(row)
        sink.push_booking = pb; attach(app, sink)
        await run_to_guide(app); await call_ok(self, app)
        raw = body("BOOKING_RESCHEDULED", uid="u9", rescheduleUid="u1", startTime="2026-11-26T11:00:00Z")
        await self.call(app, raw); await drain(app)
        self.assertEqual(sink.rows[-1]["booking_slot"], "2026-11-26T11:00:00Z")
        self.assertEqual({(b["booking_uid"], b["status"]) for b in sink.bookings[-2:]},
                         {("u9", "rescheduled"), ("u1", "cancelled")})

    async def test_failed_lead_push_is_retried_by_flush(self):
        app = build(); sink = FakeSink(fail=1); attach(app, sink)
        await run_to_guide(app); await drain(app)
        self.assertEqual(sink.rows, [])                       # the only push failed...
        self.assertEqual(await app["engine"].flush_sheets(), 1)   # ...and the periodic flush recovers it
        self.assertEqual(sink.rows[-1]["name"], "Asha Rao")

    def test_personal_link_carries_telegram_id(self):
        app = build(); lead, _ = app["store"].get_or_create_lead(77); lead.name, lead.phone = "Asha Rao", "+919876543210"
        url = personal_booking_url("https://cal.com/x/free-call", lead)
        self.assertIn("metadata%5Btg%5D=77", url); self.assertIn("name=Asha+Rao", url)
        self.assertEqual(personal_booking_url(None, lead), "[BOOKING_URL not configured]")


async def call_ok(t, app):
    assert (await t.call(app, body()))[1] == "confirmed"


if __name__ == "__main__":
    unittest.main()


class DotenvTests(unittest.TestCase):
    def test_comment_only_value_is_empty_not_the_comment(self):
        import os, tempfile
        from app.main import load_dotenv
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8") as f:
            f.write("ZZ_EMPTY=      # same secret as in Cal.com\nZZ_REAL=abc   # note\nZZ_QUOTED=\"a # b\"\n")
        try:
            load_dotenv(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual((os.environ["ZZ_EMPTY"], os.environ["ZZ_REAL"], os.environ["ZZ_QUOTED"]), ("", "abc", "a # b"))
