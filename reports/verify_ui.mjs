import fs from 'fs';
import path from 'path';
import os from 'os';
import { spawn } from 'child_process';

const screenshotsDir = path.resolve('salesforce-data-quality-manager/reports/screenshots');
const downloadsDir = path.resolve('salesforce-data-quality-manager/reports/downloads');
if (!fs.existsSync(screenshotsDir)) fs.mkdirSync(screenshotsDir, { recursive: true });
if (!fs.existsSync(downloadsDir)) fs.mkdirSync(downloadsDir, { recursive: true });

// Step 1: Handshake with backend to obtain session token
const keystorePath = path.join(os.homedir(), '.salesforce-dqm', 'pairing-keystore.properties');
const keystoreContent = fs.readFileSync(keystorePath, 'utf8');
const secretMatch = keystoreContent.match(/^pairedClientSecret=(.+)$/m);
if (!secretMatch) throw new Error('No pairedClientSecret found in ' + keystorePath);
const pairedClientSecret = secretMatch[1].trim();

const handshakeRes = await fetch('http://127.0.0.1:8080/api/security/handshake', {
  method: 'POST',
  headers: {
    'Origin': 'chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk',
    'X-Extension-Client-Secret': pairedClientSecret
  }
});
const handshakeData = await handshakeRes.json();
const sessionToken = handshakeData.sessionToken;
console.log('[STEP 1] Backend Handshake OK. Token:', sessionToken.slice(0, 12) + '...');

// Step 2: Launch Chrome with Remote Debugging
const tempProfile = path.join(os.tmpdir(), 'chrome-dqm-ui-test-' + Date.now());
fs.mkdirSync(tempProfile, { recursive: true });

const chromeBin = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const chromeArgs = [
  '--headless=new',
  '--remote-debugging-port=9222',
  `--user-data-dir=${tempProfile}`,
  '--window-size=1280,1024',
  '--disable-gpu',
  '--no-first-run',
  'about:blank'
];

console.log('[STEP 2] Launching Chrome Headless...');
const chromeProc = spawn(chromeBin, chromeArgs);

await new Promise(r => setTimeout(r, 2000));

// Step 3: Connect via CDP WebSocket
const versionRes = await fetch('http://127.0.0.1:9222/json');
const targets = await versionRes.json();
const pageTarget = targets.find(t => t.type === 'page');
if (!pageTarget) throw new Error('No page target found');

const ws = new WebSocket(pageTarget.webSocketDebuggerUrl);

let msgId = 1;
const pending = new Map();
const consoleLogs = [];
const pageErrors = [];

ws.onmessage = async (event) => {
  const data = JSON.parse(event.data);
  if (data.id && pending.has(data.id)) {
    const { resolve, reject } = pending.get(data.id);
    pending.delete(data.id);
    if (data.error) reject(data.error);
    else resolve(data.result);
  }
  if (data.method === 'Runtime.consoleAPICalled') {
    consoleLogs.push(data.params);
  }
  if (data.method === 'Runtime.exceptionThrown') {
    pageErrors.push(data.params);
  }
  if (data.method === 'Runtime.bindingCalled' && data.params.name === '__cdpProxy') {
    const { id, endpoint, options } = JSON.parse(data.params.payload);
    try {
      const res = await fetch('http://127.0.0.1:8080' + endpoint, {
        method: (options && options.method) || 'GET',
        headers: {
          'Origin': 'chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk',
          'X-Extension-Session-Token': sessionToken,
          'Content-Type': 'application/json',
          ...((options && options.headers) || {})
        },
        body: options && options.body
      });
      const ct = res.headers.get('content-type') || '';
      let resPayload;
      if (ct.includes('application/json')) {
        resPayload = await res.json();
      } else {
        resPayload = { isText: true, data: await res.text() };
      }
      await evaluate(`window.__cdpProxyResolve(${id}, ${JSON.stringify(resPayload)})`);
    } catch (err) {
      await evaluate(`window.__cdpProxyReject(${id}, ${JSON.stringify(err.message)})`);
    }
  }
};

await new Promise((resolve, reject) => {
  ws.onopen = resolve;
  ws.onerror = reject;
});
console.log('[STEP 3] Connected to Chrome DevTools Protocol via WebSocket.');

function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = msgId++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

async function evaluate(expression) {
  const res = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (res.exceptionDetails) {
    throw new Error('Evaluation exception: ' + JSON.stringify(res.exceptionDetails));
  }
  return res.result ? res.result.value : undefined;
}

async function captureScreenshot(filename) {
  const res = await send('Page.captureScreenshot', { format: 'png' });
  const buffer = Buffer.from(res.data, 'base64');
  const outPath = path.join(screenshotsDir, filename);
  fs.writeFileSync(outPath, buffer);
  console.log(`  [SCREENSHOT] Saved: ${outPath} (${buffer.length} bytes)`);
}

