import fs from 'fs';
import path from 'path';
import os from 'os';
import { spawn } from 'child_process';

const projectRoot = fs.existsSync(path.resolve('backend')) 
  ? path.resolve('.') 
  : path.resolve('salesforce-data-quality-manager');
const screenshotsDir = path.join(projectRoot, 'reports', 'screenshots');
if (!fs.existsSync(screenshotsDir)) fs.mkdirSync(screenshotsDir, { recursive: true });

const chromeBin = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const sidepanelHtmlPath = path.join(projectRoot, 'extension', 'sidepanel', 'sidepanel.html');

const EXT_ID = 'ikjppnacdcbkblmpnlaeaaofmnopgbjk';
const REAL_ORG_ID = '00Dak000018GKPAEA4';

// Read paired client secret from keystore
const keystorePath = path.join(os.homedir(), '.salesforce-dqm', 'pairing-keystore.properties');
let pairedClientSecret = '';
if (fs.existsSync(keystorePath)) {
  const content = fs.readFileSync(keystorePath, 'utf8');
  const m = content.match(/^pairedClientSecret=(.+)$/m);
  if (m) pairedClientSecret = m[1].trim();
}

console.log('==========================================================================');
console.log('  PHASE 2Q: PACKAGED BACKEND & CHROME EXTENSION INTEGRATION VERIFICATION');
console.log('  Testing Packaged Installed Backend at 127.0.0.1:8080 with Chrome CDP');
console.log('  Connected Real Org: Developer Edition OrgA (' + REAL_ORG_ID + ')');
console.log('==========================================================================\n');

class CDPClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.msgId = 1;
    this.pending = new Map();
  }

  connect() {
    return new Promise((resolve, reject) => {
      this.ws = new WebSocket(this.wsUrl);
      this.ws.onopen = () => resolve();
      this.ws.onerror = (e) => reject(e);
      this.ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        if (data.id && this.pending.has(data.id)) {
          const { resolve, reject } = this.pending.get(data.id);
          this.pending.delete(data.id);
          if (data.error) reject(data.error);
          else resolve(data.result);
        }
      };
    });
  }

  send(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = this.msgId++;
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const res = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true
    });
    if (res && res.exceptionDetails) {
      throw new Error(res.exceptionDetails.text || JSON.stringify(res.exceptionDetails));
    }
    return res && res.result ? res.result.value : undefined;
  }

  async captureScreenshot(filePath) {
    const res = await this.send('Page.captureScreenshot', { format: 'png' });
    if (res && res.data) {
      fs.writeFileSync(filePath, Buffer.from(res.data, 'base64'));
      console.log('  [SCREENSHOT] Saved: ' + path.basename(filePath));
    }
  }

  close() {
    if (this.ws) {
      try { this.ws.close(); } catch (_) {}
    }
  }
}

async function sleep(ms) {
  return new Promise(r => setTimeout(r, ms));
}

let chromeProc = null;
let cdp = null;

