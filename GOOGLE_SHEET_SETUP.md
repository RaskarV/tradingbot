# Save leads to a Google Sheet (about 5 minutes)

The bot adds one row per lead and updates that row as the lead moves on (name, phone, answers, said "Yes" to a call,
asked for a person, booked, opted out). Nothing is saved before the lead taps "I agree".

1. Create a new Google Sheet (sheets.new) in the client's Google account. Name it e.g. "Leads".
2. Extensions > Apps Script. Delete the sample code, paste in `google_sheet/Code.gs`.
3. Change `SECRET` (line 3) to a long random text, e.g. 30+ letters and digits. Click Save.
4. Deploy > New deployment > gear icon > **Web app**.
   - Execute as: **Me**
   - Who has access: **Anyone**   (the secret protects it; the URL is long and unguessable)
   - Click Deploy, approve the permission prompts (Advanced > Go to project), copy the **Web app URL** (ends in `/exec`).
5. In the bot's `.env` add (no spaces, no trailing comments):
   ```
   SHEETS_WEBHOOK_URL=<the /exec URL>
   SHEETS_WEBHOOK_SECRET=<the same secret text>
   ```
6. Restart the bot, chat with it once, agree to the privacy notice and give a name. A "Leads" tab with a header row and your test lead appears within a few seconds.

Notes
- If you edit the script later, use Deploy > Manage deployments > edit > New version, otherwise the old code keeps running.
- If rows don't appear, the bot log / audit shows `sheet_sync_failed`; the usual causes are a wrong secret, or "Who has access" not set to Anyone.
- Leads who opt out stay in the sheet with `opted_out = yes` so the sales team does not call them. Delete their row if counsel says personal data must be erased.
- The sheet holds personal data (name, phone). Keep it private to the sales team and mention Google as a data processor in the privacy notice.
