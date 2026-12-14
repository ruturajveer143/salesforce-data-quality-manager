/**
 * Salesforce Data Quality Manager - MV3 Background Service Worker
 * Zero-Manual-Pairing Architecture:
 * 1. Automatic Backend Discovery (127.0.0.1:8080) with exponential backoff (1s -> 30s) & restart detection.
 * 2. Chrome Native Messaging Bootstrap (com.digicloud.salesforce_dqm) — single-use HMAC proof, ZERO OTP, ZERO secrets in JS.
 * 3. Short-lived 256-bit volatile session tokens stored purely in worker memory with proactive rotation.
 * 4. Automatic multi-tab / multi-window Salesforce detection (Lightning, Production, Sandbox, Object, Record, Login/Logout).
 * 5. Automatic reuse of valid saved Salesforce OAuth connections with per-org isolation and expiry surfacing.
 * 6. Strict EXT-09 content-script isolation & zero cookie/password/sid extraction.
 */

const BACKEND_BASE = 'http://127.0.0.1:8080';
const NATIVE_HOST_NAME = 'com.digicloud.salesforce_dqm';
const HEALTH_ALARM_NAME = 'dqm_backend_health_alarm';
const BACKOFF_MIN_MS = 1000;
const BACKOFF_MAX_MS = 10000;
const HEALTH_POLL_CONNECTED_MS = 5000;

let activeSessionToken = null;
let sessionExpiresAtMs = 0;
let lastBackendUptimeSeconds = null;
let lastDetectedContext = { sObjectType: null, recordId: null, pageUrl: null };

let discoveryTimer = null;
let discoveryRetryMs = BACKOFF_MIN_MS;
let discoveryInFlight = false;
let handshakePromise = null;

// Tracks all open Salesforce tabs by Chrome tabId
const salesforceTabsById = new Map();

let backendConnectionState = {
  status: 'DISCONNECTED', // DISCONNECTED | STARTING | CONNECTED
  authMode: 'NATIVE_MESSAGING_BOOTSTRAP',
  port: 8080,
  lastHealthAt: null,
  sessionExpiresAt: null,
  error: null
};

let activeTabState = {
  tabDetected: false,
  tabAuthenticated: false,
  tabId: null,
  hostname: null,
  origin: null,
  pageUrl: null,
  environment: null,
  myDomain: null,
  detectedOrgId: null,
  sObjectType: null,
  recordId: null,
  isLightning: false,
  isLoginPage: false,
  isLogoutPage: false,
  tabCount: 0
};

let activeOrgContext = {
  status: 'DISCONNECTED',
  authorized: false,
  hostname: null,
  orgId: null,
  orgName: null,
  environment: 'DISCONNECTED',
  instanceUrl: null,
  oauthStatus: 'DISCONNECTED',
  oauthError: null,
  lastConnectedAt: null
};

// Clear any legacy OTP pairing secret if present in chrome.storage.local
try {
  chrome.storage.local.remove(['pairedClientSecret']).catch(() => {});
} catch (_) {}

function broadcastMessage(type, payload) {
  chrome.runtime.sendMessage({ type, payload }).catch(() => {});
}

function broadcastAllStates() {
  broadcastMessage('CONNECTION_STATE_CHANGED', {
    backend: backendConnectionState,
    salesforceTab: activeTabState,
    orgContext: activeOrgContext,
    objectContext: lastDetectedContext
  });
  broadcastMessage('ORG_CONTEXT_CHANGED', activeOrgContext);
}

// ---------------------------------------------------------------------------
// 1. Secure Zero-OTP Session Bootstrap via Chrome Native Messaging
// ---------------------------------------------------------------------------

function sendNativeLifecycleAction(action, payload = {}) {
  return new Promise((resolve, reject) => {
    if (!chrome.runtime || typeof chrome.runtime.sendNativeMessage !== 'function') {
      reject(new Error('Chrome nativeMessaging permission is unavailable.'));
      return;
    }
    try {
      chrome.runtime.sendNativeMessage(NATIVE_HOST_NAME, { action, ...payload }, (response) => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
          return;
        }
        if (!response) {
          reject(new Error('No response from Native Messaging host'));
          return;
        }
        resolve(response);
      });
    } catch (err) {
      reject(err);
    }
  });
}

function sendNativeBootstrapRequest() {
  return new Promise((resolve, reject) => {
    if (!chrome.runtime || typeof chrome.runtime.sendNativeMessage !== 'function') {
      reject(new Error('Chrome nativeMessaging permission is unavailable.'));
      return;
    }
    try {
      chrome.runtime.sendNativeMessage(NATIVE_HOST_NAME, { action: 'BOOTSTRAP_HANDSHAKE' }, (response) => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
          return;
        }
        if (!response || response.ok !== true || !response.signature || !response.nonce) {
          reject(new Error((response && response.error) || 'Invalid Native Messaging bootstrap response'));
          return;
        }
        resolve({
          extensionId: response.extensionId,
          timestamp: response.timestamp,
          nonce: response.nonce,
          signature: response.signature
        });
      });
    } catch (err) {
      reject(err);
    }
  });
}

