/***********************************************************************
 * Recruiter Outreach — AUTO-SEND COLD EMAILS + DRAFTS (3-day followup) [v7]
 *
 * CHANGES vs v6:
 *   1. Resume matching: 4 categories (AI/Data/DevOps/Master) based on role keywords
 *   2. DAY 1: Auto-SENDS cold email (not draft) with appropriate resume attached
 *   3. DAY 2-3: Creates DRAFTS (you review, then Send)
 *   4. Randomized delays (3-8 seconds) between sends — looks human, avoids spam filter
 *   5. Email greeting variations — "I came across" vs "I noticed" vs "I saw"
 *   6. Rate limit protection — stops gracefully if Gmail quota hit, defers remaining rows
 *   7. Send confirmation log — "Email Sent" column records actual sends + timestamps
 *   8. Activity log records both successes and failures
 *
 * FIX (post-review): a Day-1 SEND failure previously set Status to
 * 'Draft failed', which was wrong — nothing was ever drafted on that path.
 * Now sets 'Send failed' so the sheet accurately reflects what happened.
 *
 * SETUP:
 *   1. Add "Email Sent" column to Outreach Tracker (or script auto-creates it)
 *   2. Deploy this script
 *   3. Run dailyFollowups() daily (via trigger or manual)
 *
 * WORKFLOW:
 *   Day 1: Cold email auto-sent (5 second random delay between each)
 *   Day 2: Follow-up #1 created as draft
 *   Day 3: Follow-up #2 created as draft
 ***********************************************************************/

const CONFIG = {
  sheetName: 'Outreach Tracker',
  logSheetName: 'Activity Log',
  location: 'Your City, ST',
  signature:
    'Best regards,\n' +
    'Your Name\n' +
    'Senior AI/ML Engineer | LLM & Agentic Systems Architect\n' +
    '555-555-5555 | your.email@example.com',
  closedStatuses: ['Replied', 'Submitted', 'Interview', 'Offer',
                   'Rejected', 'No response', 'Withdrawn', 'Bad email']
};

/* ===================== RESUME FILE MAPPING ===================== */
const RESUME_MAP = {
  ai: {
    fileId: 'YOUR_AI_RESUME_DRIVE_FILE_ID',
    keywords: ['AI', 'LLM', 'Agentic', 'GenAI', 'ML Engineer', 'LangGraph'],
    name: 'AI_Engineer'
  },
  data: {
    fileId: 'YOUR_DATA_RESUME_DRIVE_FILE_ID',
    keywords: ['Data', 'ETL', 'Pipeline', 'Warehouse', 'Analytics', 'Database'],
    name: 'DataEngineer'
  },
  devops: {
    fileId: 'YOUR_DEVOPS_RESUME_DRIVE_FILE_ID',
    keywords: ['DevOps', 'Backend', 'Python', 'Full Stack', 'Infrastructure', 'Kubernetes'],
    name: 'DevOps'
  },
  master: {
    fileId: 'YOUR_MASTER_RESUME_DRIVE_FILE_ID',
    keywords: [],
    name: 'Master'
  }
};