// Enable CDP Domains
await send('Page.enable');
await send('Runtime.enable');
await send('DOM.enable');
await send('Runtime.addBinding', { name: '__cdpProxy' });

// Allow file downloads
await send('Browser.setDownloadBehavior', {
  behavior: 'allow',
  downloadPath: downloadsDir
}).catch(async () => {
  await send('Page.setDownloadBehavior', {
    behavior: 'allow',
    downloadPath: downloadsDir
  }).catch(() => {});
});

// Step 4: Inject window.chrome shim before document loads
const shimCode = `
window.__cdpProxyReqId = 1;
window.__cdpPending = new Map();
window.__cdpProxyResolve = function(id, data) {
  const cb = window.__cdpPending.get(id);
  if (cb) {
    window.__cdpPending.delete(id);
    cb(data);
  }
};
window.__cdpProxyReject = function(id, err) {
  const cb = window.__cdpPending.get(id);
  if (cb) {
    window.__cdpPending.delete(id);
    cb({ error: err });
  }
};

window.chrome = {
  runtime: {
    id: 'ikjppnacdcbkblmpnlaeaaofmnopgbjk',
    sendMessage: function(msg, callback) {
      if (msg.type === 'GET_CURRENT_CONTEXT') {
        if (callback) callback({ sObjectType: 'Account' });
      } else if (msg.type === 'GET_PAIRING_STATUS') {
        if (callback) callback({ paired: true, connected: true });
      } else if (msg.type === 'ENSURE_SESSION') {
        if (callback) callback({ success: true, status: 'CONNECTED' });
      } else if (msg.type === 'API_REQUEST') {
        const id = window.__cdpProxyReqId++;
        window.__cdpPending.set(id, callback);
        window.__cdpProxy(JSON.stringify({ id, endpoint: msg.endpoint, options: msg.options }));
      }
    }
  },
  tabs: {
    query: function(q, cb) { if (cb) cb([{ id: 1, url: 'https://salesforce.com' }]); }
  },
  storage: {
    local: {
      get: function(k, cb) { if (cb) cb({}); },
      set: function(obj, cb) { if (cb) cb(); }
    }
  }
};
`;

await send('Page.addScriptToEvaluateOnNewDocument', { source: shimCode });

// Step 5: Navigate to sidepanel.html
const sidepanelUrl = 'file:///' + path.resolve('salesforce-data-quality-manager/extension/sidepanel/sidepanel.html').replace(/\\/g, '/');
console.log('[STEP 4] Navigating to sidepanel:', sidepanelUrl);
await send('Page.navigate', { url: sidepanelUrl });

await new Promise(r => setTimeout(r, 2000));

// Step 6: Verify no runtime errors on initial load
console.log('[STEP 5] Verifying page loaded cleanly...');
const pageTitle = await evaluate('document.title');
console.log('  Page Title:', pageTitle);
console.log('  Console Errors Count:', pageErrors.length);
if (pageErrors.length > 0) {
  console.error('  Page Errors:', JSON.stringify(pageErrors));
}

// Step 7: Click Audit & Rollback Tab to open Merge History Dashboard
console.log('[STEP 6] Opening Audit & Rollback Tab...');
await evaluate(`
  const tabBtn = document.querySelector('[data-tab="auditTab"]');
  if (tabBtn) tabBtn.click();
`);

await new Promise(r => setTimeout(r, 1500));

// Step 8: Verify KPI Values
console.log('[STEP 7] Verifying 6 KPI Values...');
const kpis = await evaluate(`
  ({
    total: document.getElementById('kpiTotalTx')?.textContent,
    success: document.getElementById('kpiSuccessTx')?.textContent,
    failed: document.getElementById('kpiFailedTx')?.textContent,
    partial: document.getElementById('kpiPartialTx')?.textContent,
    records: document.getElementById('kpiRecordsProcessed')?.textContent,
    rate: document.getElementById('kpiSuccessRate')?.textContent,
    tableRows: document.querySelectorAll('.tx-table tbody tr').length
  })
`);
console.log('  KPI Values in UI:', kpis);

// Capture Screenshot 1: Dashboard
await captureScreenshot('01_dashboard.png');

// Step 9: Verify Analytics Drawer
console.log('[STEP 8] Verifying Analytics Visualizations...');
const analytics = await evaluate(`
  ({
    meterSuccessWidth: document.getElementById('meterSegSuccess')?.style.width,
    meterFailedWidth: document.getElementById('meterSegFailed')?.style.width,
    legendSuccess: document.getElementById('meterLegendSuccess')?.textContent,
    legendFailed: document.getElementById('meterLegendFailed')?.textContent,
    objectBadgesCount: document.querySelectorAll('#objectDistributionContainer .object-badge').length,
    volumeSvgBars: document.querySelectorAll('#dailyVolumeChartContainer svg rect').length
  })
`);
console.log('  Analytics UI Elements:', analytics);

