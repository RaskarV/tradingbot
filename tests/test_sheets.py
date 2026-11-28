import json
import threading
import unittest
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

from app.leads.sheets_sink import COLUMNS, SheetsSink, snapshot
from tests.helpers import T0, build, run_to_guide


class FakeSink:
    def __init__(self, fail=0):
        self.rows, self.fail = [], fail

    async def push(self, row):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("boom")
        self.rows.append(row)


async def drain(app):
    import asyncio
    while app["engine"]._sync_tasks:
        await asyncio.gather(*list(app["engine"]._sync_tasks))


def attach(app, sink):
    app["engine"].lead_sink = sink


class SheetSyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_nothing_saved_before_consent_or_after_decline(self):
        app = build(); sink = FakeSink(); attach(app, sink)
        await app["engine"].handle(1, "/start", now=T0); await drain(app)
        await app["engine"].handle(1, "No thanks", now=T0); await drain(app)
        self.assertEqual(sink.rows, [])

    async def test_row_updates_through_the_funnel(self):
        app = build(); sink = FakeSink(); attach(app, sink); e = app["engine"]
        await run_to_guide(app); await drain(app)
        last = sink.rows[-1]
        self.assertEqual((last["name"], last["phone"], last["guide_sent"]), ("Asha Rao", "+919876543210", "yes"))
        self.assertEqual(last["campaign"], "launch1")
        self.assertEqual(last["said_yes_to_call"], "no")
        await e.handle(1, "Yes, book a call", now=T0); await drain(app)
        self.assertEqual(sink.rows[-1]["said_yes_to_call"], "yes")
        await e.handle(1, "Talk to a person", now=T0); await drain(app)
        self.assertEqual(sink.rows[-1]["asked_for_person"], "yes")
        await e.confirm_booking(1, T0 + timedelta(hours=1), slot="2026-11-25T10:00:00Z"); await drain(app)
        self.assertEqual((sink.rows[-1]["booked"], sink.rows[-1]["booking_slot"]), ("yes", "2026-11-25T10:00:00Z"))
        await e.handle(1, "STOP", now=T0 + timedelta(hours=2)); await drain(app)
        self.assertEqual(sink.rows[-1]["opted_out"], "yes")

    async def test_unchanged_lead_is_not_resent(self):
        app = build(); sink = FakeSink(); attach(app, sink)
        await run_to_guide(app); await drain(app)
        n = len(sink.rows)
        await app["engine"].handle(1, "Not now", now=T0); await drain(app)     # stage unchanged? may change once
        n2 = len(sink.rows)
        await app["engine"].handle(1, "Not now", now=T0); await drain(app)
        self.assertEqual(len(sink.rows), n2)
        self.assertGreaterEqual(n2, n)

    async def test_failure_does_not_break_chat_and_is_retried_later(self):
        app = build(); sink = FakeSink(fail=1); attach(app, sink)
        await run_to_guide(app); await drain(app)
        self.assertTrue(any(a.get("action") == "sheet_sync_failed" for a in app["store"].audit_log))
        await app["engine"].handle(1, "Yes, book a call", now=T0); await drain(app)
        self.assertEqual(sink.rows[-1]["said_yes_to_call"], "yes")             # later event re-sent everything

    def test_snapshot_has_exactly_the_sheet_columns(self):
        app = build()
        lead, _ = app["store"].get_or_create_lead(5)
        self.assertEqual(list(snapshot(lead, T0)), COLUMNS)


class _H(BaseHTTPRequestHandler):
    got = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = body.get("secret") == "right"
        if ok:
            _H.got.append(body["lead"])
        out = json.dumps({"ok": ok}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a): pass


class SinkHttpTests(unittest.TestCase):
    def test_post_with_secret_and_rejection(self):
        srv = HTTPServer(("127.0.0.1", 0), _H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/exec"
        try:
            SheetsSink(url, "right")._post({"telegram_id": "1"})
            self.assertEqual(_H.got[-1], {"telegram_id": "1"})
            with self.assertRaises(RuntimeError) as cm:
                SheetsSink(url, "wrong")._post({"telegram_id": "2"})
            self.assertNotIn("wrong", str(cm.exception))
        finally:
            srv.shutdown()