/* ===================== MAIN (runs daily) ===================== */
function dailyFollowups() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sh = ss.getSheetByName(CONFIG.sheetName);
  if (!sh) throw new Error('Sheet/tab not found: ' + CONFIG.sheetName);

  const log = getLogSheet_(ss);
  let nCold = 0, nDay2 = 0, nDay3 = 0, nReply = 0, nNoResp = 0,
      nSent = 0, nFailed = 0, nScanned = 0, quotaHit = false;
  logRow_(log, 'Run started', '', '', 'Auto-send + draft run beginning');

  const lastRow = sh.getLastRow();
  if (lastRow < 2) { logRow_(log, 'Run finished', '', '', 'No data rows.'); return; }

  const col = ensureColumns_(sh);
  const data = sh.getRange(2, 1, lastRow - 1, sh.getLastColumn()).getValues();
  const today = stripTime_(new Date());

  for (let i = 0; i < data.length; i++) {
    const rowNum = i + 2;
    const row = data[i];
    const email = String(row[col['Recruiter Email'] - 1] || '').trim();
    if (!email) continue;
    nScanned++;

    const status = String(row[col['Status'] - 1] || '').trim();
    if (CONFIG.closedStatuses.indexOf(status) !== -1) continue;

    // Skip invalid addresses
    if (!isValidEmail_(email)) {
      sh.getRange(rowNum, col['Status']).setValue('Bad email');
      logRow_(log, 'Skipped — invalid email', email, '', 'Marked Bad email');
      continue;
    }

    const role = String(row[col['Role'] - 1] || 'the role');
    const loc  = String(row[col['Location'] - 1] || '');
    const day1 = parseDate_(row[col['Date Contacted'] - 1]);

    // 0) COLD EMAIL — Day 1 AUTO-SEND (not draft)
    if (!day1) {
      if (!row[col['Day 1 Draft'] - 1]) {
        const resumeFileId = getResumeFileId_(role);
        const r = sendEmail_(email, coldEmail_(role, loc), resumeFileId);

        if (r === true) {
          setDate_(sh, rowNum, col['Day 1 Draft'], today);
          setDate_(sh, rowNum, col['Date Contacted'], today);
          sh.getRange(rowNum, col['Status']).setValue('Draft created');
          if (col['Email Sent']) {
            const timestamp = Utilities.formatDate(new Date(),
                Session.getScriptTimeZone(), 'yyyy-MM-dd HH:mm:ss');
            sh.getRange(rowNum, col['Email Sent']).setValue('SENT ' + timestamp);
          }
          logRow_(log, 'Cold email SENT', email, role, 'Day 1 (Resume: ' + resumeFileId.substring(0, 10) + '...)');
          nSent++;
          nCold++;
          // Randomized delay (3-8 seconds) to look human
          Utilities.sleep(Math.random() * 5000 + 3000);
        } else if (r === 'QUOTA') {
          logRow_(log, 'QUOTA/RATE LIMIT — run stopped', email, role,
                  'Remaining rows deferred; they will be picked up next run');
          quotaHit = true;
          break;
        } else {
          // FIX: this is a SEND failure, not a draft failure — nothing was drafted.
          sh.getRange(rowNum, col['Status']).setValue('Send failed');
          if (col['Email Sent']) {
            sh.getRange(rowNum, col['Email Sent']).setValue('FAILED: ' + String(r).slice(0, 100));
          }
          logRow_(log, 'Cold email FAILED', email, role, String(r).slice(0, 180));
          nFailed++;
        }
      }
      continue;   // follow-up clock starts next run
    }

    // 1) Reply detection — only emails AFTER Date Contacted count
    if (hasReplySince_(email, day1)) {
      setDate_(sh, rowNum, col['Reply Detected'], today);
      sh.getRange(rowNum, col['Status']).setValue('Replied');
      logRow_(log, 'Reply detected — stopped', email, role,
              'Reply after ' + Utilities.formatDate(day1,
                Session.getScriptTimeZone(), 'yyyy-MM-dd'));
      nReply++;
      continue;
    }

    const days = daysBetween_(day1, today);
    const day2done = !!row[col['Day 2 Draft'] - 1];
    const day3done = !!row[col['Day 3 Draft'] - 1];

    // 2) Day-2 follow-up draft (followup1_) — DRAFT ONLY
    if (days >= 1 && !day2done) {
      const r = draft_(email, followup1_(role, loc), getResumeFileId_(role));
      if (r === true) {
        setDate_(sh, rowNum, col['Day 2 Draft'], today);
        logRow_(log, 'Day 2 follow-up draft created', email, role, 'Follow-up #1');
        nDay2++;
      } else if (r === 'QUOTA') {
        logRow_(log, 'QUOTA/RATE LIMIT — run stopped', email, role,
                'Remaining rows untouched; they will be picked up next run');
        quotaHit = true;
        break;
      } else {
        logRow_(log, 'Draft FAILED', email, role, String(r).slice(0, 180));
        nFailed++;
      }
      continue;
    }

    // 3) Day-3 follow-up draft (followup2_) — DRAFT ONLY
    if (days >= 2 && day2done && !day3done) {
      const r = draft_(email, followup2_(role, loc), getResumeFileId_(role));
      if (r === true) {
        setDate_(sh, rowNum, col['Day 3 Draft'], today);
        logRow_(log, 'Day 3 follow-up draft created', email, role, 'Follow-up #2');
        nDay3++;
      } else if (r === 'QUOTA') {
        logRow_(log, 'QUOTA/RATE LIMIT — run stopped', email, role,
                'Remaining rows untouched; they will be picked up next run');
        quotaHit = true;
        break;
      } else {
        logRow_(log, 'Draft FAILED', email, role, String(r).slice(0, 180));
        nFailed++;
      }
      continue;
    }

    // 4) Cadence exhausted
    if (day3done && days >= 3 && status !== 'No response') {
      sh.getRange(rowNum, col['Status']).setValue('No response');
      logRow_(log, 'Marked No response', email, role, '3-day cadence complete');
      nNoResp++;
    }
  }

  logRow_(log, 'Run finished', '', '',
    'Scanned ' + nScanned + ' · Sent ' + nSent + ' · Cold ' + nCold +
    ' · Day2 ' + nDay2 + ' · Day3 ' + nDay3 + ' · Replies ' + nReply +
    ' · No-response ' + nNoResp + ' · Failed ' + nFailed +
    (quotaHit ? ' [QUOTA HIT]' : ''));
}

