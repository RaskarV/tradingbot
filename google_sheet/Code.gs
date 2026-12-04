// Paste this whole file into Extensions > Apps Script of your Google Sheet (replace everything there).
// Then replace SECRET below with a long random text (same text as SHEETS_WEBHOOK_SECRET in your .env).
// IMPORTANT: after pasting, click Deploy > Manage deployments > edit (pencil) > Version: "New version" > Deploy.
// The /exec URL stays the same. Without a new version, the old code keeps running.
const SECRET = 'CHANGE_ME_TO_A_LONG_RANDOM_TEXT';
const LEADS_SHEET = 'Leads';
const BOOKINGS_SHEET = 'Bookings';
const LEAD_HEADERS = ['updated_at','telegram_id','name','phone','source','campaign','experience_level',
  'learning_goal','time_commitment','other_answers','stage','guide_sent','said_yes_to_call',
  'asked_for_person','booked','booking_slot','opted_out'];
const BOOKING_HEADERS = ['updated_at','booking_uid','status','attendee_name','attendee_email','attendee_phone',
  'slot_start','slot_end','event_title','telegram_id','matched_lead','note'];

function reply(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

// Add or update one row, keyed by the value in column `keyHeader`.
function upsert(ss, sheetName, headers, keyHeader, record) {
  const sh = ss.getSheetByName(sheetName) || ss.insertSheet(sheetName);
  if (sh.getLastRow() === 0) {
    sh.appendRow(headers);
    sh.setFrozenRows(1);
    sh.getRange(1, 1, 1, headers.length).setFontWeight('bold');
  }
  const keyCol = headers.indexOf(keyHeader) + 1;
  const row = headers.map(function (h) { return record[h] === undefined ? '' : String(record[h]); });
  let target = 0;
  const last = sh.getLastRow();
  if (last > 1) {
    const keys = sh.getRange(2, keyCol, last - 1, 1).getValues();
    for (let i = 0; i < keys.length; i++) { if (String(keys[i][0]) === row[keyCol - 1]) { target = i + 2; break; } }
  }
  if (target === 0) target = last + 1;
  const range = sh.getRange(target, 1, 1, headers.length);
  range.setNumberFormat('@');          // keep ids, "+91..." and dates as plain text
  range.setValues([row]);
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    const data = JSON.parse(e.postData.contents);
    if (data.secret !== SECRET || SECRET === 'CHANGE_ME_TO_A_LONG_RANDOM_TEXT') return reply({ok: false, error: 'forbidden'});
    lock.waitLock(25000);
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    if (data.booking) {
      upsert(ss, BOOKINGS_SHEET, BOOKING_HEADERS, 'booking_uid', data.booking);
    } else if (data.lead) {
      upsert(ss, LEADS_SHEET, LEAD_HEADERS, 'telegram_id', data.lead);
    } else {
      return reply({ok: false, error: 'nothing to save'});
    }
    SpreadsheetApp.flush();
    return reply({ok: true});
  } catch (err) {
    return reply({ok: false, error: String(err)});
  } finally {
    try { lock.releaseLock(); } catch (x) {}
  }
}