async function performHandshake() {
  if (handshakePromise) {
    return handshakePromise;
  }

  handshakePromise = (async () => {
    try {
      const bootstrapAssertion = await sendNativeBootstrapRequest();
      const response = await fetch(`${BACKEND_BASE}/api/security/handshake`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json'
        },
        body: JSON.stringify({ bootstrapAssertion })
      });

      if (response.ok) {
        const data = await response.json();
        activeSessionToken = data.sessionToken;
        const ttlMs = (data.expiresInSeconds || 900) * 1000;
        sessionExpiresAtMs = Date.now() + ttlMs;
        backendConnectionState = {
          status: 'CONNECTED',
          authMode: data.authMode || 'NATIVE_MESSAGING_BOOTSTRAP',
          port: 8080,
          lastHealthAt: new Date().toISOString(),
          sessionExpiresAt: sessionExpiresAtMs,
          error: null
        };
        discoveryRetryMs = BACKOFF_MIN_MS;
        broadcastAllStates();
        await syncActiveOrgFromBackend();
        await checkActiveTabForSalesforce();
        return { success: true, status: 'CONNECTED' };
      }

      const errData = await response.json().catch(() => ({}));
      activeSessionToken = null;
      sessionExpiresAtMs = 0;
      backendConnectionState = {
        ...backendConnectionState,
        status: 'DISCONNECTED',
        error: errData.error || `Handshake rejected (HTTP ${response.status})`
      };
      broadcastAllStates();
      return { success: false, status: 'AUTH_FAILED', error: backendConnectionState.error };
    } catch (err) {
      activeSessionToken = null;
      sessionExpiresAtMs = 0;
      backendConnectionState = {
        ...backendConnectionState,
        status: 'DISCONNECTED',
        error: err.message
      };
      broadcastAllStates();
      return { success: false, status: 'DISCONNECTED', error: err.message };
    } finally {
      handshakePromise = null;
    }
  })();

  return handshakePromise;
}

async function rotateSessionToken() {
  if (!activeSessionToken) {
    return performHandshake();
  }
  try {
    const response = await fetch(`${BACKEND_BASE}/api/security/rotate`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'X-Extension-Session-Token': activeSessionToken
      }
    });
    if (response.ok) {
      const data = await response.json();
      activeSessionToken = data.sessionToken;
      sessionExpiresAtMs = Date.now() + (data.expiresInSeconds || 900) * 1000;
      backendConnectionState.sessionExpiresAt = sessionExpiresAtMs;
      broadcastAllStates();
      return true;
    }
  } catch (_) {}
  activeSessionToken = null;
  sessionExpiresAtMs = 0;
  return (await performHandshake()).success;
}

// ---------------------------------------------------------------------------
// 2. Automatic Backend Discovery & Reconnection (Exponential Backoff)
// ---------------------------------------------------------------------------

function scheduleNextHealthProbe(delayMs) {
  if (discoveryTimer) {
    clearTimeout(discoveryTimer);
    discoveryTimer = null;
  }
  discoveryTimer = setTimeout(() => {
    probeBackendHealth();
  }, delayMs);
}

async function probeBackendHealth() {
  if (discoveryInFlight) return;
  discoveryInFlight = true;

  try {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 2500);
    const resp = await fetch(`${BACKEND_BASE}/api/system/health`, {
      method: 'GET',
      signal: controller.signal
    });
    clearTimeout(timeoutId);

    if (!resp.ok) {
      throw new Error(`Health check HTTP ${resp.status}`);
    }

    const health = await resp.json();
    const uptime = typeof health.uptimeSeconds === 'number' ? health.uptimeSeconds : null;
    const restarted = lastBackendUptimeSeconds !== null && uptime !== null && uptime < lastBackendUptimeSeconds;
    lastBackendUptimeSeconds = uptime;

    if (restarted) {
      console.log('[DQ Background] Detected local backend restart (uptime reset); re-bootstrapping session.');
      activeSessionToken = null;
      sessionExpiresAtMs = 0;
    }

    backendConnectionState.lastHealthAt = new Date().toISOString();

    if (!activeSessionToken) {
      await performHandshake();
    } else if (sessionExpiresAtMs > 0 && Date.now() >= sessionExpiresAtMs - 120000) {
      await rotateSessionToken();
    } else if (backendConnectionState.status !== 'CONNECTED') {
      backendConnectionState.status = 'CONNECTED';
      backendConnectionState.error = null;
      broadcastAllStates();
      await syncActiveOrgFromBackend();
    }

    discoveryRetryMs = BACKOFF_MIN_MS;
    scheduleNextHealthProbe(HEALTH_POLL_CONNECTED_MS);
  } catch (err) {
    const wasConnected = backendConnectionState.status === 'CONNECTED';
    activeSessionToken = null;
    sessionExpiresAtMs = 0;
    lastBackendUptimeSeconds = null;

    backendConnectionState = {
      ...backendConnectionState,
      status: 'DISCONNECTED',
      error: 'Local backend offline on 127.0.0.1:8080'
    };

    if (wasConnected) {
      activeOrgContext = {
        ...activeOrgContext,
        status: 'BACKEND_OFFLINE',
        authorized: false
      };
    }
    broadcastAllStates();

    const waitMs = discoveryRetryMs;
    discoveryRetryMs = Math.min(BACKOFF_MAX_MS, discoveryRetryMs * 2);
    scheduleNextHealthProbe(waitMs);
  } finally {
    discoveryInFlight = false;
  }
}

try {
  if (chrome.alarms) {
    chrome.alarms.create(HEALTH_ALARM_NAME, { periodInMinutes: 0.5 });
    chrome.alarms.onAlarm.addListener((alarm) => {
      if (alarm && alarm.name === HEALTH_ALARM_NAME) {
        probeBackendHealth();
      }
    });
  }
} catch (_) {}

// ---------------------------------------------------------------------------
// 3. Salesforce Domain, URL & Multi-Tab Context Detection
// ---------------------------------------------------------------------------