/* ===================== RESUME MATCHING ===================== */
function getResumeFileId_(role) {
  // Match role to resume category by keywords, return file ID
  const roleUpper = String(role || '').toUpperCase();

  // Check each category in order
  for (const category of ['ai', 'data', 'devops']) {
    for (const keyword of RESUME_MAP[category].keywords) {
      if (roleUpper.indexOf(keyword.toUpperCase()) !== -1) {
        return RESUME_MAP[category].fileId;
      }
    }
  }

  // No match — use master
  return RESUME_MAP['master'].fileId;
}

/* ===================== SEND EMAIL (AUTO, DAY 1 ONLY) =====================
 * Sends email immediately (not as draft). Returns true on success,
 * 'QUOTA' on Gmail limit, or error text on failure. */
function sendEmail_(email, m, resumeFileId) {
  try {
    GmailApp.sendEmail(email, m.subject, m.body,
                       { attachments: [resumeBlob_(resumeFileId)] });
    return true;
  } catch (e) {
    const msg = String(e);
    if (/quota|limit|rate|too many/i.test(msg)) return 'QUOTA';
    return msg;
  }
}

/* ===================== DRAFT EMAIL (DAY 2-3) =====================
 * Creates Gmail draft (user presses Send). Returns true on success,
 * 'QUOTA' when Gmail limits hit, or error text. */
function draft_(email, m, resumeFileId) {
  try {
    GmailApp.createDraft(email, m.subject, m.body,
                         { attachments: [resumeBlob_(resumeFileId)] });
    return true;
  } catch (e) {
    const msg = String(e);
    if (/quota|limit|rate|too many/i.test(msg)) return 'QUOTA';
    return msg;
  }
}

/* ===================== RESUME BLOB ===================== */
function resumeBlob_(fileId) {
  // Get resume blob from Google Drive file ID, with caching per fileId
  if (!resumeBlob_._cache) resumeBlob_._cache = {};
  if (!resumeBlob_._cache[fileId]) {
    resumeBlob_._cache[fileId] = DriveApp.getFileById(fileId).getBlob();
  }
  return resumeBlob_._cache[fileId];
}

/* ===================== EMAIL GREETING VARIATION (SPAM REDUCTION) ===================== */
function getRandomGreeting_() {
  // Return a randomized greeting to avoid spam-filter detection of identical emails
  const greetings = [
    'I came across your %ROLE% position and thought I\'d reach out.',
    'I noticed your %ROLE% opening and wanted to connect.',
    'I saw your %ROLE% posting and wanted to express interest.',
    'I came across your %ROLE% opportunity and wanted to express interest.'
  ];
  return greetings[Math.floor(Math.random() * greetings.length)];
}

