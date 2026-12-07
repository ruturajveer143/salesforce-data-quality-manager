document.addEventListener('DOMContentLoaded', async () => {
  const backendEl = document.getElementById('popupBackendStatus');
  const sfTabEl = document.getElementById('popupSfTabStatus');
  const sfSessionEl = document.getElementById('popupSfSessionStatus');
  const activeOrgNameEl = document.getElementById('activeOrgName');
  const activeOrgIdEl = document.getElementById('activeOrgId');
  const activeObjectEl = document.getElementById('activeObject');
  const statusDotEl = document.getElementById('statusDot');
  const openBtn = document.getElementById('openSidepanelBtn');

  function renderSnapshot(snap) {
    if (!snap) return;
    const backend = snap.backend || {};
    const sfTab = snap.salesforceTab || {};
    const org = snap.orgContext || {};
    const obj = snap.objectContext || {};

    const isBackendConn = backend.status === 'CONNECTED';
    if (backendEl) {
      backendEl.textContent = isBackendConn ? 'Connected' : 'Disconnected';
      backendEl.className = isBackendConn ? 'val highlight' : 'val';
    }
    if (statusDotEl) {
      statusDotEl.className = isBackendConn ? 'status-dot connected' : 'status-dot';
    }

    if (sfTabEl) {
      sfTabEl.textContent = sfTab.tabDetected
        ? `Detected (${(sfTab.environment || 'PRODUCTION').toUpperCase()})`
        : 'Not Detected';
    }

    if (sfSessionEl) {
      if (org.status === 'CONNECTION_EXPIRED') {
        sfSessionEl.textContent = 'OAuth Expired (Reconnect)';
      } else if (sfTab.tabDetected && sfTab.tabAuthenticated) {
        sfSessionEl.textContent = org.authorized ? 'Authenticated' : 'Tab Auth / OAuth Required';
      } else {
        sfSessionEl.textContent = 'Not Authenticated';
      }
    }

    if (activeOrgNameEl) {
      activeOrgNameEl.textContent = org.orgName || (sfTab.myDomain || 'None');
    }
    if (activeOrgIdEl) {
      const envText = org.environment || sfTab.environment || '';
      activeOrgIdEl.textContent = org.orgId ? `${org.orgId}${envText ? ' (' + envText + ')' : ''}` : (envText || '-');
    }
    if (activeObjectEl) {
      const objName = (sfTab && sfTab.sObjectType) || (obj && obj.sObjectType) || 'None';
      const recId = (sfTab && sfTab.recordId) || (obj && obj.recordId);
      activeObjectEl.textContent = recId ? `${objName} (${recId})` : objName;
    }
  }

  chrome.runtime.sendMessage({ type: 'GET_CONNECTION_SNAPSHOT' }, (snap) => {
    renderSnapshot(snap);
  });

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === 'CONNECTION_STATE_CHANGED' && msg.payload) {
      renderSnapshot(msg.payload);
    }
  });

  openBtn.addEventListener('click', async () => {
    chrome.runtime.sendMessage({ type: 'OPEN_APP_WINDOW' }, () => {
      window.close();
    });
  });
});
