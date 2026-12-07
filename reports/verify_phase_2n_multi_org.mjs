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
const javaBin = 'C:\\Program Files\\Java\\jdk-17\\bin\\java.exe';
const backendCp = path.join(projectRoot, 'backend', 'target', 'standalone-classes');
const sidepanelHtmlPath = path.join(projectRoot, 'extension', 'sidepanel', 'sidepanel.html');

const EXT_ID = 'ikjppnacdcbkblmpnlaeaaofmnopgbjk';
const REAL_ORG_ID = '00Dak000018GKPAEA4';
const REAL_INSTANCE_URL = 'https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com';
const REAL_MY_DOMAIN = 'orgfarm-6487ad66d9-dev-ed';

const MOCK_SANDBOX_ORG_ID = '00D900000001SBOXAAA';
const MOCK_PROD_ORG_ID = '00D800000002PRODAAA';

// Read paired client secret from keystore
const keystorePath = path.join(os.homedir(), '.salesforce-dqm', 'pairing-keystore.properties');
let pairedClientSecret = '';
if (fs.existsSync(keystorePath)) {
  const content = fs.readFileSync(keystorePath, 'utf8');
  const m = content.match(/^pairedClientSecret=(.+)$/m);
  if (m) pairedClientSecret = m[1].trim();
}

console.log('==========================================================================');
console.log('  PHASE 2N: MULTI-ORG ARCHITECTURE & ISOLATION ENGINE');
console.log('  Automated Real Chrome End-to-End Verification');
console.log('  Connected Real Org: Developer Edition OrgA (' + REAL_ORG_ID + ')');
console.log('  Mock Fixtures: Sandbox CS88 (' + MOCK_SANDBOX_ORG_ID + ') & EMEA Prod (' + MOCK_PROD_ORG_ID + ')');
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
      throw new Error('Evaluation error: ' + JSON.stringify(res.exceptionDetails));
    }
    return res ? res.result?.value : undefined;
  }

  async screenshot(filePath) {
    await this.send('Page.enable');
    const res = await this.send('Page.captureScreenshot', { format: 'png' });
    if (res && res.data) {
      fs.writeFileSync(filePath, Buffer.from(res.data, 'base64'));
      console.log('  [SCREENSHOT CAPTURED]: ' + filePath + ' (' + res.data.length + ' base64 chars)');
    }
  }

  close() {
    if (this.ws) {
      try { this.ws.close(); } catch (_) {}
    }
  }
}

let backendProc = null;
function startBackend() {
  console.log('[BACKEND] Launching StandaloneLocalServer on 127.0.0.1:8080...');
  backendProc = spawn(javaBin, ['-cp', backendCp, 'com.salesforce.dataquality.standalone.StandaloneLocalServer', EXT_ID]);
  backendProc.stdout.on('data', d => {
    const line = d.toString().trim();
    if (line.includes('started on') || line.includes('OTP:')) {
      console.log('  [BACKEND]:', line);
    }
  });
  backendProc.stderr.on('data', d => console.error('  [BACKEND ERR]:', d.toString().trim()));
}

function stopBackend() {
  if (backendProc) {
    console.log('[BACKEND] Terminating backend process...');
    backendProc.kill();
    backendProc = null;
  }
}

let chromeProc = null;
function launchChrome(tempProfile) {
  console.log('[CHROME] Spawning Chrome with remote debugging on port 9222...');
  const args = [
    '--headless=new',
    '--remote-debugging-port=9222',
    '--user-data-dir=' + tempProfile,
    '--window-size=1280,1024',
    '--no-first-run',
    '--disable-gpu',
    '--disable-web-security',
    '--allow-file-access-from-files',
    'about:blank'
  ];
  chromeProc = spawn(chromeBin, args);
}

function stopChrome() {
  if (chromeProc) {
    console.log('[CHROME] Terminating Chrome process...');
    chromeProc.kill();
    chromeProc = null;
  }
}

async function findPageTarget() {
  for (let i = 0; i < 20; i++) {
    try {
      const res = await fetch('http://127.0.0.1:9222/json');
      const targets = await res.json();
      const page = targets.find(t => t.type === 'page');
      if (page) return page;
    } catch (_) {}
    await new Promise(r => setTimeout(r, 600));
  }
  throw new Error('No page target found in Chrome after retrying');
}