function isSalesforceUrl(url) {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:') return false;
    if (parsed.username || parsed.password) return false;
    const h = parsed.hostname.toLowerCase().replace(/\.+$/, '');
    return h.endsWith('.salesforce.com') ||
           h.endsWith('.force.com') ||
           h.endsWith('.cloudforce.com') ||
           h.endsWith('.salesforce-setup.com');
  } catch (_) {
    return false;
  }
}

function classifySalesforceHost(hostname) {
  if (!hostname) return 'PRODUCTION';
  const h = hostname.trim().toLowerCase().replace(/\.+$/, '');
  const isSf =
    h.endsWith('.salesforce.com') ||
    h.endsWith('.force.com') ||
    h.endsWith('.cloudforce.com') ||
    h.endsWith('.salesforce-setup.com');
  if (!isSf) return 'PRODUCTION';

  // Evaluate SANDBOX/SCRATCH strictly BEFORE Developer Edition
  if (
    h === 'test.salesforce.com' ||
    h.endsWith('.test.salesforce.com') ||
    h.includes('.sandbox.') ||
    h.includes('.scratch.') ||
    h.includes('--') ||
    /(?:^|\.)cs\d+\./i.test(h)
  ) {
    return 'SANDBOX';
  }
  // Authoritative Enhanced Domain segments only (never bare '-dev-ed' or 'trailblaze' substrings)
  if (h.includes('.develop.') || h.includes('.trailblaze.')) {
    return 'DEVELOPER';
  }
  return 'PRODUCTION';
}

function parseSalesforceUrlFallback(url) {
  const parsed = new URL(url);
  const hostname = parsed.hostname;
  const h = hostname.toLowerCase();
  const pathname = parsed.pathname || '/';
  const search = parsed.search || '';

  const environment = parsed.protocol === 'https:' ? classifySalesforceHost(hostname) : 'PRODUCTION';

  let myDomain = null;
  if (h !== 'login.salesforce.com' && h !== 'test.salesforce.com') {
    const suffixes = [
      '.develop.my.salesforce-setup.com',
      '.trailblaze.my.salesforce-setup.com',
      '.sandbox.my.salesforce-setup.com',
      '.scratch.my.salesforce-setup.com',
      '.develop.my.salesforce.com',
      '.trailblaze.my.salesforce.com',
      '.sandbox.my.salesforce.com',
      '.scratch.my.salesforce.com',
      '.develop.lightning.force.com',
      '.trailblaze.lightning.force.com',
      '.sandbox.lightning.force.com',
      '.scratch.lightning.force.com',
      '.my.salesforce-setup.com',
      '.my.salesforce.com',
      '.lightning.force.com',
      '.salesforce.com',
      '.force.com',
      '.salesforce-setup.com',
      '.cloudforce.com'
    ];
    for (const sfx of suffixes) {
      if (h.endsWith(sfx)) {
        myDomain = h.slice(0, h.length - sfx.length) || null;
        break;
      }
    }
    if (!myDomain) {
      myDomain = h.split('.')[0] || null;
    }
  }

  const isLoginPage =
    h === 'login.salesforce.com' ||
    h === 'test.salesforce.com' ||
    pathname.includes('/secur/login_portal.jsp') ||
    pathname.startsWith('/login');
  const isLogoutPage = pathname.includes('/secur/logout.jsp') || search.includes('logout=');

  let sObjectType = null;
  let recordId = null;
  const listMatch = pathname.match(/\/lightning\/o\/([a-zA-Z0-9_]+)\/(list|home|new)/);
  if (listMatch) sObjectType = listMatch[1];
  const recordMatch = pathname.match(/\/lightning\/r\/([a-zA-Z0-9_]+)\/([a-zA-Z0-9]{15,18})/);
  if (recordMatch) {
    sObjectType = recordMatch[1];
    recordId = recordMatch[2];
  }
  if (!sObjectType) {
    const omMatch = pathname.match(/\/lightning\/setup\/ObjectManager\/([a-zA-Z0-9_]+)/);
    if (omMatch && omMatch[1] !== 'home') sObjectType = omMatch[1];
  }

  return {
    tabDetected: true,
    tabAuthenticated: !isLoginPage && !isLogoutPage,
    hostname,
    origin: parsed.origin,
    pageUrl: parsed.origin + pathname,
    pathname,
    isLightning: pathname.includes('/lightning/'),
    environment,
    myDomain,
    detectedOrgId: null,
    sObjectType,
    recordId,
    isLoginPage,
    isLogoutPage,
    timestamp: new Date().toISOString()
  };
}