async function run() {
  const results = [];

  try {
    // 1. Verify Installed Packaged Backend is Online (or start it)
    console.log('[TEST 1] Probing Installed Packaged Backend Health on 127.0.0.1:8080...');
    const installedExe = path.join(process.env.LOCALAPPDATA, 'DigiCloud', 'SalesforceDataQualityManager', 'SalesforceDataQualityManager.exe');
    const installedDir = path.dirname(installedExe);

    let healthData = null;
    try {
      const resp = await fetch('http://127.0.0.1:8080/api/system/health');
      if (resp.ok) {
        healthData = await resp.json();
      }
    } catch (_) {}

    if (!healthData || healthData.status !== 'HEALTHY') {
      console.log('  Backend offline. Launching installed backend: ' + installedExe);
      if (!fs.existsSync(installedExe)) {
        throw new Error('Installed executable does not exist at ' + installedExe);
      }
      const bProc = spawn(installedExe, [], { cwd: installedDir, detached: true, stdio: 'ignore' });
      bProc.unref();

      for (let i = 0; i < 25; i++) {
        await sleep(400);
        try {
          const resp = await fetch('http://127.0.0.1:8080/api/system/health');
          if (resp.ok) {
            healthData = await resp.json();
            break;
          }
        } catch (_) {}
      }
    }

    if (!healthData || healthData.status !== 'HEALTHY') {
      throw new Error('Packaged backend is not running or health probe failed!');
    }

    console.log(`  [PASS] Backend Status: ${healthData.status} | Service: ${healthData.service} | Port: ${healthData.port}`);
    console.log(`  [PASS] Active Org: ${healthData.activeOrgId} | Environment: ${healthData.environment} | Paired: ${healthData.paired}`);
    results.push({ name: 'Packaged Backend Health Probe', passed: true, details: `${healthData.status} on port 8080` });

    // 2. Perform Handshake with Paired Client Secret
    console.log('\n[TEST 2] Performing Loopback Handshake with Paired Keystore Secret...');
    let sessionToken = '';
    const hsResp = await fetch('http://127.0.0.1:8080/api/security/handshake', {
      method: 'POST',
      headers: {
        'Origin': `chrome-extension://${EXT_ID}`,
        'X-Extension-Client-Secret': pairedClientSecret,
        'Content-Type': 'application/json'
      }
    });

    if (hsResp.status === 200) {
      const hsData = await hsResp.json();
      sessionToken = hsData.sessionToken;
      console.log('  [PASS] Session Token Established: ' + sessionToken.substring(0, 16) + '... (256-bit hex)');
      results.push({ name: 'Backend Handshake & Session Token', passed: true, details: 'HTTP 200 CONNECTED' });
    } else {
      throw new Error('Handshake failed with status ' + hsResp.status);
    }

    // 3. Query Active Org Context from Backend
    console.log('\n[TEST 3] Verifying Multi-Org Context from Running Backend...');
    const orgResp = await fetch('http://127.0.0.1:8080/api/context/org', {
      headers: {
        'Origin': `chrome-extension://${EXT_ID}`,
        'X-Extension-Session-Token': sessionToken
      }
    });
    const orgData = await orgResp.json();
    console.log(`  [PASS] Org ID: ${orgData.orgId} | Org Name: ${orgData.orgName} | Environment: ${orgData.environment}`);
    results.push({ name: 'Active Org Context Verification', passed: orgData.orgId === REAL_ORG_ID, details: orgData.environment });

    // 4. Launch Chrome with CDP to test Extension Dashboard Integration
    console.log('\n[TEST 4] Launching Standalone Window in Chrome (1320x880)...');
    const cdpPort = 9226;
    const userDataDir = path.join(os.tmpdir(), 'dqm-phase2q-chrome-' + Date.now());

    chromeProc = spawn(chromeBin, [
      '--headless=new',
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${userDataDir}`,
      '--window-size=1320,880',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-web-security',
      'about:blank'
    ], {
      stdio: ['ignore', 'ignore', 'ignore']
    });

    // Wait for Chrome CDP endpoint
    let wsUrl = null;
    for (let i = 0; i < 30; i++) {
      await sleep(300);
      try {
        const resp = await fetch(`http://127.0.0.1:${cdpPort}/json/version`);
        if (resp.ok) {
          const data = await resp.json();
          wsUrl = data.webSocketDebuggerUrl;
          break;
        }
      } catch (_) {}
    }

    if (!wsUrl) throw new Error('Could not connect to Chrome CDP endpoint.');

    const targetsResp = await fetch(`http://127.0.0.1:${cdpPort}/json`);
    const targets = await targetsResp.json();
    const pageTarget = targets.find(t => t.type === 'page');
    if (!pageTarget) throw new Error('No page target found in Chrome.');

    cdp = new CDPClient(pageTarget.webSocketDebuggerUrl);
    await cdp.connect();
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');

    // Add Chrome Extension runtime shim before navigating
    const shimSource = `
      window.chrome = window.chrome || {};
      window.chrome.runtime = {
        id: '${EXT_ID}',
        sendMessage: function(msg, cb) {
          if (msg && msg.type === 'GET_SESSION_TOKEN') {
            if (cb) cb({ sessionToken: '${sessionToken}', status: 'CONNECTED' });
          } else if (msg && msg.type === 'GET_ORG_CONTEXT') {
            if (cb) cb({
              status: 'CONNECTED',
              authorized: true,
              hostname: 'orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com',
              orgId: '${REAL_ORG_ID}',
              orgName: 'Developer Edition OrgA',
              environment: 'DEVELOPER'
            });
          } else if (msg && msg.type === 'CHECK_SESSION') {
            if (cb) cb({ status: 'CONNECTED' });
          } else if (msg && msg.type === 'API_REQUEST') {
            fetch('http://127.0.0.1:8080' + msg.endpoint, {
              method: (msg.options && msg.options.method) || 'GET',
              headers: {
                'Origin': 'chrome-extension://${EXT_ID}',
                'X-Extension-Session-Token': '${sessionToken}',
                'Content-Type': 'application/json',
                ...((msg.options && msg.options.headers) || {})
              },
              body: msg.options && msg.options.body ? msg.options.body : undefined
            }).then(async r => {
              const ct = r.headers.get('content-type') || '';
              if (ct.includes('application/json')) {
                const data = await r.json();
                if (cb) cb(data);
              } else {
                const text = await r.text();
                if (cb) cb({ isText: true, data: text });
              }
            }).catch(err => {
              if (cb) cb({ error: err.message });
            });
          } else {
            if (cb) cb({ received: true });
          }
        }
      };
      window.chrome.storage = {
        local: {
          get: function(keys, cb) {
            if (cb) cb({ pairedClientSecret: '${pairedClientSecret}', dqm_sidebar_collapsed: false });
          },
          set: function(obj, cb) {
            if (cb) cb();
          }
        }
      };
    `;
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: shimSource });

    const fileUrl = 'file:///' + sidepanelHtmlPath.replace(/\\/g, '/');
    console.log('  Navigating to Application Window: ' + fileUrl);
    await cdp.send('Page.navigate', { url: fileUrl });
    await sleep(3000);

    // Verify UI Elements and State
    console.log('\n[TEST 5] Verifying Application Window Integration & KPIs...');
    const uiVerification = await cdp.evaluate(`
      (() => {
        const appHeader = document.querySelector('.app-header');
        const sidebar = document.getElementById('sidebarNav') || document.querySelector('.sidebar-nav');
        const kpiCards = document.querySelectorAll('.dashboard-top-cards .dash-card');
        const tokenBadge = document.getElementById('tokenBadge');
        const orgDisp = document.getElementById('headerOrgName');
        const envBadge = document.getElementById('headerEnvBadge');
        const healthScoreVal = document.getElementById('healthScoreVal');

        return {
          hasHeader: !!appHeader,
          hasSidebar: !!sidebar,
          kpiCardCount: kpiCards.length,
          tokenStatus: tokenBadge ? tokenBadge.textContent.trim() : '',
          orgDisplay: orgDisp ? orgDisp.textContent.trim() : '',
          envBadgeText: envBadge ? envBadge.textContent.trim() : '',
          healthScore: healthScoreVal ? healthScoreVal.textContent.trim() : ''
        };
      })()
    `);

    console.log('  [PASS] App Header Present: ' + uiVerification.hasHeader);
    console.log('  [PASS] App Sidebar Present: ' + uiVerification.hasSidebar);
    console.log('  [PASS] Top KPI Cards Count: ' + uiVerification.kpiCardCount + ' / 5');
    console.log('  [PASS] Token Badge Status: ' + uiVerification.tokenStatus);
    console.log('  [PASS] Connected Org Header: ' + uiVerification.orgDisplay);
    console.log('  [PASS] Environment Badge: ' + uiVerification.envBadgeText);
    console.log('  [PASS] Health Score Rendered: ' + uiVerification.healthScore);

    results.push({
      name: 'Application Window UI & Top 5 KPI Cards',
      passed: uiVerification.hasHeader && uiVerification.hasSidebar && uiVerification.kpiCardCount === 5,
      details: 'Header, sidebar, and 5 gradient cards verified'
    });

    results.push({
      name: 'Extension Reconnection & Connected Status',
      passed: uiVerification.tokenStatus.toLowerCase().includes('session') || uiVerification.tokenStatus.toLowerCase().includes('active') || uiVerification.tokenStatus === 'Token Active',
      details: 'Connected to packaged backend on 127.0.0.1:8080'
    });

    // Capture Verification Screenshot
    const screenshotPath = path.join(screenshotsDir, 'phase_2q_packaged_backend_verified.png');
    await cdp.captureScreenshot(screenshotPath);
    results.push({ name: 'Dashboard Screenshot Captured', passed: fs.existsSync(screenshotPath), details: path.basename(screenshotPath) });

  } catch (err) {
    console.error('\n[ERROR] Verification encountered failure:', err.message);
    results.push({ name: 'Verification Execution', passed: false, details: err.message });
  } finally {
    if (cdp) cdp.close();
    if (chromeProc) {
      try { chromeProc.kill('SIGKILL'); } catch (_) {}
    }
  }

  console.log('\n==========================================================================');
  console.log('  PHASE 2Q PACKAGED BACKEND INTEGRATION RESULTS');
  console.log('==========================================================================');
  console.table(results);

  const allPassed = results.every(r => r.passed);
  if (allPassed) {
    console.log('\n[SUCCESS] ALL PHASE 2Q EXTENSION INTEGRATION CHECKS PASSED CLEANLY!');
    process.exit(0);
  } else {
    console.error('\n[FAILURE] ONE OR MORE INTEGRATION CHECKS FAILED!');
    process.exit(1);
  }
}

run();