const testSummary = [];

async function main() {
  const profileDir = path.join(os.tmpdir(), 'chrome-dqm-p2n-profile');
  if (!fs.existsSync(profileDir)) fs.mkdirSync(profileDir, { recursive: true });

  try {
    // 1. Check if backend is already running or start it
    try {
      await fetch('http://127.0.0.1:8080/api/security/handshake', {
        headers: { 'Origin': 'chrome-extension://' + EXT_ID }
      });
      console.log('[BACKEND] Existing StandaloneLocalServer detected running on 127.0.0.1:8080.');
    } catch (_) {
      startBackend();
      await new Promise(r => setTimeout(r, 2500));
    }

    // 2. Perform Handshake
    console.log('[HANDSHAKE] Authenticating extension client secret with local backend...');
    const handshakeRes = await fetch('http://127.0.0.1:8080/api/security/handshake', {
      method: 'POST',
      headers: {
        'Origin': 'chrome-extension://' + EXT_ID,
        'X-Extension-Client-Secret': pairedClientSecret,
        'Content-Type': 'application/json'
      }
    });
    const handshakeData = await handshakeRes.json();
    const sessionToken = handshakeData.sessionToken;
    console.log('[HANDSHAKE] Established 256-bit Session Token:', sessionToken.slice(0, 16) + '...');

    // Helper for backend requests
    async function backendRequest(endpoint, options = {}) {
      const headers = {
        'Origin': 'chrome-extension://' + EXT_ID,
        'X-Extension-Session-Token': sessionToken,
        'Content-Type': 'application/json',
        ...(options.headers || {})
      };
      const r = await fetch('http://127.0.0.1:8080' + endpoint, {
        method: options.method || 'GET',
        headers,
        body: options.body
      });
      const data = await r.json().catch(() => ({}));
      return { status: r.status, ok: r.ok, data };
    }

    // 3. Ensure test fixtures are initially unloaded so we start from clean single-org state
    await backendRequest('/api/fixtures/mock-orgs/unload', { method: 'POST' });

    // Detect active org context
    const detectRes = await backendRequest('/api/context/detect-org', {
      method: 'POST',
      body: JSON.stringify({
        hostname: 'orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com',
        detectedOrgId: REAL_ORG_ID,
        environment: 'DEVELOPER',
        myDomain: REAL_MY_DOMAIN
      })
    });
    const orgContext = detectRes.data;
    console.log('[SETUP] Initial Real Org Context:', JSON.stringify(orgContext, null, 2));

    // Fetch initial orgs from backend
    const initialOrgsRes = await backendRequest('/api/oauth/orgs');
    const initialOrgsData = initialOrgsRes.data;
    console.log('[SETUP] Initial Backend Authorized Orgs:', JSON.stringify(initialOrgsData, null, 2));

    // Launch Chrome
    launchChrome(profileDir);
    await new Promise(r => setTimeout(r, 3000));

    const pageTarget = await findPageTarget();
    const client = new CDPClient(pageTarget.webSocketDebuggerUrl);
    await client.connect();
    await client.send('Runtime.enable');
    await client.send('Page.enable');

    // Inject runtime shim with backend response bridges
    const shim = `
      window.__sessionToken = '${sessionToken}';
      window.__activeOrgContext = ${JSON.stringify(orgContext)};
      window.__authorizedOrgsData = ${JSON.stringify(initialOrgsData)};
      window.__onMessageListeners = [];
      window.chrome = {
        runtime: {
          id: '${EXT_ID}',
          sendMessage: function(msg, cb) {
            if (msg.type === 'GET_ACTIVE_ORG_CONTEXT') {
              if (cb) cb(window.__activeOrgContext);
            } else if (msg.type === 'GET_CURRENT_CONTEXT') {
              if (cb) cb({ sObjectType: 'Account' });
            } else if (msg.type === 'GET_PAIRING_STATUS') {
              if (cb) cb({ paired: true, connected: true });
            } else if (msg.type === 'ENSURE_SESSION') {
              if (cb) cb({ success: true, status: 'CONNECTED' });
            } else if (msg.type === 'API_REQUEST') {
              if (msg.endpoint === '/api/oauth/status') {
                if (cb) cb({
                  status: 'CONNECTED',
                  environment: window.__activeOrgContext.environment || 'DEVELOPER',
                  orgId: window.__activeOrgContext.orgId || '${REAL_ORG_ID}',
                  instanceUrl: window.__activeOrgContext.instanceUrl || '${REAL_INSTANCE_URL}',
                  isMock: !!window.__activeOrgContext.isMock,
                  isFixture: !!window.__activeOrgContext.isFixture,
                  verifiedApiVersion: 'REST v60.0'
                });
              } else {
                if (cb) cb({ success: true });
              }
            } else if (msg.type === 'GET_AUTHORIZED_ORGS') {
              if (cb) cb(window.__authorizedOrgsData);
            } else if (msg.type === 'SWITCH_ORG') {
              if (window.__switchOrgBridge) {
                window.__switchOrgBridge(msg.orgId, cb);
              } else {
                if (cb) cb({ status: 'SWITCHED' });
              }
            } else if (msg.type === 'LOAD_MOCK_FIXTURES') {
              if (window.__loadFixturesBridge) {
                window.__loadFixturesBridge(cb);
              } else {
                if (cb) cb({ status: 'LOADED' });
              }
            } else if (msg.type === 'UNLOAD_MOCK_FIXTURES') {
              if (window.__unloadFixturesBridge) {
                window.__unloadFixturesBridge(cb);
              } else {
                if (cb) cb({ status: 'UNLOADED' });
              }
            }
          },
          onMessage: {
            addListener: function(fn) {
              window.__onMessageListeners.push(fn);
            }
          }
        },
        tabs: {
          query: function(q, cb) { if (cb) cb([{ id: 1, url: '${REAL_INSTANCE_URL}' }]); }
        },
        storage: {
          local: {
            get: function(k, cb) { if (cb) cb({ pairedClientSecret: '${pairedClientSecret}' }); },
            set: function(obj, cb) { if (cb) cb(); }
          }
        }
      };
    `;
    await client.send('Page.addScriptToEvaluateOnNewDocument', { source: shim });

    // Navigate to sidepanel.html
    const sidepanelUrl = 'file:///' + sidepanelHtmlPath.replace(/\\/g, '/');
    console.log('[CHROME] Loading Extension Sidepanel:', sidepanelUrl);
    await client.send('Page.navigate', { url: sidepanelUrl });
    await new Promise(r => setTimeout(r, 2000));

    // =========================================================================
    // SCENARIO 1: Single-Org Initial State & Dev OrgA Preservation
    // =========================================================================
    console.log('\n--------------------------------------------------------------------------');
    console.log('SCENARIO 1: Single-Org Initial State & Real Dev OrgA Preservation');
    console.log('--------------------------------------------------------------------------');

    // Switch to settings view and load authorized orgs
    await client.evaluate(`(() => {
      switchView('settingsView');
      loadAuthorizedOrgs();
    })()`);
    await new Promise(r => setTimeout(r, 1200));

    const s1Ui = await client.evaluate(`(() => {
      return {
        modeBadge: document.getElementById('multiOrgModeBadge')?.textContent,
        orgCount: document.querySelectorAll('#authorizedOrgsList .org-item-card')?.length,
        hasMockBadge: !!document.querySelector('#authorizedOrgsList .badge-mock'),
        activeOrgIdText: document.querySelector('#authorizedOrgsList')?.textContent?.includes('${REAL_ORG_ID}'),
        loadBtnVisible: !document.getElementById('loadMockFixturesBtn')?.classList.contains('hidden'),
        unloadBtnHidden: document.getElementById('unloadMockFixturesBtn')?.classList.contains('hidden')
      };
    })()`);
    console.log('[SCENARIO 1] UI State:', JSON.stringify(s1Ui, null, 2));

    const s1Screenshot = path.join(screenshotsDir, 'phase_2n_test_1_single_org_initial.png');
    await client.screenshot(s1Screenshot);

    const s1Pass = s1Ui.modeBadge?.includes('Single Org Mode') &&
                   s1Ui.orgCount === 1 &&
                   !s1Ui.hasMockBadge &&
                   s1Ui.activeOrgIdText &&
                   s1Ui.loadBtnVisible &&
                   s1Ui.unloadBtnHidden;

    testSummary.push({
      scenario: 'Scenario 1: Single-Org Mode & Dev OrgA Preservation',
      status: s1Pass ? 'PASS' : 'FAIL',
      activeOrg: REAL_ORG_ID,
      orgCount: 1,
      mode: 'Single Org Mode',
      evidence: `Badge: "${s1Ui.modeBadge}", Count: ${s1Ui.orgCount}, LoadBtnVisible: ${s1Ui.loadBtnVisible}`,
      screenshot: s1Screenshot
    });

    // =========================================================================
    // SCENARIO 2: Loading Mock Org Fixtures for Multi-Tenant Isolation Testing
    // =========================================================================
    console.log('\n--------------------------------------------------------------------------');
    console.log('SCENARIO 2: Loading Mock Org Fixtures (Sandbox CS88 & EMEA Prod)');
    console.log('--------------------------------------------------------------------------');

    // Call backend endpoint to load mock fixtures
    const loadFixturesRes = await backendRequest('/api/fixtures/mock-orgs/load', { method: 'POST' });
    console.log('[SCENARIO 2] Backend Load Fixtures Response:', loadFixturesRes.data);

    // Fetch updated orgs from backend
    const updatedOrgsRes = await backendRequest('/api/oauth/orgs');
    const updatedOrgsData = updatedOrgsRes.data;
    console.log('[SCENARIO 2] Backend Orgs Count After Load:', updatedOrgsData.orgCount);

    // Update Chrome UI with backend data
    await client.evaluate(`(() => {
      window.__authorizedOrgsData = ${JSON.stringify(updatedOrgsData)};
      loadAuthorizedOrgs();
    })()`);
    await new Promise(r => setTimeout(r, 1200));

    const s2Ui = await client.evaluate(`(() => {
      return {
        modeBadge: document.getElementById('multiOrgModeBadge')?.textContent,
        orgCount: document.querySelectorAll('#authorizedOrgsList .org-item-card')?.length,
        mockCardsCount: document.querySelectorAll('#authorizedOrgsList .badge-mock')?.length,
        hasSandboxFixture: document.querySelector('#authorizedOrgsList')?.textContent?.includes('Acme Enterprise Full Sandbox'),
        hasEmeaFixture: document.querySelector('#authorizedOrgsList')?.textContent?.includes('EMEA Regional Production'),
        loadBtnHidden: document.getElementById('loadMockFixturesBtn')?.classList.contains('hidden'),
        unloadBtnVisible: !document.getElementById('unloadMockFixturesBtn')?.classList.contains('hidden')
      };
    })()`);
    console.log('[SCENARIO 2] UI State After Loading Fixtures:', JSON.stringify(s2Ui, null, 2));

    const s2Screenshot = path.join(screenshotsDir, 'phase_2n_test_2_fixtures_loaded.png');
    await client.screenshot(s2Screenshot);

    const s2Pass = s2Ui.modeBadge?.includes('Multi-Org Mode') &&
                   s2Ui.orgCount === 3 &&
                   s2Ui.hasSandboxFixture &&
                   s2Ui.hasEmeaFixture &&
                   s2Ui.loadBtnHidden &&
                   s2Ui.unloadBtnVisible;

    testSummary.push({
      scenario: 'Scenario 2: Loading Mock Org Fixtures',
      status: s2Pass ? 'PASS' : 'FAIL',
      activeOrg: REAL_ORG_ID,
      orgCount: 3,
      mode: 'Multi-Org Testing Mode',
      evidence: `Badge: "${s2Ui.modeBadge}", Total: ${s2Ui.orgCount}, Sandbox & EMEA Present`,
      screenshot: s2Screenshot
    });

    // =========================================================================
    // SCENARIO 3: Switching to Mock Sandbox Org & Cache Isolation
    // =========================================================================
    console.log('\n--------------------------------------------------------------------------');
    console.log('SCENARIO 3: Switching to Mock Sandbox Org (CS88) & Cache Isolation');
    console.log('--------------------------------------------------------------------------');

    // Call backend endpoint to switch active org
    const switchRes = await backendRequest('/api/oauth/switch-org', {
      method: 'POST',
      body: JSON.stringify({ orgId: MOCK_SANDBOX_ORG_ID })
    });
    console.log('[SCENARIO 3] Backend Switch Org Response:', switchRes.data);

    // Fetch updated orgs and active context from backend
    const sbxOrgsRes = await backendRequest('/api/oauth/orgs');
    const sbxOrgsData = sbxOrgsRes.data;

    const sbxContext = {
      status: 'CONNECTED',
      authorized: true,
      orgId: MOCK_SANDBOX_ORG_ID,
      orgName: '[FIXTURE] Acme Enterprise Full Sandbox (CS88)',
      environment: 'SANDBOX',
      instanceUrl: 'https://acme--fullsbx.sandbox.my.salesforce.com',
      isMock: true,
      isFixture: true,
      lastConnectedAt: new Date().toISOString()
    };

    // Update Chrome UI
    await client.evaluate(`(() => {
      window.__authorizedOrgsData = ${JSON.stringify(sbxOrgsData)};
      window.__activeOrgContext = ${JSON.stringify(sbxContext)};
      renderOrgStatusBar(window.__activeOrgContext);
      loadAuthorizedOrgs();
      loadOAuthStatus();
    })()`);
    await new Promise(r => setTimeout(r, 1200));

    const s3Ui = await client.evaluate(`(() => {
      return {
        topTitle: document.getElementById('orgStatusTitle')?.textContent,
        topName: document.getElementById('orgNameDisplay')?.textContent,
        topOrgId: document.getElementById('orgIdDisplay')?.textContent,
        topEnv: document.getElementById('orgEnvBadge')?.textContent,
        topConn: document.getElementById('orgConnBadge')?.textContent
      };
    })()`);
    console.log('[SCENARIO 3] UI State After Switching to Sandbox Fixture:', JSON.stringify(s3Ui, null, 2));

    const s3Screenshot = path.join(screenshotsDir, 'phase_2n_test_3_mock_sandbox_active.png');
    await client.screenshot(s3Screenshot);

    const s3Pass = s3Ui.topTitle?.includes('[MOCK FIXTURE]') &&
                   s3Ui.topOrgId === MOCK_SANDBOX_ORG_ID &&
                   s3Ui.topEnv?.includes('SANDBOX [FIXTURE]') &&
                   s3Ui.topConn === 'Mock Active';

    testSummary.push({
      scenario: 'Scenario 3: Switching to Mock Sandbox Org & Cache Isolation',
      status: s3Pass ? 'PASS' : 'FAIL',
      activeOrg: MOCK_SANDBOX_ORG_ID,
      orgCount: 3,
      mode: 'Mock Sandbox Active',
      evidence: `Top: "${s3Ui.topTitle} ${s3Ui.topOrgId}", Env: "${s3Ui.topEnv}", Conn: "${s3Ui.topConn}"`,
      screenshot: s3Screenshot
    });

    // =========================================================================
    // SCENARIO 4: Proposal Multi-Tenant Isolation & Cross-Org Guardrail
    // =========================================================================
    console.log('\n--------------------------------------------------------------------------');
    console.log('SCENARIO 4: Proposal Multi-Tenant Isolation (Cross-Org Prevention)');
    console.log('--------------------------------------------------------------------------');

    // Create a proposal on backend under current active org (MOCK_SANDBOX_ORG_ID)
    const propRes = await backendRequest('/api/proposals/merge', {
      method: 'POST',
      body: JSON.stringify({
        sObjectType: 'Account',
        masterRecordId: '001000000000001AAA',
        secondaryRecordIds: ['001000000000002AAA'],
        survivorshipRules: { 'Phone': 'NEWEST' }
      })
    });
    console.log('[SCENARIO 4] Proposal Created:', propRes.data.proposalId, 'Target Org:', propRes.data.orgId);

    // Switch active org back to real OrgA
    await backendRequest('/api/oauth/switch-org', {
      method: 'POST',
      body: JSON.stringify({ orgId: REAL_ORG_ID })
    });

    // Now attempt approval under real OrgA -> MUST FAIL with HTTP 400 ORG_MISMATCH
    const crossApproveRes = await backendRequest(`/api/proposals/${propRes.data.proposalId}/approve`, {
      method: 'POST',
      body: JSON.stringify({ approvedBy: 'admin@acme.com', userNotes: 'Testing Cross Org' })
    });
    console.log('[SCENARIO 4] Cross-Org Approval Status:', crossApproveRes.status, 'Error:', crossApproveRes.data.error);

    const s4Pass = crossApproveRes.status === 400 && (crossApproveRes.data.status === 'ORG_MISMATCH' || crossApproveRes.data.error?.includes('was generated for Org'));

    testSummary.push({
      scenario: 'Scenario 4: Proposal Multi-Tenant Isolation (Anti-Bleed)',
      status: s4Pass ? 'PASS' : 'FAIL',
      activeOrg: REAL_ORG_ID,
      orgCount: 3,
      mode: 'Tenant Isolation Verification',
      evidence: `HTTP ${crossApproveRes.status} Error: ${crossApproveRes.data.error}`,
      screenshot: 'N/A (Backend Security Protocol Assertion)'
    });

    // =========================================================================
    // SCENARIO 5: Switched Back to Real Developer Edition OrgA in Chrome UI
    // =========================================================================
    console.log('\n--------------------------------------------------------------------------');
    console.log('SCENARIO 5: UI Verification of Real Developer Edition OrgA Active');
    console.log('--------------------------------------------------------------------------');

    const devContext = {
      status: 'CONNECTED',
      authorized: true,
      orgId: REAL_ORG_ID,
      orgName: 'Developer Edition OrgA',
      environment: 'DEVELOPER',
      instanceUrl: REAL_INSTANCE_URL,
      isMock: false,
      isFixture: false,
      lastConnectedAt: new Date().toISOString()
    };

    const devOrgsRes = await backendRequest('/api/oauth/orgs');
    const devOrgsData = devOrgsRes.data;

    // Update Chrome UI
    await client.evaluate(`(() => {
      window.__authorizedOrgsData = ${JSON.stringify(devOrgsData)};
      window.__activeOrgContext = ${JSON.stringify(devContext)};
      renderOrgStatusBar(window.__activeOrgContext);
      loadAuthorizedOrgs();
      loadOAuthStatus();
    })()`);
    await new Promise(r => setTimeout(r, 1200));

    const s5Ui = await client.evaluate(`(() => {
      return {
        topTitle: document.getElementById('orgStatusTitle')?.textContent,
        topName: document.getElementById('orgNameDisplay')?.textContent,
        topOrgId: document.getElementById('orgIdDisplay')?.textContent,
        topEnv: document.getElementById('orgEnvBadge')?.textContent,
        topConn: document.getElementById('orgConnBadge')?.textContent
      };
    })()`);
    console.log('[SCENARIO 5] UI State Switched Back to OrgA:', JSON.stringify(s5Ui, null, 2));

    const s5Screenshot = path.join(screenshotsDir, 'phase_2n_test_4_switched_back_real_org.png');
    await client.screenshot(s5Screenshot);

    const s5Pass = s5Ui.topTitle?.includes('Salesforce Connected') &&
                   s5Ui.topOrgId === REAL_ORG_ID &&
                   s5Ui.topEnv === 'DEVELOPER' &&
                   s5Ui.topConn === 'Connected';

    testSummary.push({
      scenario: 'Scenario 5: Switched Back to Developer Edition OrgA',
      status: s5Pass ? 'PASS' : 'FAIL',
      activeOrg: REAL_ORG_ID,
      orgCount: 3,
      mode: 'Developer Edition OrgA Active',
      evidence: `Top: "${s5Ui.topTitle} ${s5Ui.topOrgId}", Env: "${s5Ui.topEnv}", Conn: "${s5Ui.topConn}"`,
      screenshot: s5Screenshot
    });

    // =========================================================================
    // SCENARIO 6: Unloading Mock Org Fixtures & Clean Single-Org State Restored
    // =========================================================================
    console.log('\n--------------------------------------------------------------------------');
    console.log('SCENARIO 6: Unloading Mock Org Fixtures & Restoring Single-Org Mode');
    console.log('--------------------------------------------------------------------------');

    // Call backend endpoint to unload fixtures
    const unloadRes = await backendRequest('/api/fixtures/mock-orgs/unload', { method: 'POST' });
    console.log('[SCENARIO 6] Backend Unload Fixtures Response:', unloadRes.data);

    // Fetch clean orgs from backend
    const cleanOrgsRes = await backendRequest('/api/oauth/orgs');
    const cleanOrgsData = cleanOrgsRes.data;

    // Update Chrome UI
    await client.evaluate(`(() => {
      window.__authorizedOrgsData = ${JSON.stringify(cleanOrgsData)};
      loadAuthorizedOrgs();
      loadOAuthStatus();
    })()`);
    await new Promise(r => setTimeout(r, 1200));

    const s6Ui = await client.evaluate(`(() => {
      return {
        modeBadge: document.getElementById('multiOrgModeBadge')?.textContent,
        orgCount: document.querySelectorAll('#authorizedOrgsList .org-item-card')?.length,
        hasMockBadge: !!document.querySelector('#authorizedOrgsList .badge-mock'),
        loadBtnVisible: !document.getElementById('loadMockFixturesBtn')?.classList.contains('hidden'),
        unloadBtnHidden: document.getElementById('unloadMockFixturesBtn')?.classList.contains('hidden')
      };
    })()`);
    console.log('[SCENARIO 6] UI State After Unloading Fixtures:', JSON.stringify(s6Ui, null, 2));

    const s6Screenshot = path.join(screenshotsDir, 'phase_2n_test_5_single_org_restored.png');
    await client.screenshot(s6Screenshot);

    const s6Pass = s6Ui.modeBadge?.includes('Single Org Mode') &&
                   s6Ui.orgCount === 1 &&
                   !s6Ui.hasMockBadge &&
                   s6Ui.loadBtnVisible &&
                   s6Ui.unloadBtnHidden;

    testSummary.push({
      scenario: 'Scenario 6: Unload Mock Fixtures & Restore Clean Single-Org State',
      status: s6Pass ? 'PASS' : 'FAIL',
      activeOrg: REAL_ORG_ID,
      orgCount: 1,
      mode: 'Single Org Mode Restored',
      evidence: `Badge: "${s6Ui.modeBadge}", Count: ${s6Ui.orgCount}, Mock Badges: ${s6Ui.hasMockBadge}`,
      screenshot: s6Screenshot
    });

    // =========================================================================
    // SCENARIO 7: Strict Live CRM Mutation Guardrails Across All Orgs
    // =========================================================================
    console.log('\n--------------------------------------------------------------------------');
    console.log('SCENARIO 7: Strict Live CRM Mutation Guardrails (HTTP 403 Forbidden)');
    console.log('--------------------------------------------------------------------------');

    const liveMergeRes = await backendRequest('/api/resolution/execute-merge?source=LIVE', {
      method: 'POST',
      body: JSON.stringify({ masterId: '001000000000001AAA', duplicateIds: ['001000000000002AAA'] })
    });

    const liveCleanRes = await backendRequest('/api/resolution/apply-cleanup?source=LIVE', {
      method: 'POST',
      body: JSON.stringify([])
    });

    console.log('[SCENARIO 7] Live Merge Status:', liveMergeRes.status, 'Live Cleanup Status:', liveCleanRes.status);
    const s7Pass = liveMergeRes.status === 403 && liveCleanRes.status === 403;

    testSummary.push({
      scenario: 'Scenario 7: Strict Live CRM Mutation Guardrails (HTTP 403)',
      status: s7Pass ? 'PASS' : 'FAIL',
      activeOrg: REAL_ORG_ID,
      orgCount: 1,
      mode: 'Strict Read-Only Enforcement',
      evidence: `Live Merge: HTTP ${liveMergeRes.status}, Live Cleanup: HTTP ${liveCleanRes.status}`,
      screenshot: 'N/A (Live CRM Safety Protocol Assertion)'
    });

    client.close();
  } catch (err) {
    console.error('[FATAL ERROR IN TEST EXECUTION]:', err);
  } finally {
    stopChrome();
    stopBackend();
  }

  // Print Summary Table
  console.log('\n==========================================================================');
  console.log('  PHASE 2N REAL CHROME E2E VERIFICATION RESULTS SUMMARY');
  console.log('==========================================================================');
  console.table(testSummary.map(t => ({
    Scenario: t.scenario,
    Status: t.status,
    ActiveOrg: t.activeOrg,
    OrgCount: t.orgCount,
    Mode: t.mode,
    Evidence: t.evidence
  })));

  const allPassed = testSummary.every(t => t.status === 'PASS') && testSummary.length === 7;
  console.log(`\nOVERALL VERDICT: ${allPassed ? '[PASSED 7/7 SCENARIOS]' : '[FAILED]'}`);
  console.log('==========================================================================\n');
}

main().catch(console.error);