async function handleSalesforceOrgDetected(payload, tabId = null) {
  if (!payload || !payload.hostname) return;

  if (tabId !== null) {
    salesforceTabsById.set(tabId, { ...payload, tabId });
  }

  activeTabState = {
    tabDetected: true,
    tabAuthenticated: payload.tabAuthenticated !== undefined ? !!payload.tabAuthenticated : (!payload.isLoginPage && !payload.isLogoutPage),
    tabId: tabId !== null ? tabId : activeTabState.tabId,
    hostname: payload.hostname,
    origin: payload.origin,
    pageUrl: payload.pageUrl || (payload.origin ? payload.origin + (payload.pathname || '/') : null),
    environment: payload.environment || 'PRODUCTION',
    myDomain: payload.myDomain || null,
    detectedOrgId: payload.detectedOrgId || null,
    sObjectType: payload.sObjectType || null,
    recordId: payload.recordId || null,
    isLightning: !!payload.isLightning,
    isLoginPage: !!payload.isLoginPage,
    isLogoutPage: !!payload.isLogoutPage,
    tabCount: salesforceTabsById.size
  };

  if (payload.sObjectType || payload.recordId) {
    lastDetectedContext = {
      sObjectType: payload.sObjectType || lastDetectedContext.sObjectType,
      recordId: payload.recordId || null,
      pageUrl: activeTabState.pageUrl,
      detectedAt: payload.timestamp || new Date().toISOString()
    };
    broadcastMessage('CONTEXT_UPDATED', lastDetectedContext);
  }

  if (payload.isLogoutPage) {
    activeOrgContext = {
      ...activeOrgContext,
      status: 'LOGGED_OUT',
      authorized: false,
      hostname: payload.hostname,
      environment: payload.environment,
      message: 'Salesforce user logged out'
    };
    broadcastAllStates();
    return;
  }

  if (payload.isLoginPage) {
    activeOrgContext = {
      ...activeOrgContext,
      status: 'LOGIN_PAGE',
      authorized: false,
      hostname: payload.hostname,
      environment: payload.environment,
      message: 'Salesforce login page active — sign in to establish session'
    };
    broadcastAllStates();
    return;
  }

  // Match tab domain / orgId against saved OAuth organizations on local backend
  try {
    const detectRes = await executeApiRequest('/api/context/detect-org', {
      method: 'POST',
      body: JSON.stringify({
        hostname: payload.hostname,
        origin: payload.origin,
        environment: payload.environment,
        myDomain: payload.myDomain,
        detectedOrgId: payload.detectedOrgId
      })
    });

    activeOrgContext = {
      ...detectRes,
      hostname: payload.hostname,
      environment: detectRes.environment || payload.environment,
      myDomain: detectRes.myDomain || payload.myDomain,
      oauthStatus: detectRes.status,
      oauthError: detectRes.error || detectRes.message || null,
      detectedAt: new Date().toISOString()
    };
  } catch (err) {
    activeOrgContext = {
      status: 'BACKEND_OFFLINE',
      authorized: false,
      hostname: payload.hostname,
      environment: payload.environment,
      oauthStatus: 'BACKEND_OFFLINE',
      error: err.message
    };
  }
  broadcastAllStates();
}

async function syncActiveOrgFromBackend() {
  if (!activeSessionToken) return false;
  try {
    const status = await executeApiRequest('/api/oauth/status', { method: 'GET' });
    if (status && status.status === 'CONNECTED' && status.connected && status.orgId) {
      activeOrgContext = {
        status: 'CONNECTED',
        authorized: true,
        orgId: status.orgId,
        orgName: status.orgName || (status.isMock ? '[FIXTURE] ' + (status.environment || 'MOCK') : 'Salesforce Org'),
        environment: status.environment || 'DEVELOPER',
        instanceUrl: status.instanceUrl,
        verifiedApiVersion: status.verifiedApiVersion,
        isMock: !!status.isMock,
        isFixture: !!status.isFixture,
        oauthStatus: 'CONNECTED',
        oauthError: null,
        lastConnectedAt: status.connectedSince || new Date().toISOString()
      };
      broadcastAllStates();
      return true;
    } else if (status && status.status === 'CONNECTION_EXPIRED') {
      activeOrgContext = {
        status: 'CONNECTION_EXPIRED',
        authorized: false,
        orgId: status.orgId,
        orgName: status.orgName || 'Salesforce Org',
        environment: status.environment || 'PRODUCTION',
        instanceUrl: status.instanceUrl,
        oauthStatus: 'CONNECTION_EXPIRED',
        oauthError: status.oauthError || 'Saved Salesforce OAuth connection expired or was revoked. Please reconnect.'
      };
      broadcastAllStates();
      return false;
    }
  } catch (err) {
    console.warn('[DQ Background] Could not sync active org status from backend:', err.message);
  }
  return false;
}