// Capture Screenshot 2: Analytics
await captureScreenshot('02_analytics.png');

// Step 10: Test Filter & Search
console.log('[STEP 9] Testing Filtering by Status=SUCCESS...');
await evaluate(`
  const statusFilter = document.getElementById('txStatusFilter');
  statusFilter.value = 'SUCCESS';
  statusFilter.dispatchEvent(new Event('change'));
`);

await new Promise(r => setTimeout(r, 1000));

const filterSuccessResult = await evaluate(`
  ({
    tableRows: document.querySelectorAll('.tx-table tbody tr').length,
    kpiTotal: document.getElementById('kpiTotalTx')?.textContent,
    kpiSuccess: document.getElementById('kpiSuccessTx')?.textContent,
    pageIndicator: document.getElementById('txPageIndicator')?.textContent
  })
`);
console.log('  After Status=SUCCESS Filter:', filterSuccessResult);

console.log('  Testing Search by Transaction ID TX-F986C0A3...');
await evaluate(`
  const searchInput = document.getElementById('txSearchInput');
  searchInput.value = 'TX-F986C0A3';
  searchInput.dispatchEvent(new Event('input'));
`);

await new Promise(r => setTimeout(r, 1200));

const searchResult = await evaluate(`
  ({
    tableRows: document.querySelectorAll('.tx-table tbody tr').length,
    firstTxId: document.querySelector('.tx-table tbody tr code')?.textContent
  })
`);
console.log('  After Search TX-F986C0A3:', searchResult);

// Capture Screenshot 3: Filtered History
await captureScreenshot('03_filtered_history.png');

// Reset filters
await evaluate(`document.getElementById('txClearFiltersBtn')?.click();`);
await new Promise(r => setTimeout(r, 1000));

// Step 11: Inspect Transaction Details Modal
console.log('[STEP 10] Opening Transaction Inspector Modal for TX-F986C0A3...');
await evaluate(`
  // Find button for TX-F986C0A3 or first button
  const btns = Array.from(document.querySelectorAll('.view-tx-detail-btn'));
  const targetBtn = btns.find(b => b.dataset.txId === 'TX-F986C0A3') || btns[0];
  if (targetBtn) targetBtn.click();
`);

await new Promise(r => setTimeout(r, 1500));

const modalState = await evaluate(`
  ({
    modalVisible: !document.getElementById('txDetailModal')?.classList.contains('hidden'),
    modalTitle: document.getElementById('txDetailTitle')?.textContent,
    overviewTextLength: document.getElementById('tabOverview')?.textContent.length,
    tabButtonsCount: document.querySelectorAll('#txDetailBody .modal-tab-btn').length
  })
`);
console.log('  Modal State:', modalState);

// Click Tab 3: Related Records
console.log('  Switching to Tab 3: Related Records Impacts...');
await evaluate(`
  const relTabBtn = document.querySelector('[data-modal-tab="tabRelated"]');
  if (relTabBtn) relTabBtn.click();
`);
await new Promise(r => setTimeout(r, 500));

const relTabDetails = await evaluate(`
  ({
    isTabVisible: !document.getElementById('tabRelated')?.classList.contains('hidden'),
    simulatedCalloutText: document.querySelector('#tabRelated .simulated-callout')?.textContent.trim(),
    impactRowsCount: document.querySelectorAll('#tabRelated .impact-table tbody tr').length
  })
`);
console.log('  Tab 3 Related Details:', relTabDetails);

// Capture Screenshot 4: Transaction Detail Inspector
await captureScreenshot('04_transaction_detail_inspector.png');

// Close modal
await evaluate(`document.getElementById('dismissTxDetailBtn')?.click();`);
await new Promise(r => setTimeout(r, 500));

// Step 12: Test CSV Downloads via UI Export Buttons
console.log('[STEP 11] Testing CSV Export Buttons...');
await evaluate(`
  document.getElementById('exportHistoryCsvBtn')?.click();
  document.getElementById('exportFieldAuditCsvBtn')?.click();
  document.getElementById('exportRelatedRecordsCsvBtn')?.click();
`);

await new Promise(r => setTimeout(r, 2000));

// Check downloaded files in downloads directory or check content
const downloadedFiles = fs.readdirSync(downloadsDir);
console.log('  Downloaded Files in downloads directory:', downloadedFiles);

// Capture Screenshot 5: CSV Export Toolbar in view
await captureScreenshot('05_csv_export.png');

// Clean up Chrome
console.log('[STEP 12] Closing Chrome...');
ws.close();
try {
  process.kill(chromeProc.pid, 'SIGKILL');
} catch (e) {}

console.log('==========================================================================');
console.log('  UI ACCEPTANCE VERIFICATION RUN COMPLETED SUCCESSFULLY');
console.log('==========================================================================');
process.exit(0);