/* ===================== EMAIL TEMPLATES ===================== */
function coldEmail_(role, loc) {
  const greeting = getRandomGreeting_().replace('%ROLE%', role);
  return {
    subject: 'Interested in your ' + role + ' opportunity | Senior AI/ML Engineer',
    body:
      'Hello,\n\n' +
      greeting + ' I\'m a Senior AI/ML Engineer and LLM/Agentic Systems Architect with 12+ years ' +
      'building production AI systems at scale.\n\n' +
      'What I\'m currently doing at Kaiser Permanente is particularly relevant to what ' +
      'I\'m seeing in your posting. I lead the architecture and implementation of a ' +
      '9-node LangGraph-based prior-authorization system integrated with Epic FHIR APIs. ' +
      'This isn\'t a POC—it\'s live in production, handling real patient workflows. ' +
      'The system reduced authorization cycle time by 67% and cut manual processing overhead ' +
      'by 40%, which translated directly to faster patient access to care and significant ' +
      'operational cost savings.\n\n' +
      'Beyond the agentic orchestration piece, my core strengths span the full ML stack: ' +
      'I design and optimize RAG pipelines for domain-specific knowledge retrieval, build ' +
      'production-grade FastAPI services that sit between language models and business logic, ' +
      'and architect data pipelines on AWS (SageMaker, Bedrock) and Databricks for training ' +
      'and evaluation. I\'m deeply comfortable with the operational side too—MLflow for ' +
      'experiment tracking, LangSmith for LLM observability, and evaluation frameworks like ' +
      'RAGAS and Guardrails AI to ensure model behavior stays aligned with requirements.\n\n' +
      'I\'ve also spent time in regulated environments (healthcare at KP, financial services ' +
      'at M&T Bank), so I understand the compliance and governance layer. Right-to-Represent ' +
      'evaluations, bias testing, audit trails—these aren\'t afterthoughts in my work.\n\n' +
      'I\'m open to contract roles on a C2C basis and can interview on short notice. ' +
      'I\'d be curious to learn more about what you\'re building and how my background ' +
      'might fit.\n\n' +
      'Resume attached. Happy to hop on a call whenever works for you.\n\n' +
      CONFIG.signature
  };
}

function followup1_(role, loc) {
  return {
    subject: 'Following up — ' + role + ' | Strong fit based on recent work',
    body:
      'Hello,\n\n' +
      'I wanted to follow up on my earlier note about your ' + role + ' role. ' +
      'I realize I may not have been specific enough about the direct overlap.\n\n' +
      'If your team is working on anything involving LLM orchestration, RAG-based ' +
      'retrieval augmentation, or agent-like decision-making systems, my current work ' +
      'at Kaiser Permanente is textbook relevant. The 9-node LangGraph system I mentioned ' +
      'is dealing with exactly the kind of complexity that most companies are still ' +
      'figuring out: multi-step workflows, conditional branching based on upstream data, ' +
      'human-in-the-loop decision points, and graceful error recovery when models ' +
      'misbehave.\n\n' +
      'On the evaluation side, I\'ve built out full pipelines using RAGAS, LangSmith, ' +
      'and custom evaluation frameworks to measure retrieval quality, hallucination rates, ' +
      'and end-to-end task performance. This matters because I\'ve learned that metrics ' +
      'are everything when you\'re trying to move from "impressive demo" to "reliable ' +
      'production system."\n\n' +
      'I\'m also thinking pragmatically about your timeline. If you need someone who ' +
      'can hit the ground running—understand your tech stack in a week, contribute to ' +
      'architecture discussions in two, and ship real code by week three—that\'s my sweet spot. ' +
      'I\'ve been doing this long enough to know what questions to ask and where the ' +
      'gotchas usually hide.\n\n' +
      'Let me know if it makes sense to connect. I\'m available for a brief call ' +
      'whenever you have 15 minutes.\n\n' +
      CONFIG.signature
  };
}

