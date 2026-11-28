// Paste this whole file into Extensions > Apps Script of your Google Sheet (replace everything there).
// Then change SECRET below to a long random text and keep the same text in your bot's .env.
const SECRET = 'p_uw4fCH6xwKgCmTvaAFqOCnegUvBFxTk95xkCsn15A';
const SHEET_NAME = 'Leads';
const HEADERS = ['updated_at','telegram_id','name','phone','source','campaign','experience_level',
  'learning_goal','time_commitment','other_answers','stage','guide_sent','said_yes_to_call',
  'asked_for_person','booked','booking_slot','opted_out'];

function reply(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    const data = JSON.parse(e.postData.contents);
    if (data.secret !== SECRET || SECRET === 'CHANGE_ME_TO_A_LONG_RANDOM_TEXT') return reply({ok: false, error: 'forbidden'});
    lock.waitLock(20000);
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const sh = ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME);
    if (sh.getLastRow() === 0) {
      sh.appendRow(HEADERS);
      sh.setFrozenRows(1);
      sh.getRange(1, 1, 1, HEADERS.length).setFontWeight('bold');
    }
    const idCol = HEADERS.indexOf('telegram_id') + 1;
    const phoneCol = HEADERS.indexOf('phone') + 1;
    sh.getRange(1, idCol, sh.getMaxRows(), 1).setNumberFormat('@');       // keep ids as text
    sh.getRange(1, phoneCol, sh.getMaxRows(), 1).setNumberFormat('@');    // keep "+91..." as text
    const row = HEADERS.map(function (h) { return data.lead[h] === undefined ? '' : String(data.lead[h]); });
    let target = 0;
    const last = sh.getLastRow();
    if (last > 1) {
      const ids = sh.getRange(2, idCol, last - 1, 1).getValues();
      for (let i = 0; i < ids.length; i++) { if (String(ids[i][0]) === row[idCol - 1]) { target = i + 2; break; } }
    }
    if (target === 0) target = last + 1;
    sh.getRange(target, 1, 1, HEADERS.length).setValues([row]);
    return reply({ok: true});
  } catch (err) {
    return reply({ok: false, error: String(err)});
  } finally {
    try { lock.releaseLock(); } catch (x) {}
  }
}
