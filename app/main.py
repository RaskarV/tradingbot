"""CLI: python -m app.main <check-config|console|telegram> [--client clients/clientone.yaml]"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config.client import ClientConfigError, load_client
from app.config.settings import ConfigError, Settings, assert_startup_ok, resolve_magnet_path
from app.followups.scheduler import FollowupScheduler
from app.funnel.engine import FlowEngine
from app.messaging.gateways import ConsoleGateway
from app.messaging.outbound import OutboundMessageService
from app.notifications.notifier import ConsoleNotifier
from app.storage.memory import InMemoryStore


def load_dotenv(path=".env", warn_missing=True):
    p = Path(path)
    if not p.exists():
        if warn_missing:
            print(f"[warn] {p.resolve()} not found - environment variables will not be loaded "
                  "(the file must be named exactly .env and sit in the project folder)", file=sys.stderr)
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.strip()
            if v.startswith("#"):
                v = ""                                   # "KEY=   # comment" means the value is empty
            elif v[:1] in ("'", '"'):
                v = v.strip(v[0])
            else:
                v = v.split(" #", 1)[0].split("\t#", 1)[0].strip()   # drop trailing "# comment"
            os.environ.setdefault(k.strip(), v)


def build_runtime(settings, client, store, gateway, notifier):
    from app.agents.agent import AgentRunner
    from app.ai.factory import build_provider
    outbound = OutboundMessageService(store, gateway, settings)
    provider = build_provider(settings)
    agent = None
    if provider is not None and client.llm_enabled:
        agent = AgentRunner(provider, store, notifier, client,
                            allow_general_education=client.llm_allow_general_education,
                            max_rounds=client.llm_max_rounds, history_messages=client.llm_history)
    sink = None
    url, secret = settings.get("SHEETS_WEBHOOK_URL"), settings.get("SHEETS_WEBHOOK_SECRET")
    if url and secret:
        from app.leads.sheets_sink import SheetsSink
        sink = SheetsSink(url, secret)
    return (FlowEngine(store, outbound, notifier, client, settings, agent=agent, lead_sink=sink),
            FollowupScheduler(store, outbound, client, settings))


def runtime_warnings(settings, client) -> list:
    """Things that silently break the live flow even though the bot starts."""
    w = []
    magnet = next((m for m in client.lead_magnets if m["id"] == client.guide_magnet_id), None)
    path = resolve_magnet_path(settings, magnet) if magnet else None
    if not path:
        w.append(f"{magnet['path_env'] if magnet else 'FREE_GUIDE_PATH'} is not set: users will be told the team "
                 "will send the guide (no file is delivered)")
    elif not os.path.isfile(path):
        w.append(f"guide file not found at {path!r}: no guide will be delivered")
    if not settings.get("CAL_WEBHOOK_SECRET"):
        w.append("CAL_WEBHOOK_SECRET is empty: the Cal.com webhook server is OFF, bookings will NOT reach the bot "
                 "or the Google Sheet")
    if not (settings.get("SHEETS_WEBHOOK_URL") and settings.get("SHEETS_WEBHOOK_SECRET")):
        w.append("SHEETS_WEBHOOK_URL / SHEETS_WEBHOOK_SECRET not set: leads are NOT saved to Google Sheets")
    return w


def cmd_sheet_test(settings) -> int:
    """Send one test row to the Leads and Bookings tabs and say exactly what went wrong, if anything."""
    from app.leads.sheets_sink import BOOKING_COLUMNS, COLUMNS, SheetsSink
    url, secret = settings.get("SHEETS_WEBHOOK_URL"), settings.get("SHEETS_WEBHOOK_SECRET")
    if not (url and secret):
        print("SHEETS_WEBHOOK_URL / SHEETS_WEBHOOK_SECRET are not set.")
        return 1
    sink, rc = SheetsSink(url, secret), 0
    for kind, cols in (("lead", COLUMNS), ("booking", BOOKING_COLUMNS)):
        row = {c: "" for c in cols}
        row.update({"updated_at": "sheet-test", "name": "TEST ROW (delete me)", "telegram_id": "0",
                    "attendee_name": "TEST ROW (delete me)", "booking_uid": "test-0"})
        try:
            sink._post(row, kind)
            print(f"{kind}: OK - a test row was written")
        except Exception as exc:  # noqa: BLE001
            rc = 1
            print(f"{kind}: FAILED ({exc}). 'script_rejected_request' = wrong secret, or the Apps Script was not "
                  "re-deployed as a New version / is not set to 'Anyone'. URLError/HTTPError = URL or network.")
    return rc


def cmd_check(settings, client) -> int:
    problems = assert_startup_ok(settings, client)
    print(f"client={client.slug} env={settings.app_env}")
    for w in runtime_warnings(settings, client):
        print(" [warn]", w)
    if problems:
        print(f"{len(problems)} item(s) still needed before production:")
        for p in problems:
            print(" -", p)
        return 1 if settings.app_env == "production" else 0
    print("All production-critical settings are present.")
    return 0


async def cmd_console(settings, client):
    if settings.app_env == "production":
        raise SystemExit("The console simulator is for development/test only.")
    store, offset = InMemoryStore(), timedelta()
    engine, scheduler = build_runtime(settings, client, store, ConsoleGateway(), ConsoleNotifier())
    now = lambda: datetime.now(timezone.utc) + offset
    uid = 1
    print("Console simulator (no real messages are sent).")
    print("Type as the user. Commands: :advance N (days)  :booked  :contact +91...  :status  :quit")
    print("Start with:  /start reel_demo")
    while True:
        try:
            line = await asyncio.get_event_loop().run_in_executor(None, input, "\nYOU> ")
        except EOFError:
            break
        line = line.strip()
        if line == ":quit":
            break
        elif line.startswith(":advance"):
            offset += timedelta(days=int(line.split()[1]))
            print("followups:", await scheduler.run_due(now()))
        elif line == ":booked":
            await engine.confirm_booking(uid, now())
        elif line.startswith(":contact"):
            await engine.handle(uid, "", contact_phone=line.split(maxsplit=1)[1], now=now())
        elif line == ":status":
            lead = store.get_lead(uid)
            print(lead, [(j.day, j.status) for j in store.jobs])
        elif line:
            await engine.handle(uid, line, now=now())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="app.main")
    ap.add_argument("command", choices=["check-config", "console", "telegram", "sheet-test"])
    ap.add_argument("--client", default="clients/clientone.yaml")
    ap.add_argument("--llm", choices=["mock"], help="console only: use the mock LLM (no API key)")
    ap.add_argument("--enable-followups", action="store_true", help="console only: simulate follow-ups")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_dotenv(".env.local", warn_missing=False)
    load_dotenv(".env")
    try:
        client = load_client(a.client)
        env = dict(os.environ)
        if a.enable_followups and a.command == "console":
            env["FOLLOWUPS_ENABLED"] = "true"
        if a.llm and a.command == "console":
            env["LLM_PROVIDER"] = a.llm
        settings = Settings(env=env)
        if a.command == "sheet-test":
            return cmd_sheet_test(settings)
        if a.command == "check-config":
            return cmd_check(settings, client)
        if a.command == "console":
            asyncio.run(cmd_console(settings, client))
            return 0
        # telegram
        if settings.app_env == "production":
            raise SystemExit("Production needs the Phase 1 PostgreSQL store; in-memory storage is dev-only.")
        assert_startup_ok(settings, client)
        for w in runtime_warnings(settings, client):
            print(f"[warn] {w}", file=sys.stderr)
        from app.bots.telegram_bot import run_polling
        print("Bot starting (Ctrl+C to stop). Send /start to your bot in Telegram.", flush=True)
        store = InMemoryStore()
        asyncio.run(run_polling(settings, client, store,
                                lambda gw, nt: build_runtime(settings, client, store, gw, nt)))
        return 0
    except (ConfigError, ClientConfigError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