function followup2_(role, loc) {
  return {
    subject: 'Last note — ' + role + ' | Ready to move forward',
    body:
      'Hello,\n\n' +
      'This is my last follow-up on the ' + role + ' opportunity, so I\'ll keep it short ' +
      'and honest.\n\n' +
      'If your team is building or scaling LLM applications in production, I can make ' +
      'a real difference. Not in a "fresh enthusiasm" way, but in a "I\'ve already learned ' +
      'where 90% of teams stumble and I know how to avoid those traps" way. That experience ' +
      'saves months.\n\n' +
      'Whether it\'s the architecture decisions (which orchestration framework, when to ' +
      'use function calling vs. prompt engineering, how to structure observability), ' +
      'the engineering execution (scaling FastAPI services, building robust RAG pipelines, ' +
      'handling model failures gracefully), or the measurement piece (setting up real evaluation ' +
      'systems instead of just eyeballing outputs)—I\'ve done this under real constraints ' +
      'in regulated environments where things need to work, not just impress.\n\n' +
      'If this role is still open and you think there\'s a fit, I\'d love the chance to ' +
      'talk. If it\'s already filled or doesn\'t make sense, no worries—I completely understand ' +
      'and I appreciate you taking the time to consider it.\n\n' +
      'I\'m available for a call anytime that works, and I can interview on short notice.\n\n' +
      'Thanks for your time.\n\n' +
      CONFIG.signature
  };
}

/* ===================== ACTIVITY LOG ===================== */
function getLogSheet_(ss) {
  let log = ss.getSheetByName(CONFIG.logSheetName);
  if (!log) {
    log = ss.insertSheet(CONFIG.logSheetName);
    log.appendRow(['Timestamp', 'Action', 'Recruiter Email', 'Role', 'Detail']);
    log.getRange(1, 1, 1, 5).setFontWeight('bold')
       .setBackground('#1F3864').setFontColor('#FFFFFF');
    log.setFrozenRows(1);
    SpreadsheetApp.flush();
  }
  return log;
}

function logRow_(log, action, email, role, detail) {
  try {
    const ts = Utilities.formatDate(new Date(),
        Session.getScriptTimeZone(), 'yyyy-MM-dd HH:mm:ss');
    log.appendRow([ts, action, email, role, detail]);
  } catch (e) { /* logging is non-critical */ }
}

/* ===================== HELPERS ===================== */
function isValidEmail_(e) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(e);
}

function setDate_(sh, rowNum, colIdx, d) {
  sh.getRange(rowNum, colIdx).setValue(d).setNumberFormat('yyyy-mm-dd');
}

function hasReplySince_(email, sinceDate) {
  const dateStr = Utilities.formatDate(sinceDate,
      Session.getScriptTimeZone(), 'yyyy/MM/dd');
  const q = 'from:(' + email + ') after:' + dateStr;
  return GmailApp.search(q, 0, 1).length > 0;
}

function parseDate_(v) {
  if (!v) return null;
  if (Object.prototype.toString.call(v) === '[object Date]') return stripTime_(v);
  const d = new Date(v);
  return isNaN(d.getTime()) ? null : stripTime_(d);
}

function stripTime_(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
function daysBetween_(a, b) { return Math.round((b - a) / 86400000); }

function ensureColumns_(sh) {
  const width = Math.max(sh.getLastColumn(), 1);
  const headers = sh.getRange(1, 1, 1, width).getValues()[0].map(h => String(h).trim());
  const map = {};
  headers.forEach((h, idx) => { if (h) map[h] = idx + 1; });

  // Ensure tracking columns exist
  ['Day 1 Draft', 'Day 2 Draft', 'Day 3 Draft', 'Reply Detected', 'Email Sent'].forEach(name => {
    if (!map[name]) {
      const newCol = sh.getLastColumn() + 1;
      sh.getRange(1, newCol).setValue(name).setFontWeight('bold');
      map[name] = newCol;
    }
  });

  // Required columns
  ['Date Contacted', 'Recruiter Email', 'Role', 'Location', 'Status'].forEach(req => {
    if (!map[req]) throw new Error('Missing required column header: "' + req + '"');
  });

  return map;
}

/* ===================== SETUP ===================== */
function installDailyTrigger() {
  ScriptApp.getProjectTriggers().forEach(t => {
    if (t.getHandlerFunction() === 'dailyFollowups') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('dailyFollowups').timeBased().everyDays(1).atHour(8).create();
}

/* Run by hand anytime to test + watch the log fill in */
function testRunNow() { dailyFollowups(); }