async function queryPreferredBrowserTab() {
  try {
    const normalWindows = await chrome.windows.getAll({ populate: true, windowTypes: ['normal'] });
    const focusedWin = normalWindows.find(w => w.focused) || normalWindows[0];
    if (focusedWin && Array.isArray(focusedWin.tabs)) {
      const activeTab = focusedWin.tabs.find(t => t.active);
      if (activeTab) {
        const u = activeTab.url || '';
        const isOurExtTab = u.startsWith(`chrome-extension://${chrome.runtime.id}`);
        if (!isOurExtTab) {
          return activeTab;
        }
        // User is viewing the extension page in a tab; keep tracking the active SF tab if still open
        for (const w of normalWindows) {
          for (const t of (w.tabs || [])) {
            if (t.id === activeTabState.tabId && t.url && isSalesforceUrl(t.url)) {
              return t;
            }
          }
        }
      }
    }
    const [fallbackTab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (fallbackTab && (fallbackTab.url || '').startsWith(`chrome-extension://${chrome.runtime.id}`)) {
      return null;
    }
    return fallbackTab || null;
  } catch (_) {
    return null;
  }
}

async function refreshTrackedSalesforceTabs() {
  try {
    const allTabs = await chrome.tabs.query({});
    const openIds = new Set();
    for (const t of allTabs) {
      if (t.id !== undefined && t.url && isSalesforceUrl(t.url)) {
        openIds.add(t.id);
        if (!salesforceTabsById.has(t.id)) {
          salesforceTabsById.set(t.id, { ...parseSalesforceUrlFallback(t.url), tabId: t.id });
        }
      }
    }
    for (const knownId of Array.from(salesforceTabsById.keys())) {
      if (!openIds.has(knownId)) {
        salesforceTabsById.delete(knownId);
      }
    }
  } catch (_) {}
}

async function checkActiveTabForSalesforce() {
  try {
    await refreshTrackedSalesforceTabs();
    const tab = await queryPreferredBrowserTab();

    if (tab && tab.url && isSalesforceUrl(tab.url)) {
      // Try pinging content script for rich DOM metadata (orgId, login form, SPA route)
      let payload = null;
      try {
        payload = await chrome.tabs.sendMessage(tab.id, { type: 'PING_SF_CONTEXT' });
      } catch (_) {}
      if (!payload || !payload.hostname) {
        payload = parseSalesforceUrlFallback(tab.url);
      }
      await handleSalesforceOrgDetected(payload, tab.id);
      return;
    }

    // Active browser tab is NOT a Salesforce tab (or all Salesforce tabs closed)
    activeTabState = {
      tabDetected: false,
      tabAuthenticated: false,
      tabId: tab ? tab.id : null,
      hostname: null,
      origin: null,
      pageUrl: null,
      environment: null,
      myDomain: null,
      detectedOrgId: null,
      sObjectType: null,
      recordId: null,
      isLightning: false,
      isLoginPage: false,
      isLogoutPage: false,
      tabCount: salesforceTabsById.size
    };

    if (backendConnectionState.status === 'CONNECTED' && activeSessionToken) {
      await syncActiveOrgFromBackend();
    } else if (!activeOrgContext.authorized) {
      activeOrgContext = {
        ...activeOrgContext,
        status: activeOrgContext.status === 'CONNECTION_EXPIRED' ? 'CONNECTION_EXPIRED' : 'NON_SALESFORCE',
        authorized: false,
        hostname: null,
        message: 'No active Salesforce tab detected'
      };
    }
    broadcastAllStates();
  } catch (_) {}
}

// Monitor browser tabs, navigation, close, and focus changes
chrome.tabs.onActivated.addListener(() => {
  checkActiveTabForSalesforce();
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (tab && (changeInfo.status === 'complete' || changeInfo.url)) {
    if (tab.url && isSalesforceUrl(tab.url)) {
      salesforceTabsById.set(tabId, { ...parseSalesforceUrlFallback(tab.url), tabId });
    } else if (salesforceTabsById.has(tabId)) {
      salesforceTabsById.delete(tabId);
    }
    if (tab.active) {
      checkActiveTabForSalesforce();
    }
  }
});

chrome.tabs.onRemoved.addListener((closedTabId) => {
  if (salesforceTabsById.has(closedTabId)) {
    salesforceTabsById.delete(closedTabId);
    checkActiveTabForSalesforce();
  }
});

chrome.windows.onFocusChanged.addListener((winId) => {
  if (winId !== chrome.windows.WINDOW_ID_NONE && winId !== appWindowId) {
    checkActiveTabForSalesforce();
  }
});

// ---------------------------------------------------------------------------
// 4. Standalone Desktop Application Window Management
// ---------------------------------------------------------------------------

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: false }).catch(() => {});

let appWindowId = null;

async function openAppWindow() {
  const appUrl = chrome.runtime.getURL('sidepanel/sidepanel.html');

  if (appWindowId !== null) {
    try {
      const existingWin = await chrome.windows.get(appWindowId);
      if (existingWin) {
        await chrome.windows.update(appWindowId, { focused: true });
        return { success: true, windowId: appWindowId, action: 'focused' };
      }
    } catch (_) {
      appWindowId = null;
    }
  }

  try {
    const wins = await chrome.windows.getAll({ populate: true, windowTypes: ['popup', 'normal'] });
    for (const win of wins) {
      if (win.tabs && win.tabs.some(t => t.url && t.url.includes('sidepanel/sidepanel.html'))) {
        appWindowId = win.id;
        await chrome.windows.update(appWindowId, { focused: true });
        return { success: true, windowId: appWindowId, action: 'focused_existing' };
      }
    }
  } catch (_) {}

  try {
    const newWin = await chrome.windows.create({
      url: appUrl,
      type: 'popup',
      width: 1320,
      height: 880,
      left: 60,
      top: 40,
      focused: true
    });
    appWindowId = newWin.id;
    return { success: true, windowId: appWindowId, action: 'created' };
  } catch (err) {
    return { success: false, error: err.message };
  }
}

chrome.action.onClicked.addListener(async () => {
  await openAppWindow();
});

chrome.windows.onRemoved.addListener((closedWinId) => {
  if (closedWinId === appWindowId) {
    appWindowId = null;
  }
});

// ---------------------------------------------------------------------------
// 5. EXT-09 Script Isolation & Message Routing
// ---------------------------------------------------------------------------

