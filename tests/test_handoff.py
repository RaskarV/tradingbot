import unittest
from datetime import timedelta

from app.funnel.engine import B_TALK
from tests.helpers import T0, build, run_to_guide


def texts(app):
    return [m["text"] for m in app["gw"].sent]


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_yes_alerts_sales_once_with_lead_details(self):
        app = build()
        await run_to_guide(app)
        app["notifier"].notes.clear()
        await app["engine"].handle(1, "Yes, book a call", now=T0)
        notes = app["notifier"].notes
        self.assertEqual(len(notes), 1)
        self.assertIn("HOT LEAD", notes[0])
        self.assertIn("+919876543210", notes[0])
        self.assertIn("tg://user?id=1", notes[0])
        await app["engine"].handle(1, "yes please", now=T0)               # no duplicate alert
        self.assertEqual(len(app["notifier"].notes), 1)

    async def test_not_now_does_not_alert(self):
        app = build()
        await run_to_guide(app)
        app["notifier"].notes.clear()
        await app["engine"].handle(1, "Not now", now=T0)
        self.assertEqual(app["notifier"].notes, [])

    async def test_talk_to_person_button_and_text_alert_sales(self):
        for phrase in (B_TALK, "I want to speak to a human", "can I talk to someone?", "human"):
            app = build()
            await run_to_guide(app)
            app["notifier"].notes.clear()
            await app["engine"].handle(1, phrase, now=T0)
            self.assertIn("LEAD WANTS TO TALK TO A PERSON", app["notifier"].notes[0], phrase)
            self.assertIn("get in touch", texts(app)[-1])
            self.assertEqual(app["store"].tickets[-1]["reason"], "human_requested")

    async def test_cooldown_and_works_when_booked(self):
        app = build()
        await run_to_guide(app)
        e = app["engine"]
        app["notifier"].notes.clear()
        await e.handle(1, B_TALK, now=T0)
        await e.handle(1, B_TALK, now=T0 + timedelta(minutes=2))          # still answered, not re-alerted
        self.assertEqual(len(app["notifier"].notes), 1)
        self.assertIn("get in touch", texts(app)[-1])
        await e.handle(1, B_TALK, now=T0 + timedelta(minutes=20))
        self.assertEqual(len(app["notifier"].notes), 2)
        await e.confirm_booking(1, T0 + timedelta(hours=1))
        app["notifier"].notes.clear()
        await e.handle(1, B_TALK, now=T0 + timedelta(hours=2))
        self.assertIn("LEAD WANTS", app["notifier"].notes[0])

    async def test_mid_funnel_request_is_not_taken_as_an_answer(self):
        app = build()
        e = app["engine"]
        await e.handle(1, "/start", now=T0)
        await e.handle(1, "I agree", now=T0)                              # now asked for name
        await e.handle(1, B_TALK, now=T0)
        lead = app["store"].get_lead(1)
        self.assertIsNone(lead.name)
        self.assertEqual(lead.awaiting, "name")                           # flow resumes with the same question
        self.assertIn("LEAD WANTS", app["notifier"].notes[-1])

    async def test_no_alert_without_consent_or_after_opt_out(self):
        app = build()
        e = app["engine"]
        await e.handle(1, "/start", now=T0)
        await e.handle(1, B_TALK, now=T0)                                 # consent not given yet
        self.assertEqual(app["notifier"].notes, [])
        await run_to_guide(build())
        app2 = build()
        await run_to_guide(app2)
        await app2["engine"].handle(1, "STOP", now=T0)
        app2["notifier"].notes.clear()
        await app2["engine"].handle(1, B_TALK, now=T0)
        self.assertEqual(app2["notifier"].notes, [])

    async def test_button_is_offered_after_consent_only(self):
        app = build()
        e = app["engine"]
        await e.handle(1, "/start", now=T0)
        self.assertTrue(all(B_TALK not in (m["buttons"] or []) for m in app["gw"].sent))
        await e.handle(1, "I agree", now=T0)
        self.assertIn(B_TALK, app["gw"].sent[-1]["buttons"])
        await run_to_guide(build())
        app2 = build()
        await run_to_guide(app2)
        self.assertIn(B_TALK, app2["gw"].sent[-1]["buttons"])
        self.assertIn("Yes, book a call", app2["gw"].sent[-1]["buttons"])
