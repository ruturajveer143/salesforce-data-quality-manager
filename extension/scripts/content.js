/**
 * Salesforce Data Quality Manager - Content Script
 * Automatic Salesforce Tab, Environment, Object & Navigation Detection.
 *
 * Security Guarantees:
 * 1. Strictly non-invasive: ZERO extraction of Salesforce session cookies, session IDs, passwords, or auth tokens.
 * 2. Does not interfere with normal Salesforce operations or Lightning SPA lifecycle.
 * 3. Uses public URL patterns, hostnames, and non-sensitive DOM metadata only.
 */
(function() {
  let lastDispatchedKey = null;
  let debounceTimer = null;

  function isSalesforceHostname(hostname) {
    if (!hostname) return false;
    const h = hostname.trim().toLowerCase().replace(/\.+$/, '');
    return h === 'salesforce.com' || h.endsWith('.salesforce.com') ||
           h === 'force.com' || h.endsWith('.force.com') ||
           h === 'cloudforce.com' || h.endsWith('.cloudforce.com') ||
           h === 'salesforce-setup.com' || h.endsWith('.salesforce-setup.com');
  }

  function classifyEnvironment(hostname) {
    if (!isSalesforceHostname(hostname)) return 'PRODUCTION';
    const h = hostname.trim().toLowerCase().replace(/\.+$/, '');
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

  function extractMyDomain(hostname) {
    if (!hostname) return null;
    const h = hostname.toLowerCase();
    if (h === 'login.salesforce.com' || h === 'test.salesforce.com') {
      return null;
    }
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
    for (const suffix of suffixes) {
      if (h.endsWith(suffix)) {
        const prefix = h.slice(0, h.length - suffix.length);
        return prefix || null;
      }
    }
    const parts = h.split('.');
    return parts.length > 0 && parts[0] ? parts[0] : null;
  }

  function detectOrgIdFromPublicDom() {
    // Intentionally disabled: untrusted page DOM attributes (meta[name="salesforce-org-id"],
    // [data-org-id]) must never be trusted to identify or switch the active Salesforce org.
    return null;
  }

  function parseObjectAndRecord(url, pathname) {
    let detectedObject = null;
    let recordId = null;

    // 1. Lightning Object home / list view / new: /lightning/o/{sObject}/...
    const listMatch = pathname.match(/\/lightning\/o\/([a-zA-Z0-9_]+)\/(list|home|new)/);
    if (listMatch) {
      detectedObject = listMatch[1];
    }

    // 2. Lightning Record view / edit / clone / related: /lightning/r/{sObject}/{recordId}/...
    const recordMatch = pathname.match(/\/lightning\/r\/([a-zA-Z0-9_]+)\/([a-zA-Z0-9]{15,18})/);
    if (recordMatch) {
      detectedObject = recordMatch[1];
      recordId = recordMatch[2];
    }

    // 3. Setup Object Manager: /lightning/setup/ObjectManager/{sObject}/...
    if (!detectedObject) {
      const omMatch = pathname.match(/\/lightning\/setup\/ObjectManager\/([a-zA-Z0-9_]+)/);
      if (omMatch && omMatch[1] !== 'home') {
        detectedObject = omMatch[1];
      }
    }

    // 4. Classic URL fallback for standard object IDs
    if (!recordId) {
      const classicMatch = pathname.match(/^\/([0-9a-zA-Z]{15}|[0-9a-zA-Z]{18})$/);
      if (classicMatch) {
        const cid = classicMatch[1];
        if (cid.startsWith('001')) { detectedObject = detectedObject || 'Account'; recordId = cid; }
        else if (cid.startsWith('003')) { detectedObject = detectedObject || 'Contact'; recordId = cid; }
        else if (cid.startsWith('00Q')) { detectedObject = detectedObject || 'Lead'; recordId = cid; }
      }
    }

    return { sObjectType: detectedObject, recordId: recordId };
  }

  function buildContextSnapshot() {
    const url = window.location.href;
    const hostname = window.location.hostname || '';
    const origin = window.location.origin || '';
    const pathname = window.location.pathname || '/';
    const search = window.location.search || '';
    const lowerHost = hostname.toLowerCase();

    let hasLoginDom = false;
    try {
      hasLoginDom = !!(
        document.getElementById('login_form') ||
        (document.querySelector('input[type="password"]#password') && document.querySelector('input#username'))
      );
    } catch (_) {}

    const isLogin =
      lowerHost === 'login.salesforce.com' ||
      lowerHost === 'test.salesforce.com' ||
      pathname.includes('/secur/login_portal.jsp') ||
      pathname.startsWith('/login') ||
      hasLoginDom;

    const isLogout = pathname.includes('/secur/logout.jsp') || search.includes('logout=');
    const isLightning = pathname.includes('/lightning/');
    const tabAuthenticated = !isLogin && !isLogout && !!hostname;

    const { sObjectType, recordId } = parseObjectAndRecord(url, pathname);
    const env = classifyEnvironment(hostname);
    const myDomain = extractMyDomain(hostname);
    const publicOrgId = detectOrgIdFromPublicDom();
    const safePageUrl = origin + pathname;

    return {
      tabDetected: true,
      tabAuthenticated: tabAuthenticated,
      hostname: hostname,
      origin: origin,
      pageUrl: safePageUrl,
      pathname: pathname,
      isLightning: isLightning,
      environment: env,
      myDomain: myDomain,
      detectedOrgId: publicOrgId,
      sObjectType: sObjectType,
      recordId: recordId,
      isLoginPage: isLogin,
      isLogoutPage: isLogout,
      timestamp: new Date().toISOString()
    };
  }

  function detectSalesforceContext(force) {
    const payload = buildContextSnapshot();
    const dispatchKey = [
      payload.hostname,
      payload.tabAuthenticated,
      payload.isLoginPage,
      payload.isLogoutPage,
      payload.sObjectType || '',
      payload.recordId || '',
      payload.detectedOrgId || '',
      payload.pageUrl
    ].join('|');

    if (!force && dispatchKey === lastDispatchedKey) {
      return payload;
    }
    lastDispatchedKey = dispatchKey;

    try {
      chrome.runtime.sendMessage({
        type: 'SF_ORG_DETECTED',
        payload: payload
      }).catch(() => {});

      if (payload.sObjectType || payload.recordId) {
        chrome.runtime.sendMessage({
          type: 'SF_OBJECT_DETECTED',
          payload: {
            sObjectType: payload.sObjectType,
            recordId: payload.recordId,
            pageUrl: payload.pageUrl,
            detectedAt: payload.timestamp
          }
        }).catch(() => {});
      }
    } catch (_) {}

    return payload;
  }

  function scheduleDetection() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => detectSalesforceContext(false), 120);
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message && message.type === 'PING_SF_CONTEXT') {
      const snap = detectSalesforceContext(true);
      sendResponse(snap);
      return true;
    }
    return false;
  });

  detectSalesforceContext(false);

  window.addEventListener('popstate', scheduleDetection);
  window.addEventListener('hashchange', scheduleDetection);

  let lastUrl = location.href;
  new MutationObserver(() => {
    const currentUrl = location.href;
    if (currentUrl !== lastUrl) {
      lastUrl = currentUrl;
      scheduleDetection();
    }
  }).observe(document, { subtree: true, childList: true });
})();