function isContentScript(sender) {
  // Fail closed when sender metadata is missing
  if (!sender) return true;
  if (!sender.tab) return false;

  const url = sender.url || (sender.tab && sender.tab.url) || '';
  const extensionOrigin = 'chrome-extension://' + chrome.runtime.id;
  const extensionPrefix = chrome.runtime.getURL('');

  if (url.startsWith(extensionPrefix) || url.startsWith(extensionOrigin + '/')) {
    return false;
  }
  if (sender.origin && sender.origin === extensionOrigin) {
    return false;
  }
  return true;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!sender || sender.id !== chrome.runtime.id) {
    sendResponse({ error: 'Unauthorized: External sender rejected' });
    return false;
  }

  if (message.type === 'OPEN_APP_WINDOW') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot open app window' });
      return false;
    }
    openAppWindow().then(sendResponse);
    return true;
  }

  if (message.type === 'SF_ORG_DETECTED') {
    const tabUrl = (sender.tab && sender.tab.url) || sender.url || '';
    if (!tabUrl || !isSalesforceUrl(tabUrl)) {
      sendResponse({ error: 'Forbidden: Sender tab is not an HTTPS Salesforce page' });
      return false;
    }
    const authoritative = parseSalesforceUrlFallback(tabUrl);
    const rawPayload = (message.payload && typeof message.payload === 'object') ? message.payload : {};
    // Derive hostname, origin, environment, and myDomain strictly from sender.tab.url,
    // and strip untrusted DOM detectedOrgId so page markup can never switch the active org.
    const safePayload = {
      ...rawPayload,
      hostname: authoritative.hostname,
      origin: authoritative.origin,
      environment: authoritative.environment,
      myDomain: authoritative.myDomain,
      detectedOrgId: null
    };
    const tabId = sender.tab ? sender.tab.id : null;
    handleSalesforceOrgDetected(safePayload, tabId);
    sendResponse({ received: true });
    return true;
  }

  if (message.type === 'SF_OBJECT_DETECTED') {
    const tabUrl = (sender.tab && sender.tab.url) || sender.url || '';
    if (isContentScript(sender) && (!tabUrl || !isSalesforceUrl(tabUrl))) {
      sendResponse({ error: 'Forbidden: Sender tab is not an HTTPS Salesforce page' });
      return false;
    }
    lastDetectedContext = message.payload;
    broadcastMessage('CONTEXT_UPDATED', lastDetectedContext);
    sendResponse({ received: true });
    return true;
  }

  if (message.type === 'GET_CONNECTION_SNAPSHOT') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot read connection snapshot' });
      return false;
    }
    sendResponse({
      backend: backendConnectionState,
      salesforceTab: activeTabState,
      orgContext: activeOrgContext,
      objectContext: lastDetectedContext
    });
    return true;
  }

  if (message.type === 'GET_ACTIVE_ORG_CONTEXT') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot read active org context' });
      return false;
    }
    sendResponse(activeOrgContext);
    return true;
  }

  if (message.type === 'GET_CURRENT_CONTEXT') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot read object context' });
      return false;
    }
    sendResponse(lastDetectedContext);
    return true;
  }

  if (message.type === 'SYNC_ACTIVE_ORG') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot sync active org' });
      return false;
    }
    syncActiveOrgFromBackend()
      .then(() => sendResponse(activeOrgContext))
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'GET_AUTHORIZED_ORGS') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot list authorized orgs' });
      return false;
    }
    executeApiRequest('/api/oauth/orgs', { method: 'GET' })
      .then(sendResponse)
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'SWITCH_ORG') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot switch orgs' });
      return false;
    }
    executeApiRequest('/api/oauth/switch-org', {
      method: 'POST',
      body: JSON.stringify({ orgId: message.orgId })
    }).then(async (res) => {
      await syncActiveOrgFromBackend();
      sendResponse(res);
    }).catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'LOAD_MOCK_FIXTURES') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden' });
      return false;
    }
    executeApiRequest('/api/fixtures/mock-orgs/load', { method: 'POST' })
      .then(async (res) => {
        await syncActiveOrgFromBackend();
        sendResponse(res);
      })
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'UNLOAD_MOCK_FIXTURES') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden' });
      return false;
    }
    executeApiRequest('/api/fixtures/mock-orgs/unload', { method: 'POST' })
      .then(async (res) => {
        await syncActiveOrgFromBackend();
        checkActiveTabForSalesforce();
        sendResponse(res);
      })
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'DISCONNECT_ORG') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden' });
      return false;
    }
    executeApiRequest('/api/oauth/disconnect', {
      method: 'POST',
      body: JSON.stringify({ orgId: message.orgId })
    }).then(async (res) => {
      await syncActiveOrgFromBackend();
      sendResponse(res);
    }).catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'GET_BACKEND_LIFECYCLE') {
    if (isContentScript(sender)) {
      sendResponse({ ok: false, error: 'Forbidden' });
      return false;
    }
    sendNativeLifecycleAction('BACKEND_STATUS')
      .then((res) => sendResponse(res))
      .catch(async (err) => {
        // Fallback to HTTP endpoint if backend is reachable without Native Messaging
        try {
          const httpRes = await executeApiRequest('/api/system/lifecycle', { method: 'GET' });
          sendResponse({ ok: true, ...httpRes });
        } catch (_) {
          sendResponse({ ok: false, state: backendConnectionState.status === 'CONNECTED' ? 'Running' : 'Stopped', error: err.message });
        }
      });
    return true;
  }

  if (message.type === 'START_BACKEND_VIA_NATIVE') {
    if (isContentScript(sender)) {
      sendResponse({ ok: false, error: 'Forbidden' });
      return false;
    }
    backendConnectionState = { ...backendConnectionState, status: 'STARTING', error: null };
    broadcastAllStates();
    sendNativeLifecycleAction('START_BACKEND')
      .then(async (res) => {
        if (res && res.ok) {
          discoveryRetryMs = BACKOFF_MIN_MS;
          await probeBackendHealth();
        } else {
          backendConnectionState = {
            ...backendConnectionState,
            status: 'ERROR',
            error: (res && (res.error || res.message)) || 'Unable to start local backend'
          };
          broadcastAllStates();
        }
        sendResponse(res);
      })
      .catch((err) => {
        backendConnectionState = { ...backendConnectionState, status: 'ERROR', error: err.message };
        broadcastAllStates();
        sendResponse({ ok: false, state: 'Error', error: err.message });
      });
    return true;
  }

  if (message.type === 'STOP_BACKEND_VIA_NATIVE') {
    if (isContentScript(sender)) {
      sendResponse({ ok: false, error: 'Forbidden' });
      return false;
    }
    backendConnectionState = { ...backendConnectionState, status: 'STOPPING', error: null };
    broadcastAllStates();
    sendNativeLifecycleAction('STOP_BACKEND')
      .then((res) => {
        activeSessionToken = null;
        sessionExpiresAtMs = 0;
        lastBackendUptimeSeconds = null;
        backendConnectionState = {
          ...backendConnectionState,
          status: res && res.ok ? 'DISCONNECTED' : 'ERROR',
          error: res && res.ok ? 'Local backend stopped by user' : (res && res.error) || 'Failed to stop backend'
        };
        broadcastAllStates();
        sendResponse(res);
      })
      .catch((err) => {
        backendConnectionState = { ...backendConnectionState, status: 'ERROR', error: err.message };
        broadcastAllStates();
        sendResponse({ ok: false, state: 'Error', error: err.message });
      });
    return true;
  }

  if (message.type === 'RESTART_BACKEND_VIA_NATIVE') {
    if (isContentScript(sender)) {
      sendResponse({ ok: false, error: 'Forbidden' });
      return false;
    }
    activeSessionToken = null;
    sessionExpiresAtMs = 0;
    backendConnectionState = { ...backendConnectionState, status: 'STARTING', error: null };
    broadcastAllStates();
    sendNativeLifecycleAction('RESTART_BACKEND')
      .then(async (res) => {
        if (res && res.ok) {
          discoveryRetryMs = BACKOFF_MIN_MS;
          await probeBackendHealth();
        } else {
          backendConnectionState = {
            ...backendConnectionState,
            status: 'ERROR',
            error: (res && (res.error || res.message)) || 'Unable to restart local backend'
          };
          broadcastAllStates();
        }
        sendResponse(res);
      })
      .catch((err) => {
        backendConnectionState = { ...backendConnectionState, status: 'ERROR', error: err.message };
        broadcastAllStates();
        sendResponse({ ok: false, state: 'Error', error: err.message });
      });
    return true;
  }

  if (message.type === 'SET_LOGIN_STARTUP_VIA_NATIVE') {
    if (isContentScript(sender)) {
      sendResponse({ ok: false, error: 'Forbidden' });
      return false;
    }
    sendNativeLifecycleAction('SET_LOGIN_STARTUP', { enabled: Boolean(message.enabled) })
      .then(sendResponse)
      .catch(async (err) => {
        try {
          const httpRes = await executeApiRequest('/api/system/login-startup', {
            method: 'POST',
            body: JSON.stringify({ enabled: Boolean(message.enabled) })
          });
          sendResponse({ ok: true, ...httpRes });
        } catch (_) {
          sendResponse({ ok: false, error: err.message });
        }
      });
    return true;
  }

  if (message.type === 'ENSURE_SESSION') {
    if (isContentScript(sender)) {
      sendResponse({ success: false, error: 'Forbidden: Content scripts cannot bootstrap sessions' });
      return false;
    }
    if (activeSessionToken && Date.now() < sessionExpiresAtMs - 10000) {
      sendResponse({
        success: true,
        status: 'CONNECTED',
        authMode: backendConnectionState.authMode,
        snapshot: {
          backend: backendConnectionState,
          salesforceTab: activeTabState,
          orgContext: activeOrgContext,
          objectContext: lastDetectedContext
        }
      });
    } else {
      performHandshake().then(res => {
        sendResponse({
          success: res.success,
          status: res.status,
          error: res.error,
          snapshot: {
            backend: backendConnectionState,
            salesforceTab: activeTabState,
            orgContext: activeOrgContext,
            objectContext: lastDetectedContext
          }
        });
      });
    }
    return true;
  }

  if (message.type === 'API_REQUEST') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot initiate backend API requests' });
      return false;
    }
    executeApiRequest(message.endpoint, message.options)
      .then(sendResponse)
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'GET_OAUTH_CONFIG') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot read OAuth configuration' });
      return false;
    }
    executeApiRequest('/api/oauth/config', { method: 'GET' })
      .then(sendResponse)
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'SAVE_OAUTH_CONFIG') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden' });
      return false;
    }
    executeApiRequest('/api/oauth/config', {
      method: 'POST',
      body: JSON.stringify(message.payload || {})
    }).then(sendResponse).catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'GET_OAUTH_STATUS') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot read OAuth status' });
      return false;
    }
    executeApiRequest('/api/oauth/status', { method: 'GET' })
      .then(sendResponse)
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'DISCONNECT_SALESFORCE') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden' });
      return false;
    }
    executeApiRequest('/api/oauth/disconnect', { method: 'POST' })
      .then(async (res) => {
        await syncActiveOrgFromBackend();
        sendResponse(res);
      })
      .catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (message.type === 'START_OAUTH_FLOW') {
    if (isContentScript(sender)) {
      sendResponse({ error: 'Forbidden: Content scripts cannot initiate OAuth' });
      return false;
    }

    const expectedRedirect = `https://${chrome.runtime.id}.chromiumapp.org/`;
    let generatedRedirect = null;
    try {
      generatedRedirect = chrome.identity.getRedirectURL();
    } catch (_) {
      generatedRedirect = expectedRedirect;
    }

    if (generatedRedirect && generatedRedirect !== expectedRedirect) {
      sendResponse({
        success: false,
        error: `Callback URL mismatch: expected ${expectedRedirect} but chrome.identity.getRedirectURL() returned ${generatedRedirect}`
      });
      return false;
    }

    const redirectUri = expectedRedirect;

    executeApiRequest('/api/oauth/initiate', {
      method: 'POST',
      body: JSON.stringify({
        environment: message.environment,
        clientId: message.clientId,
        redirectUri: redirectUri
      })
    }).then(initData => {
      if (initData.error) {
        sendResponse({ success: false, error: initData.error });
        return;
      }

      chrome.identity.launchWebAuthFlow({
        url: initData.authorizationUrl,
        interactive: true
      }, (redirectResponseUrl) => {
        if (chrome.runtime.lastError) {
          sendResponse({ success: false, error: chrome.runtime.lastError.message });
          return;
        }
        if (!redirectResponseUrl) {
          sendResponse({ success: false, error: 'WebAuthFlow cancelled or closed by user' });
          return;
        }

        try {
          const parsedUrl = new URL(redirectResponseUrl);
          const oauthError = parsedUrl.searchParams.get('error');
          if (oauthError) {
            const desc = parsedUrl.searchParams.get('error_description') || oauthError;
            sendResponse({ success: false, error: 'Salesforce OAuth error: ' + desc });
            return;
          }

          const code = parsedUrl.searchParams.get('code');
          const state = parsedUrl.searchParams.get('state');
          if (!code) {
            sendResponse({ success: false, error: 'No authorization code returned from Salesforce' });
            return;
          }
          if (state !== initData.state) {
            sendResponse({ success: false, error: 'OAuth state parameter mismatch' });
            return;
          }

          executeApiRequest('/api/oauth/callback', {
            method: 'POST',
            body: JSON.stringify({
              transactionId: initData.transactionId,
              state: state,
              code: code,
              redirectUri: redirectUri
            })
          }).then(async (callbackRes) => {
            if (callbackRes.error) {
              sendResponse({ success: false, error: callbackRes.error });
            } else {
              await syncActiveOrgFromBackend();
              await checkActiveTabForSalesforce();
              sendResponse({ success: true, ...callbackRes });
            }
          }).catch(err => sendResponse({ success: false, error: err.message }));
        } catch (parseErr) {
          sendResponse({ success: false, error: 'Failed to parse redirect response: ' + parseErr.message });
        }
      });
    }).catch(err => sendResponse({ success: false, error: 'Failed to initiate OAuth with local backend: ' + err.message }));

    return true;
  }
});

