/***********************************************************************
 * sheet_webhook.gs — ADD this as a NEW FILE in the SAME Apps Script
 * project as your recruiter_outreach script (File > New > Script file).
 *
 * Lets the desktop app / sheet_sync.py:
 *   push  -> append NEW contacts to 'Outreach Tracker' (deduped by
 *            email+role; Date Contacted left BLANK so dailyFollowups
 *            creates the cold drafts on its next run)
 *   pull  -> read back Role / Recruiter Email / Status / dates
 *
 * SETUP (one time, ~5 minutes):
 *   1. Change WEBHOOK_TOKEN below to your own random string.
 *   2. Deploy > New deployment > type: Web app
 *        - Execute as: Me
 *        - Who has access: Anyone
 *      Click Deploy, authorize, and COPY the web app URL.
 *   3. Put that URL and your token into config.json:
 *        "webhook_url":   "https://script.google.com/macros/s/.../exec",
 *        "webhook_token": "your-random-string"
 *
 * NOTE: "Anyone" means anyone WITH THE URL AND TOKEN can add rows to
 * this sheet — keep both private. The webhook only ever appends
 * contacts or reads statuses; it cannot send email or delete data.
 ***********************************************************************/

const WEBHOOK_TOKEN = 'CHANGE-ME-to-a-long-random-string';

function doPost(e) {
  let req;
  try {
    req = JSON.parse(e.postData.contents);
  } catch (err) {
    return json_({ error: 'bad JSON' });
  }
  if (!req || req.token !== WEBHOOK_TOKEN) return json_({ error: 'bad token' });

  if (req.action === 'push') return json_(pushRows_(req.rows || []));
  if (req.action === 'pull') return json_(pullRows_());
  return json_({ error: 'unknown action: ' + req.action });
}

/* Append new contacts, skipping (email+role) pairs already on the sheet. */
function pushRows_(rows) {
  const sh = SpreadsheetApp.getActiveSpreadsheet()
      .getSheetByName(CONFIG.sheetName);           // reuses your CONFIG
  if (!sh) return { error: 'sheet not found: ' + CONFIG.sheetName };
  const col = ensureColumns_(sh);                  // reuses your helper
  // Optional columns we also fill if headers exist:
  const optional = ['Firm', 'Job URL'];

  const lastRow = sh.getLastRow();
  const seen = {};
  if (lastRow >= 2) {
    const data = sh.getRange(2, 1, lastRow - 1, sh.getLastColumn()).getValues();
    data.forEach(r => {
      const k = norm_(r[col['Recruiter Email'] - 1]) + '|' +
                norm_(r[col['Role'] - 1]);
      seen[k] = true;
    });
  }

  let added = 0, skipped = 0;
  const width = sh.getLastColumn();
  const toAppend = [];
  rows.forEach(r => {
    const email = String(r['Recruiter Email'] || '').trim();
    const role  = String(r['Role'] || '').trim();
    if (!email || !role) { skipped++; return; }
    const k = norm_(email) + '|' + norm_(role);
    if (seen[k]) { skipped++; return; }
    seen[k] = true;
    const line = new Array(width).fill('');
    line[col['Role'] - 1] = role;
    line[col['Recruiter Email'] - 1] = email;
    line[col['Location'] - 1] = String(r['Location'] || '');
    optional.forEach(name => {
      if (col[name]) line[col[name] - 1] = String(r[name] || '');
    });
    // Status + Date Contacted stay blank -> dailyFollowups drafts them.
    toAppend.push(line);
    added++;
  });
  if (toAppend.length) {
    sh.getRange(lastRow + 1, 1, toAppend.length, width).setValues(toAppend);
  }
  return { added: added, skipped: skipped };
}

/* Return every row's key fields so the app can sync statuses back. */
function pullRows_() {
  const sh = SpreadsheetApp.getActiveSpreadsheet()
      .getSheetByName(CONFIG.sheetName);
  if (!sh) return { error: 'sheet not found: ' + CONFIG.sheetName };
  const col = ensureColumns_(sh);
  const lastRow = sh.getLastRow();
  const out = [];
  if (lastRow >= 2) {
    const data = sh.getRange(2, 1, lastRow - 1, sh.getLastColumn()).getValues();
    const tz = Session.getScriptTimeZone();
    const fmt = v => (Object.prototype.toString.call(v) === '[object Date]')
        ? Utilities.formatDate(v, tz, 'yyyy-MM-dd') : String(v || '');
    data.forEach(r => {
      const email = String(r[col['Recruiter Email'] - 1] || '').trim();
      if (!email) return;
      out.push({
        'Role': String(r[col['Role'] - 1] || ''),
        'Recruiter Email': email,
        'Status': String(r[col['Status'] - 1] || ''),
        'Date Contacted': fmt(r[col['Date Contacted'] - 1]),
        'Reply Detected': col['Reply Detected']
            ? fmt(r[col['Reply Detected'] - 1]) : ''
      });
    });
  }
  return { rows: out };
}

function norm_(s) {
  return String(s || '').trim().toLowerCase().replace(/\s+/g, ' ');
}

function json_(o) {
  return ContentService.createTextOutput(JSON.stringify(o))
      .setMimeType(ContentService.MimeType.JSON);
}