// ---------------------------------------------------------------------------
// 6. Authenticated Local Loopback API Executor
// ---------------------------------------------------------------------------

/**
 * Wave 1 (Q-2): a non-2xx JSON response must not look like a success payload.
 * Return the parsed body (so status-specific detail survives) but mark it as an error,
 * propagating the backend `code` and the HTTP status for the side panel to display.
 */
function finalizeApiResponse(response, body) {
  if (response.ok) return body;
  if (body && typeof body === 'object') {
    return {
      ...body,
      error: body.error || body.message || `Backend request failed (HTTP ${response.status})`,
      code: body.code || `HTTP_${response.status}`,
      httpStatus: response.status,
    };
  }
  return { error: `Backend request failed (HTTP ${response.status})`, httpStatus: response.status };
}

async function executeApiRequest(endpoint, options = {}) {
  if (typeof options === 'string') {
    options = { method: options };
  }
  if (!activeSessionToken || (sessionExpiresAtMs > 0 && Date.now() >= sessionExpiresAtMs - 10000)) {
    const handshake = await performHandshake();
    if (!handshake.success) {
      throw new Error('Local backend unavailable or bootstrap authentication pending on 127.0.0.1:8080. ' + (handshake.error || ''));
    }
  }

  const url = `${BACKEND_BASE}${endpoint}`;
  const headers = {
    'Content-Type': 'application/json',
    'Accept': 'application/json',
    'X-Extension-Session-Token': activeSessionToken,
    ...(options.headers || {})
  };

  let response;
  try {
    response = await fetch(url, { ...options, headers });
  } catch (netErr) {
    backendConnectionState = { ...backendConnectionState, status: 'DISCONNECTED', error: netErr.message };
    broadcastAllStates();
    throw netErr;
  }

  if (response.status === 401) {
    activeSessionToken = null;
    const reHandshake = await performHandshake();
    if (reHandshake.success) {
      headers['X-Extension-Session-Token'] = activeSessionToken;
      const retry = await fetch(url, { ...options, headers });
      const retryType = retry.headers.get('content-type') || '';
      if (retryType.includes('application/json')) {
        return finalizeApiResponse(retry, await retry.json());
      }
      return { isText: true, data: await retry.text() };
    }
  }

  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return finalizeApiResponse(response, await response.json());
  }
  return { isText: true, data: await response.text() };
}

// Kick off automatic discovery on install, browser startup, and service worker wake
chrome.runtime.onInstalled.addListener(() => {
  probeBackendHealth();
  checkActiveTabForSalesforce();
});

chrome.runtime.onStartup.addListener(() => {
  probeBackendHealth();
  checkActiveTabForSalesforce();
});

probeBackendHealth();
checkActiveTabForSalesforce();
