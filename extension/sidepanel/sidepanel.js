/**
 * Salesforce Data Quality Workbench - Side Panel Controller
 * Communicates with local loopback Spring Boot backend (127.0.0.1:8080)
 * via background service worker with 256-bit token authentication.
 */

document.addEventListener('DOMContentLoaded', () => {
  // Wave 1 (Q-2): authoritative connected-org identity/environment for every LIVE action label.
  // Declared first so it is never in the temporal dead zone when early renderers run.
  let activeOrgEnvironment = '';        // 'PRODUCTION' | 'SANDBOX' | 'DEVELOPER' | ''
  let activeOrgId = '';
  let activeOrgName = '';

  // UI Elements
  const objectSelect = document.getElementById('objectSelect');
  const regionSelect = document.getElementById('regionSelect');
  const enforceExplicitCheck = document.getElementById('enforceExplicitCheck');
  const scanBtn = document.getElementById('scanBtn');
  const scanBtnText = document.getElementById('scanBtnText');

  const totalRecordsVal = document.getElementById('totalRecordsVal');
  const dupClustersVal = document.getElementById('dupClustersVal');
  const qualityIssuesVal = document.getElementById('qualityIssuesVal');
  const dupTabCount = document.getElementById('dupTabCount');
  const qualityTabCount = document.getElementById('qualityTabCount');

  const duplicateList = document.getElementById('duplicateList');
  const diffTableContainer = document.getElementById('diffTableContainer');
  const auditLogContainer = document.getElementById('auditLogContainer');
  const applyCleanupsBtn = document.getElementById('applyCleanupsBtn');
  const selectAllDiffs = document.getElementById('selectAllDiffs');
  const purgeAuditBtn = document.getElementById('purgeAuditBtn');

  const mergeModal = document.getElementById('mergeModal');
  const modalBody = document.getElementById('modalBody');
  const closeModalBtn = document.getElementById('closeModalBtn');
  const dismissModalBtn = document.getElementById('dismissModalBtn');
  const executeMergeBtn = document.getElementById('executeMergeBtn');
  const prevStepBtn = document.getElementById('prevStepBtn');
  const nextStepBtn = document.getElementById('nextStepBtn');
  const wizardStepIndicator = document.getElementById('wizardStepIndicator');
  const auditSubMergeBtn = document.getElementById('auditSubMergeBtn');
  const auditSubLogsBtn = document.getElementById('auditSubLogsBtn');
  const mergeTransactionsContainer = document.getElementById('mergeTransactionsContainer');
  const txDetailModal = document.getElementById('txDetailModal');
  const txDetailTitle = document.getElementById('txDetailTitle');
  const txDetailBody = document.getElementById('txDetailBody');
  const closeTxDetailBtn = document.getElementById('closeTxDetailBtn');
  const dismissTxDetailBtn = document.getElementById('dismissTxDetailBtn');

  // Phase 2E: Merge History Dashboard UI Elements
  const kpiTotalTx = document.getElementById('kpiTotalTx');
  const kpiSuccessTx = document.getElementById('kpiSuccessTx');
  const kpiFailedTx = document.getElementById('kpiFailedTx');
  const kpiPartialTx = document.getElementById('kpiPartialTx');
  const kpiRecordsProcessed = document.getElementById('kpiRecordsProcessed');
  const kpiSuccessRate = document.getElementById('kpiSuccessRate');
  const analyticsToggleBtn = document.getElementById('analyticsToggleBtn');
  const analyticsToggleIcon = document.getElementById('analyticsToggleIcon');
  const analyticsBody = document.getElementById('analyticsBody');
  const meterSegSuccess = document.getElementById('meterSegSuccess');
  const meterSegPartial = document.getElementById('meterSegPartial');
  const meterSegFailed = document.getElementById('meterSegFailed');
  const meterLegendSuccess = document.getElementById('meterLegendSuccess');
  const meterLegendPartial = document.getElementById('meterLegendPartial');
  const meterLegendFailed = document.getElementById('meterLegendFailed');
  const dailyVolumeChartContainer = document.getElementById('dailyVolumeChartContainer');
  const objectDistributionContainer = document.getElementById('objectDistributionContainer');
  const txSearchInput = document.getElementById('txSearchInput');
  const txObjectFilter = document.getElementById('txObjectFilter');
  const txStatusFilter = document.getElementById('txStatusFilter');
  const txSyncFilter = document.getElementById('txSyncFilter');
  const txStartDate = document.getElementById('txStartDate');
  const txEndDate = document.getElementById('txEndDate');
  const txSortSelect = document.getElementById('txSortSelect');
  const txPageSizeSelect = document.getElementById('txPageSizeSelect');
  const txRefreshBtn = document.getElementById('txRefreshBtn');
  const txClearFiltersBtn = document.getElementById('txClearFiltersBtn');
  const exportHistoryCsvBtn = document.getElementById('exportHistoryCsvBtn');
  const exportFieldAuditCsvBtn = document.getElementById('exportFieldAuditCsvBtn');
  const exportRelatedRecordsCsvBtn = document.getElementById('exportRelatedRecordsCsvBtn');
  const modalExportFieldAuditBtn = document.getElementById('modalExportFieldAuditBtn');
  const modalExportRelatedBtn = document.getElementById('modalExportRelatedBtn');
  const modalRetrySyncBtn = document.getElementById('modalRetrySyncBtn');
  const mergeTxTotalBadge = document.getElementById('mergeTxTotalBadge');
  const txPaginationBar = document.getElementById('txPaginationBar');
  const txPrevPageBtn = document.getElementById('txPrevPageBtn');
  const txNextPageBtn = document.getElementById('txNextPageBtn');
  const txPageIndicator = document.getElementById('txPageIndicator');

  // Phase 2J: Executive Dashboard & Sidebar Navigation Elements
  const navDashboard = document.getElementById('navDashboard');
  const navDuplicates = document.getElementById('navDuplicates');
  const navQuality = document.getElementById('navQuality');
  const navProposals = document.getElementById('navProposals');
  const navProposalBadge = document.getElementById('navProposalBadge');
  const navMergeHistory = document.getElementById('navMergeHistory');
  const navAuditLogs = document.getElementById('navAuditLogs');
  const navReports = document.getElementById('navReports');
  const navSettings = document.getElementById('navSettings');

  const dashboardView = document.getElementById('dashboardView');
  const duplicatesView = document.getElementById('duplicatesView');
  const qualityView = document.getElementById('qualityView');
  const proposalsView = document.getElementById('proposalsView');
  const mergeHistoryView = document.getElementById('mergeHistoryView');
  const auditLogsView = document.getElementById('auditLogsView');
  const reportsView = document.getElementById('reportsView');
  const settingsView = document.getElementById('settingsView');

  // Phase 2O: Proposal Management Center UI Elements
  const refreshProposalsBtn = document.getElementById('refreshProposalsBtn');
  const generateLiveProposalsBtn = document.getElementById('generateLiveProposalsBtn');
  const emptyGenerateProposalsBtn = document.getElementById('emptyGenerateProposalsBtn');
  const kpiTotalProposals = document.getElementById('kpiTotalProposals');
  const kpiPendingProposals = document.getElementById('kpiPendingProposals');
  const kpiApprovedProposals = document.getElementById('kpiApprovedProposals');
  const kpiExecutedProposals = document.getElementById('kpiExecutedProposals');
  const kpiClosedProposals = document.getElementById('kpiClosedProposals');
  const proposalObjectFilter = document.getElementById('proposalObjectFilter');
  const proposalTypeFilter = document.getElementById('proposalTypeFilter');
  const proposalStatusFilter = document.getElementById('proposalStatusFilter');
  const proposalPriorityFilter = document.getElementById('proposalPriorityFilter');
  const proposalsListContainer = document.getElementById('proposalsListContainer');
  const proposalsEmptyState = document.getElementById('proposalsEmptyState');

  const proposalDetailModal = document.getElementById('proposalDetailModal');
  const propModalTitle = document.getElementById('propModalTitle');
  const propModalStatusBadge = document.getElementById('propModalStatusBadge');
  const propModalPriorityBadge = document.getElementById('propModalPriorityBadge');
  const propModalSubtitle = document.getElementById('propModalSubtitle');
  const closePropModalBtn = document.getElementById('closePropModalBtn');
  const dismissPropModalBtn = document.getElementById('dismissPropModalBtn');
  const propModalBody = document.getElementById('propModalBody');
  const propModalRejectBtn = document.getElementById('propModalRejectBtn');
  const propModalApproveBtn = document.getElementById('propModalApproveBtn');
  const propModalExecuteBtn = document.getElementById('propModalExecuteBtn');

  // Phase 2R: Developer Testing Mode & Data Recovery Elements
  const devTestingModeToggle = document.getElementById('devTestingModeToggle');
  const devTestingModeLabel = document.getElementById('devTestingModeLabel');
  const devTestingBanner = document.getElementById('devTestingBanner');
  const dtmOrgName = document.getElementById('dtmOrgName');
  const dtmOrgId = document.getElementById('dtmOrgId');

  const navRecovery = document.getElementById('navRecovery');
  const recoveryView = document.getElementById('recoveryView');
  const refreshSnapshotsBtn = document.getElementById('refreshSnapshotsBtn');
  const snapshotSObjectType = document.getElementById('snapshotSObjectType');
  const snapshotNameInput = document.getElementById('snapshotNameInput');
  const createSnapshotBtn = document.getElementById('createSnapshotBtn');
  const createSnapshotFeedback = document.getElementById('createSnapshotFeedback');
  const snapshotCountBadge = document.getElementById('snapshotCountBadge');
  const snapshotsTableBody = document.getElementById('snapshotsTableBody');

  const recoveryWizardCard = document.getElementById('recoveryWizardCard');
  const closeWizardBtn = document.getElementById('closeWizardBtn');
  const wizardSnapshotIdBadge = document.getElementById('wizardSnapshotIdBadge');
  const compTotalRecords = document.getElementById('compTotalRecords');
  const compMatchingRecords = document.getElementById('compMatchingRecords');
  const compDiffRecords = document.getElementById('compDiffRecords');
  const compClearedFields = document.getElementById('compClearedFields');
  const compReadOnlyFields = document.getElementById('compReadOnlyFields');
  const recoveryDiffTableBody = document.getElementById('recoveryDiffTableBody');
  const selectAllEligibleBtn = document.getElementById('selectAllEligibleBtn');
  const deselectAllBtn = document.getElementById('deselectAllBtn');
  const previewRecoveryBtn = document.getElementById('previewRecoveryBtn');
  const executeRecoveryBtn = document.getElementById('executeRecoveryBtn');
  const recoveryFeedback = document.getElementById('recoveryFeedback');

  const snapshotInspectModal = document.getElementById('snapshotInspectModal');
  const inspectModalTitle = document.getElementById('inspectModalTitle');
  const inspectModalContent = document.getElementById('inspectModalContent');
  const closeInspectModalBtn = document.getElementById('closeInspectModalBtn');
  const dismissInspectModalBtn = document.getElementById('dismissInspectModalBtn');

  const dashRefreshBtn = document.getElementById('dashRefreshBtn');
  const dashSyncPill = document.getElementById('dashSyncPill');
  const dashTotalRecords = document.getElementById('dashTotalRecords');
  const dashDuplicateRecords = document.getElementById('dashDuplicateRecords');
  const dashPendingProposals = document.getElementById('dashPendingProposals');
  const dashPendingProposalsSub = document.getElementById('dashPendingProposalsSub');
  const dashQualityIssues = document.getElementById('dashQualityIssues');
  const dashQualityScore = document.getElementById('dashQualityScore');
  const dashTotalRecordsSub = document.getElementById('dashTotalRecordsSub');
  const dashDuplicateRecordsSub = document.getElementById('dashDuplicateRecordsSub');
  const dashQualityIssuesSub = document.getElementById('dashQualityIssuesSub');
  const dashQualityScoreSub = document.getElementById('dashQualityScoreSub');
  const sidebarToggleBtn = document.getElementById('sidebarToggleBtn');
  const headerRefreshBtn = document.getElementById('headerRefreshBtn');
  const headerOrgDot = document.getElementById('headerOrgDot');
  const headerOrgName = document.getElementById('headerOrgName');
  const headerEnvBadge = document.getElementById('headerEnvBadge');

  const chartDupsByObject = document.getElementById('chartDupsByObject');
  const chartIssuesByCategory = document.getElementById('chartIssuesByCategory');
  const chartQualityTrend = document.getElementById('chartQualityTrend');
  const chartDupsBadge = document.getElementById('chartDupsBadge');
  const chartIssuesBadge = document.getElementById('chartIssuesBadge');
  const chartTrendBadge = document.getElementById('chartTrendBadge');

  const recentActivityList = document.getElementById('recentActivityList');
  const activityCountBadge = document.getElementById('activityCountBadge');

  const btnQuickScan = document.getElementById('btnQuickScan');
  const btnQuickMerge = document.getElementById('btnQuickMerge');
  const btnQuickFix = document.getElementById('btnQuickFix');
  const btnQuickAudit = document.getElementById('btnQuickAudit');
  const btnQuickExport = document.getElementById('btnQuickExport');
  const btnQuickSync = document.getElementById('btnQuickSync');

  const repExportHistoryBtn = document.getElementById('repExportHistoryBtn');
  const repExportFieldAuditBtn = document.getElementById('repExportFieldAuditBtn');
  const repExportRelatedBtn = document.getElementById('repExportRelatedBtn');

  // Zero-Manual-Pairing Automatic Telemetry Elements
  const indBackendDot = document.getElementById('indBackendDot');
  const indBackendVal = document.getElementById('indBackendVal');
  const indSfTabDot = document.getElementById('indSfTabDot');
  const indSfTabVal = document.getElementById('indSfTabVal');
  const indSfSessionDot = document.getElementById('indSfSessionDot');
  const indSfSessionVal = document.getElementById('indSfSessionVal');
  const indOrgVal = document.getElementById('indOrgVal');
  const indObjectVal = document.getElementById('indObjectVal');
  const tokenBadge = document.getElementById('tokenBadge');

  // EXT-08 UI Elements
  const reversalModal = document.getElementById('reversalModal');
  const reversalModalBody = document.getElementById('reversalModalBody');
  const closeReversalModalBtn = document.getElementById('closeReversalModalBtn');
  const cancelReversalBtn = document.getElementById('cancelReversalBtn');
  const confirmReversalBtn = document.getElementById('confirmReversalBtn');

  // Phase 2: OAuth 2.0 PKCE UI Elements
  const oauthStatusBadge = document.getElementById('oauthStatusBadge');
  const oauthConnectedDetails = document.getElementById('oauthConnectedDetails');
  const oauthEnvVal = document.getElementById('oauthEnvVal');
  const oauthOrgIdVal = document.getElementById('oauthOrgIdVal');
  const oauthInstanceVal = document.getElementById('oauthInstanceVal');
  const oauthApiVerVal = document.getElementById('oauthApiVerVal');
  const oauthConfigGroup = document.getElementById('oauthConfigGroup');
  const oauthConfigTitle = document.getElementById('oauthConfigTitle');
  const oauthEnvSelect = document.getElementById('oauthEnvSelect');
  const oauthClientIdInput = document.getElementById('oauthClientIdInput');
  const connectSfBtn = document.getElementById('connectSfBtn');
  const reconnectSfBtn = document.getElementById('reconnectSfBtn');
  const btnToggleAddOrg = document.getElementById('btnToggleAddOrg');
  const btnCancelAddOrg = document.getElementById('btnCancelAddOrg');
  const disconnectSfBtn = document.getElementById('disconnectSfBtn');
  const oauthFeedback = document.getElementById('oauthFeedback');

  // Phase 2B & 2B.1: Mode Switcher & Salesforce Live Mode UI Elements
  const modeMockBtn = document.getElementById('modeMockBtn');
  const modeLiveBtn = document.getElementById('modeLiveBtn');
  const mockModeContainer = document.getElementById('mockModeContainer');
  const liveModeContainer = document.getElementById('liveModeContainer');
  const liveAuthNotice = document.getElementById('liveAuthNotice');
  const liveObjectSearchInput = document.getElementById('liveObjectSearchInput');
  const liveObjectSelectedValue = document.getElementById('liveObjectSelectedValue');
  const liveObjectRefreshBtn = document.getElementById('liveObjectRefreshBtn');
  const liveObjectDropdown = document.getElementById('liveObjectDropdown');
  const fetchLiveRecordsBtn = document.getElementById('fetchLiveRecordsBtn');
  const fetchLiveBtnText = document.getElementById('fetchLiveBtnText');
  const refreshLiveRecordsBtn = document.getElementById('refreshLiveRecordsBtn');
  const liveQueryFeedback = document.getElementById('liveQueryFeedback');
  const liveTotalCountVal = document.getElementById('liveTotalCountVal');
  const liveLoadedCountVal = document.getElementById('liveLoadedCountVal');
  const liveDupClustersVal = document.getElementById('liveDupClustersVal');
  const liveQualityIssuesVal = document.getElementById('liveQualityIssuesVal');
  const liveRecTabCount = document.getElementById('liveRecTabCount');
  const liveDupTabCount = document.getElementById('liveDupTabCount');
  const liveQualityTabCount = document.getElementById('liveQualityTabCount');
  const livePrevPageBtn = document.getElementById('livePrevPageBtn');
  const liveNextPageBtn = document.getElementById('liveNextPageBtn');
  const livePageIndicator = document.getElementById('livePageIndicator');
  const liveRecordsTableContainer = document.getElementById('liveRecordsTableContainer');
  const liveDuplicateList = document.getElementById('liveDuplicateList');
  const liveDiffTableContainer = document.getElementById('liveDiffTableContainer');
  const liveRegionSelect = document.getElementById('liveRegionSelect');
  const liveEnforceExplicitCheck = document.getElementById('liveEnforceExplicitCheck');
  const liveFieldChecklist = document.getElementById('liveFieldChecklist');
  const liveFieldFilterInput = document.getElementById('liveFieldFilterInput');
  const liveFieldSelectionStatus = document.getElementById('liveFieldSelectionStatus');
  const selectAllMatchFieldsBtn = document.getElementById('selectAllMatchFieldsBtn');
  const clearMatchFieldsBtn = document.getElementById('clearMatchFieldsBtn');
  const runDuplicateDetectionBtn = document.getElementById('runDuplicateDetectionBtn');

  // Scalable Scan & Pagination UI Elements
  const scanJobProgressPanel = document.getElementById('scanJobProgressPanel');
  const scanJobStateBadge = document.getElementById('scanJobStateBadge');
  const scanJobStrategyBadge = document.getElementById('scanJobStrategyBadge');
  const resumeScanJobBtn = document.getElementById('resumeScanJobBtn');
  const cancelScanJobBtn = document.getElementById('cancelScanJobBtn');
  const scanPausedLimitBanner = document.getElementById('scanPausedLimitBanner');
  const scanRetrievalPct = document.getElementById('scanRetrievalPct');
  const scanRetrievalBar = document.getElementById('scanRetrievalBar');
  const scanProcessingPct = document.getElementById('scanProcessingPct');
  const scanProcessingBar = document.getElementById('scanProcessingBar');
  const scanStageText = document.getElementById('scanStageText');
  const scanCntRetrieved = document.getElementById('scanCntRetrieved');
  const scanCntProcessed = document.getElementById('scanCntProcessed');
  const scanCntCandidates = document.getElementById('scanCntCandidates');
  const scanCntGroups = document.getElementById('scanCntGroups');
  const scanApiUsageBadge = document.getElementById('scanApiUsageBadge');

  const liveRecPageSizeSelect = document.getElementById('liveRecPageSizeSelect');
  const livePageInput = document.getElementById('livePageInput');
  const livePageGoBtn = document.getElementById('livePageGoBtn');

  const dupClassFilter = document.getElementById('dupClassFilter');
  const dupMinScoreFilter = document.getElementById('dupMinScoreFilter');
  const dupSortSelect = document.getElementById('dupSortSelect');
  const dupPageSizeSelect = document.getElementById('dupPageSizeSelect');
  const dupPrevPageBtn = document.getElementById('dupPrevPageBtn');
  const dupNextPageBtn = document.getElementById('dupNextPageBtn');
  const dupPageIndicator = document.getElementById('dupPageIndicator');
  const dupPageInput = document.getElementById('dupPageInput');
  const dupPageGoBtn = document.getElementById('dupPageGoBtn');

  function getEffectiveRegion() {
    if (currentMode === 'LIVE' && liveRegionSelect) {
      return liveRegionSelect.value || 'US';
    }
    return (regionSelect ? regionSelect.value : 'US') || 'US';
  }

  function getEffectiveEnforceExplicit() {
    if (currentMode === 'LIVE' && liveEnforceExplicitCheck) {
      return !!liveEnforceExplicitCheck.checked;
    }
    return enforceExplicitCheck ? !!enforceExplicitCheck.checked : false;
  }

  let currentMode = 'LIVE';
  let isSalesforceConnected = false;
  let activeSalesforceInstanceUrl = '';
  let liveRecords = [];
  let liveCurrentPage = 1;
  let liveTotalPages = 1;
  let liveRecPageSize = 50;
  let liveSelectedFields = [];
  let liveEligibleFieldsMeta = [];
  let liveLoadedFieldsObject = null;
  let liveLastScannedClusters = [];
  let liveAnalysisRequestSeq = 0;
  let liveQueryRequestSeq = 0;
  let liveEligibleFieldsRequestSeq = 0;
  let liveTotalSize = 0;
  let liveHasNext = false;
  let liveHasPrev = false;
  let liveFetchedAt = null;

  // Scalable background scan & duplicate pagination state
  let activeScanJobId = null;
  let activeScanJobObject = null;
  let activeScanPollTimer = null;
  let scanPollSeq = 0;
  let dupCurrentPage = 1;
  let dupTotalPages = 1;
  let dupPageSize = 50;
  let dupTotalClusters = 0;
  let dupTotalDupRecords = 0;
  let dupSortBy = 'score_desc';
  let dupClassFilterVal = 'ALL';
  let dupMinScoreVal = null;

  let currentPreviews = [];

  const advancedDetailsToggle = document.getElementById('advancedDetailsToggle');
  const advancedDetailsLabel = document.getElementById('advancedDetailsLabel');
  let showAdvancedDetails = false;
  try {
    showAdvancedDetails = localStorage.getItem('dqm_advanced_details') === 'true';
  } catch (_) {}

  function isAdvancedDetailsEnabled() {
    return !!showAdvancedDetails;
  }

  function buildSalesforceRecordUrl(recordId) {
    const rid = String(recordId || '').trim();
    if (!rid || rid.startsWith('001MOCK') || rid.startsWith('mock')) return '';
    let base = String(activeSalesforceInstanceUrl || '').trim();
    if (!base && oauthInstanceVal && oauthInstanceVal.textContent && oauthInstanceVal.textContent.startsWith('http')) {
      base = oauthInstanceVal.textContent.trim();
    }
    if (!base || !base.startsWith('http')) return '';
    return `${base.replace(/\/+$/, '')}/${encodeURIComponent(rid)}`;
  }

  function renderViewInSalesforceLink(recordId, linkText = 'View in Salesforce') {
    const url = buildSalesforceRecordUrl(recordId);
    if (!url) {
      return isAdvancedDetailsEnabled() && recordId
        ? `<code class="live-record-id">${escapeHtml(String(recordId))}</code>`
        : '<span style="font-size:11px; color:#64748b;">Salesforce Record</span>';
    }
    return `<a class="sf-record-link" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" title="Open record directly in Salesforce">${escapeHtml(linkText)} &#8599;</a>`;
  }

  function syncAdvancedDetailsUi() {
    if (advancedDetailsToggle) advancedDetailsToggle.checked = showAdvancedDetails;
    if (advancedDetailsLabel) {
      advancedDetailsLabel.textContent = showAdvancedDetails ? 'ON' : 'OFF';
      advancedDetailsLabel.style.color = showAdvancedDetails ? '#0284c7' : '#64748b';
    }
    document.querySelectorAll('.advanced-detail-inline').forEach(el => {
      el.classList.toggle('hidden', !showAdvancedDetails);
    });
  }

  if (advancedDetailsToggle) {
    syncAdvancedDetailsUi();
    advancedDetailsToggle.addEventListener('change', () => {
      showAdvancedDetails = !!advancedDetailsToggle.checked;
      try {
        localStorage.setItem('dqm_advanced_details', showAdvancedDetails ? 'true' : 'false');
      } catch (_) {}
      syncAdvancedDetailsUi();
      const activeObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || 'Account';
      if (liveRecords && liveRecords.length > 0) renderLiveRecordsTable(activeObj, liveRecords);
      if (activeWorkspaceCluster && duplicateComparisonWorkspace && !duplicateComparisonWorkspace.classList.contains('hidden')) {
        renderWorkspaceComparison(activeObj, activeWorkspaceCluster, cachedObjectDescribes[activeObj]);
      }
      if (!mergeModal.classList.contains('hidden') && activeMergeProposal) {
        goToWizardStep(currentMergeStep);
      }
    });
  }

  // Mock Mode Tab Switching
  document.querySelectorAll('#mockModeContainer .tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('#mockModeContainer .tab-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('#mockModeContainer .tab-content').forEach(c => c.classList.remove('active'));
      btn.classList.add('active');
      const target = document.getElementById(btn.dataset.tab);
      if (target) target.classList.add('active');

      if (btn.dataset.tab === 'auditTab') {
        loadMergeTransactions(1);
        loadAuditLogs();
      }
    });
  });

  // Audit Subnav Toggle (Persistent Transactions vs Operational Logs)
  if (auditSubMergeBtn && auditSubLogsBtn) {
    auditSubMergeBtn.addEventListener('click', () => {
      auditSubMergeBtn.className = 'btn btn-primary btn-sm';
      auditSubLogsBtn.className = 'btn btn-secondary btn-sm';
      if (mergeTransactionsContainer) mergeTransactionsContainer.classList.remove('hidden');
      if (auditLogContainer) auditLogContainer.classList.add('hidden');
      if (txPaginationBar && totalAuditCount > 0) txPaginationBar.classList.remove('hidden');
      loadMergeTransactions(currentAuditPage);
    });
    auditSubLogsBtn.addEventListener('click', () => {
      auditSubLogsBtn.className = 'btn btn-primary btn-sm';
      auditSubMergeBtn.className = 'btn btn-secondary btn-sm';
      if (auditLogContainer) auditLogContainer.classList.remove('hidden');
      if (mergeTransactionsContainer) mergeTransactionsContainer.classList.add('hidden');
      if (txPaginationBar) txPaginationBar.classList.add('hidden');
      loadAuditLogs();
    });
  }

  // Live Mode Tab Switching
  document.querySelectorAll('#liveTabNav .tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('#liveTabNav .tab-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('#liveModeContainer .tab-content').forEach(c => {
        c.classList.remove('active');
        c.style.display = 'none';
      });
      btn.classList.add('active');
      const target = document.getElementById(btn.dataset.liveTab);
      if (target) {
        target.classList.add('active');
        target.style.display = 'block';
      }
    });
  });

  // Modal Handlers
  const hideModal = () => {
    mergeModal.classList.add('hidden');
    executeMergeBtn.classList.remove('hidden');
    executeMergeBtn.disabled = true;
    executeMergeBtn.textContent = 'Execute Merge';
    dismissModalBtn.textContent = 'Cancel';
  };
  closeModalBtn.addEventListener('click', hideModal);
  dismissModalBtn.addEventListener('click', hideModal);

  const hideReversalModal = () => reversalModal.classList.add('hidden');
  closeReversalModalBtn.addEventListener('click', hideReversalModal);
  cancelReversalBtn.addEventListener('click', hideReversalModal);

  const hideTxDetailModal = () => {
    if (txDetailModal) txDetailModal.classList.add('hidden');
  };
  if (closeTxDetailBtn) closeTxDetailBtn.addEventListener('click', hideTxDetailModal);
  if (dismissTxDetailBtn) dismissTxDetailBtn.addEventListener('click', hideTxDetailModal);

  // =========================================================================
  // Phase 2J: Executive Dashboard & Sidebar Navigation Controller
  // =========================================================================

  const viewMap = {
    dashboardView: { btn: navDashboard, panel: dashboardView },
    duplicatesView: { btn: navDuplicates, panel: duplicatesView },
    qualityView: { btn: navQuality, panel: qualityView },
    proposalsView: { btn: navProposals, panel: proposalsView },
    recoveryView: { btn: navRecovery, panel: recoveryView },
    mergeHistoryView: { btn: navMergeHistory, panel: mergeHistoryView },
    auditLogsView: { btn: navAuditLogs, panel: auditLogsView },
    reportsView: { btn: navReports, panel: reportsView },
    settingsView: { btn: navSettings, panel: settingsView }
  };

  let activeViewId = 'dashboardView';

  function switchView(targetViewId) {
    if (!viewMap[targetViewId]) return;
    activeViewId = targetViewId;

    Object.keys(viewMap).forEach(key => {
      const entry = viewMap[key];
      const isTarget = key === targetViewId;
      if (entry.btn) {
        entry.btn.classList.toggle('active', isTarget);
      }
      if (entry.panel) {
        entry.panel.classList.toggle('active', isTarget);
        entry.panel.classList.toggle('hidden', !isTarget);
        entry.panel.style.display = isTarget ? 'block' : 'none';
      }
    });

    if (targetViewId === 'dashboardView') {
      loadDashboardData();
    } else if (targetViewId === 'duplicatesView') {
      // Duplicates view active
    } else if (targetViewId === 'qualityView') {
      // Quality view active
    } else if (targetViewId === 'proposalsView') {
      loadProposalsSummary();
      loadProposals();
    } else if (targetViewId === 'recoveryView') {
      loadSnapshots();
    } else if (targetViewId === 'mergeHistoryView') {
      loadMergeTransactions(currentAuditPage || 1);
    } else if (targetViewId === 'auditLogsView') {
      loadAuditLogs();
    } else if (targetViewId === 'settingsView') {
      loadOAuthConfig();
      loadOAuthStatus();
      loadAuthorizedOrgs();
      loadLifecycleStatus();
      loadMatchingConfig();
    }
  }
  window.switchView = switchView;

  // Hook sidebar navigation clicks
  Object.keys(viewMap).forEach(key => {
    const entry = viewMap[key];
    if (entry.btn) {
      entry.btn.addEventListener('click', () => switchView(key));
    }
  });

  // Phase 2P: Hook top KPI cards for direct module navigation
  document.querySelectorAll('.dash-card[data-nav-target]').forEach(card => {
    card.addEventListener('click', () => {
      const target = card.getAttribute('data-nav-target');
      if (target && typeof switchView === 'function') {
        switchView(target);
      }
    });
  });

  // Phase 2P: Collapsible Sidebar navigation toggle & persistence
  if (sidebarToggleBtn) {
    sidebarToggleBtn.addEventListener('click', () => {
      const sidebar = document.getElementById('sidebarNav');
      const workbench = document.querySelector('.workbench');
      if (sidebar) {
        const isCollapsed = sidebar.classList.toggle('collapsed');
        if (workbench) workbench.classList.toggle('sidebar-collapsed', isCollapsed);
        try {
          chrome.storage.local.set({ dqm_sidebar_collapsed: isCollapsed }).catch(() => {});
        } catch (_) {}
      }
    });

    // Restore saved sidebar collapse state
    try {
      chrome.storage.local.get(['dqm_sidebar_collapsed'], (res) => {
        if (res && res.dqm_sidebar_collapsed) {
          const sidebar = document.getElementById('sidebarNav');
          const workbench = document.querySelector('.workbench');
          if (sidebar) sidebar.classList.add('collapsed');
          if (workbench) workbench.classList.add('sidebar-collapsed');
        }
      });
    } catch (_) {}
  }

  // Phase 2P: Header refresh action button
  if (headerRefreshBtn) {
    headerRefreshBtn.addEventListener('click', () => {
      headerRefreshBtn.disabled = true;
      loadDashboardData().finally(() => {
        setTimeout(() => { if (headerRefreshBtn) headerRefreshBtn.disabled = false; }, 500);
      });
    });
  }

  // Reports Center Export Buttons
  if (repExportHistoryBtn) {
    repExportHistoryBtn.addEventListener('click', () => downloadCsvExport('transactions'));
  }
  if (repExportFieldAuditBtn) {
    repExportFieldAuditBtn.addEventListener('click', () => downloadCsvExport('fields'));
  }
  if (repExportRelatedBtn) {
    repExportRelatedBtn.addEventListener('click', () => downloadCsvExport('related'));
  }

  // Dashboard Refresh Button
  if (dashRefreshBtn) {
    dashRefreshBtn.addEventListener('click', () => {
      dashRefreshBtn.textContent = 'Refreshing...';
      loadDashboardData().finally(() => {
        setTimeout(() => { if (dashRefreshBtn) dashRefreshBtn.textContent = 'Refresh'; }, 400);
      });
    });
  }

  // Dashboard Quick Action 1: Scan for Duplicates
  if (btnQuickScan) {
    btnQuickScan.addEventListener('click', () => {
      switchView('duplicatesView');
      if (scanBtn) scanBtn.click();
    });
  }

  // Dashboard Quick Action 2: Open Merge Wizard
  if (btnQuickMerge) {
    btnQuickMerge.addEventListener('click', () => {
      if (cachedClusters && cachedClusters.length > 0) {
        const c = cachedClusters[0];
        const sObj = (objectSelect ? objectSelect.value : 'Account') || 'Account';
        openMergeProposal(sObj, c.suggestedMasterId, c.clusterId, c);
      } else {
        switchView('duplicatesView');
        if (scanBtn) scanBtn.click();
      }
    });
  }

  // Dashboard Quick Action 3: Fix Quality Issues
  if (btnQuickFix) {
    btnQuickFix.addEventListener('click', () => {
      switchView('qualityView');
    });
  }

  // Dashboard Quick Action 4: View Audit History
  if (btnQuickAudit) {
    btnQuickAudit.addEventListener('click', () => {
      switchView('mergeHistoryView');
    });
  }

  // Dashboard Quick Action 5: Export CSV
  if (btnQuickExport) {
    btnQuickExport.addEventListener('click', () => {
      downloadCsvExport('transactions');
    });
  }

  // Dashboard Quick Action 6: Sync to Salesforce
  if (btnQuickSync) {
    btnQuickSync.addEventListener('click', async () => {
      if (!isSalesforceConnected) {
        switchView('settingsView');
        showOAuthFeedback('Salesforce is disconnected. Connect to your Developer Org in Settings to synchronize audit logs.', false);
      } else {
        btnQuickSync.disabled = true;
        try {
          await sendApiRequest('/api/audit/sync', { method: 'POST' });
          await loadDashboardData();
        } catch (e) {
          console.warn('Sync attempt:', e.message);
          await loadDashboardData();
        } finally {
          btnQuickSync.disabled = false;
        }
      }
    });
  }

  let cachedClusters = [];

  // Core Dashboard Data Loader
  async function loadDashboardData() {
    try {
      const sObj = (objectSelect ? objectSelect.value : 'Account') || 'Account';

      // 1. Fetch duplicate clusters for active object
      let clusters = [];
      try {
        clusters = await sendApiRequest(`/api/duplicates/${sObj}`);
      } catch (e) {
        console.warn('Could not fetch clusters for', sObj, e.message);
      }
      cachedClusters = Array.isArray(clusters) ? clusters : [];

      // 2. Fetch quality issue previews
      let qualityPreviews = [];
      try {
        qualityPreviews = await sendApiRequest(`/api/quality-issues/${sObj}/previews`);
      } catch (e) {
        console.warn('Could not fetch quality previews:', e.message);
      }

      // 3. Fetch audit transaction summary & recent transactions
      let txData = null;
      try {
        txData = await sendApiRequest('/api/audit/transactions?page=1&pageSize=5');
      } catch (e) {
        console.warn('Could not fetch transaction audit summary:', e.message);
      }

      // 4. Fetch Salesforce audit sync status
      let syncStatus = null;
      try {
        syncStatus = await sendApiRequest('/api/audit/sync-status');
      } catch (e) {
        console.warn('Could not fetch sync status:', e.message);
      }

      // 5. Fetch real backend Dashboard Stats & Quality Intelligence
      let dashStats = null;
      try {
        // Pass the active object so the backend reports the latest completed full scan for THIS
        // sObjectType instead of defaulting to a hardcoded Account sample.
        dashStats = await sendApiRequest(`/api/dashboard/stats?sObjectType=${encodeURIComponent(sObj)}`);
      } catch (_) {}

      let totalRecords = 0;
      if (dashStats && typeof dashStats.totalRecordsScanned === 'number') {
        totalRecords = dashStats.totalRecordsScanned;
      } else if (totalRecordsVal && parseInt(totalRecordsVal.textContent, 10) > 0) {
        totalRecords = parseInt(totalRecordsVal.textContent, 10);
      } else {
        try {
          const scanRes = await sendApiRequest('/api/scan', {
            method: 'POST',
            body: JSON.stringify({ sObjectType: sObj, defaultRegion: 'US', enforceExplicitCountryCode: false })
          });
          if (scanRes && typeof scanRes.totalRecords === 'number') {
            totalRecords = scanRes.totalRecords;
          } else if (scanRes && scanRes.totalRecordsScanned) {
            totalRecords = scanRes.totalRecordsScanned;
          }
        } catch (_) {
          totalRecords = 0;
        }
      }

      if (totalRecordsVal) totalRecordsVal.textContent = totalRecords;
      if (dupClustersVal) dupClustersVal.textContent = cachedClusters.length;
      if (qualityIssuesVal) qualityIssuesVal.textContent = Array.isArray(qualityPreviews) ? qualityPreviews.length : 0;
      if (dupTabCount) dupTabCount.textContent = cachedClusters.length;
      if (qualityTabCount) qualityTabCount.textContent = Array.isArray(qualityPreviews) ? qualityPreviews.length : 0;

      // Count duplicate records in clusters across cached objects
      let totalDupRecords = 0;
      const dupsByObj = {};
      if (Array.isArray(cachedClusters)) {
        let countForSObj = 0;
        cachedClusters.forEach(c => {
          countForSObj += (c.records && c.records.length) || 2;
        });
        dupsByObj[sObj] = countForSObj;
        totalDupRecords += countForSObj;
      } else {
        dupsByObj[sObj] = 0;
      }

      const otherObjects = ['Contact', 'Lead'].filter(o => o !== sObj);
      for (const obj of otherObjects) {
        try {
          const oc = await sendApiRequest(`/api/duplicates/${obj}`);
          let oCount = 0;
          if (Array.isArray(oc)) {
            oc.forEach(c => { oCount += (c.records && c.records.length) || 2; });
          }
          if (oCount > 0) {
            dupsByObj[obj] = oCount;
            totalDupRecords += oCount;
          }
        } catch (_) {}
      }

      const qualityCount = Array.isArray(qualityPreviews) ? qualityPreviews.length : 0;

      // Use real backend Overall Quality Score (fallback cleanly to 100% if no records scanned yet)
      let qualityScoreVal = 100;
      if (dashStats && typeof dashStats.overallQualityScore === 'number') {
        qualityScoreVal = dashStats.overallQualityScore;
      } else if (totalRecords > 0) {
        const defectWeight = (totalDupRecords * 0.45) + (qualityCount * 0.35);
        const cleanRatio = Math.max(0.0, (totalRecords - Math.min(totalRecords, defectWeight)) / totalRecords);
        qualityScoreVal = Math.round(cleanRatio * 100);
      }

      // Query Pending Proposals Count (supports both pendingReview and pendingCount)
      let pendingProposalsCount = 0;
      try {
        const propSummary = await sendApiRequest('/api/proposals/summary?source=LIVE');
        if (propSummary) {
          pendingProposalsCount = propSummary.pendingReview ?? propSummary.pendingCount ?? 0;
        }
      } catch (_) {}

      if (dashPendingProposals) dashPendingProposals.textContent = pendingProposalsCount;
      if (dashPendingProposalsSub) {
        dashPendingProposalsSub.textContent = pendingProposalsCount === 1
          ? '1 Pending Review'
          : `${pendingProposalsCount} Pending Review`;
      }
      if (navProposalBadge) {
        navProposalBadge.textContent = pendingProposalsCount;
        if (pendingProposalsCount > 0) {
          navProposalBadge.classList.remove('hidden');
        } else {
          navProposalBadge.classList.add('hidden');
        }
      }

      // Update header org pill context
      if (headerOrgName && orgNameDisplay) {
        headerOrgName.textContent = orgNameDisplay.textContent || 'Not Connected';
      }
      if (headerEnvBadge && orgEnvBadge) {
        const envText = (orgEnvBadge.textContent || 'DEVELOPER').replace('[FIXTURE]', '').trim();
        headerEnvBadge.textContent = envText;
        headerEnvBadge.className = `header-env-badge badge-${envText.toLowerCase()}`;
      }

      // Update Top Summary KPI Cards
      // Finding F-3: a bounded sample must be labelled as such, never presented as full totals.
      const isSample = Boolean(dashStats && dashStats.isSample);
      const sampleLimit = (dashStats && dashStats.sampleLimit) || 200;
      if (dashTotalRecords) dashTotalRecords.textContent = totalRecords;
      if (dashTotalRecordsSub) {
        dashTotalRecordsSub.textContent = isSample
          ? (dashStats.sampleBadge || `Sample (Oldest ${sampleLimit} Records)`)
          : `${sObj} Scanned Dataset`;
        dashTotalRecordsSub.classList.toggle('sample-data-badge', isSample);
        dashTotalRecordsSub.title = isSample
          ? `Showing a bounded ${sampleLimit}-record sample. Run a full scan for complete totals.`
          : (dashStats && dashStats.scanId ? `Full scan ${dashStats.scanId}` : 'Full scan totals');
      }

      if (dashDuplicateRecords) dashDuplicateRecords.textContent = totalDupRecords;
      if (dashDuplicateRecordsSub) dashDuplicateRecordsSub.textContent = `${cachedClusters.length} Cluster${cachedClusters.length === 1 ? '' : 's'} Identified`;

      if (dashQualityIssues) dashQualityIssues.textContent = qualityCount;
      if (dashQualityIssuesSub) dashQualityIssuesSub.textContent = 'Phone, Email & Required Fields';

      if (dashQualityScore) dashQualityScore.textContent = `${qualityScoreVal}%`;
      const scoreBar = document.getElementById('dashQualityScoreBar');
      if (scoreBar) {
        scoreBar.style.width = `${Math.max(0, Math.min(100, qualityScoreVal))}%`;
        scoreBar.style.background = qualityScoreVal >= 85 ? '#15803d' : (qualityScoreVal >= 65 ? '#2563eb' : '#d97706');
      }
      if (dashQualityScoreSub) {
        if (qualityScoreVal >= 85) {
          dashQualityScoreSub.textContent = 'Good Hygiene';
          dashQualityScoreSub.style.color = '#15803d';
        } else if (qualityScoreVal >= 65) {
          dashQualityScoreSub.textContent = 'Moderate • Review Recommended';
          dashQualityScoreSub.style.color = '#2563eb';
        } else {
          dashQualityScoreSub.textContent = 'Action Required';
          dashQualityScoreSub.style.color = '#b45309';
        }
      }

      // Update Salesforce Sync Pill
      if (dashSyncPill && syncStatus) {
        const syncedNum = syncStatus.syncedToSalesforce ?? syncStatus.syncedCount ?? 0;
        const pendingNum = syncStatus.pendingSync ?? syncStatus.pendingCount ?? 0;
        if (syncStatus.salesforceConnected) {
          dashSyncPill.className = 'dash-sync-pill';
          dashSyncPill.textContent = `Org Connected (${syncedNum} Synced)`;
        } else {
          dashSyncPill.className = 'dash-sync-pill warning';
          dashSyncPill.textContent = `Org Disconnected (${pendingNum} Pending)`;
        }
      }

      // Render 3 Pure SVG Charts
      renderDupsByObjectChart(dupsByObj);
      renderQualityIssuesByCategoryChart(qualityPreviews, totalDupRecords);
      renderQualityTrendChart(txData ? txData.summary : null);

      // Populate Recent Activity Feed
      populateRecentActivityList(txData, syncStatus, sObj, totalRecords, cachedClusters.length, qualityCount);

    } catch (err) {
      console.error('Error loading dashboard data:', err);
    }
  }
  window.loadDashboardData = loadDashboardData;

  // 1. Pure SVG Bar Chart: Duplicate Records by Object
  function renderDupsByObjectChart(dupsByObj) {
    if (!chartDupsByObject) return;
    const entries = Object.entries(dupsByObj || {}).filter(([_, count]) => count > 0);
    const total = entries.reduce((sum, [_, count]) => sum + count, 0);

    if (chartDupsBadge) chartDupsBadge.textContent = `${total} Total`;

    if (total === 0) {
      chartDupsByObject.innerHTML = `
        <div class="chart-empty-state">
          <strong style="color:#334155; font-size:12px;">No duplicate records found</strong>
          <span style="font-size:11px; color:#64748b; margin-top:2px;">Scanned objects currently have zero duplicate clusters.</span>
        </div>
      `;
      return;
    }

    const barColors = ['#2563eb', '#0284c7', '#0f766e', '#475569'];
    const maxVal = Math.max(1, ...entries.map(([_, count]) => count));
    const trackWidth = 175;
    const trackX = 135;

    const bars = entries.slice(0, 4).map(([name, count], idx) => {
      const y = 16 + (idx * 34);
      const barWidth = Math.max(8, Math.round((count / maxVal) * trackWidth));
      const pct = Math.round((count / total) * 100);
      const color = barColors[idx % barColors.length];
      return `
        <g>
          <text x="8" y="${y + 12}" font-size="11" font-weight="600" fill="#334155">${escapeHtml(name)}</text>
          <rect x="${trackX}" y="${y}" width="${trackWidth}" height="14" rx="4" fill="#f1f5f9" />
          <rect x="${trackX}" y="${y}" width="${barWidth}" height="14" rx="4" fill="${color}" />
          <text x="${trackX + trackWidth + 10}" y="${y + 11}" font-size="10.5" font-weight="600" fill="#0f172a">${count} (${pct}%)</text>
        </g>
      `;
    }).join('');

    chartDupsByObject.innerHTML = `
      <svg viewBox="0 0 390 156" width="100%" height="156" style="display:block;" role="img" aria-label="Duplicate distribution by object">
        <line x1="${trackX}" y1="8" x2="${trackX}" y2="146" stroke="#e2e8f0" stroke-width="1" />
        ${bars}
      </svg>
    `;
  }

  // 2. Pure SVG Horizontal Bar Chart: Quality Issues by Category
  function renderQualityIssuesByCategoryChart(previews, dupRecords) {
    if (!chartIssuesByCategory) return;

    let phoneCount = 0;
    let emailCount = 0;
    let missingCount = 0;

    if (Array.isArray(previews)) {
      previews.forEach(p => {
        const rule = String(p.ruleApplied || p.issueType || '').toUpperCase();
        if (rule.includes('PHONE')) phoneCount++;
        else if (rule.includes('EMAIL')) emailCount++;
        else if (rule.includes('MANDATORY') || rule.includes('MISSING')) missingCount++;
      });
    }

    const categories = [
      { name: 'Phone Normalization', count: phoneCount, color: '#2563eb', bg: '#eff6ff' },
      { name: 'Email Syntax Validation', count: emailCount, color: '#d97706', bg: '#fffbeb' },
      { name: 'Missing Required Fields', count: missingCount, color: '#b91c1c', bg: '#fef2f2' },
      { name: 'Duplicate Clusters', count: dupRecords, color: '#475569', bg: '#f1f5f9' }
    ];

    const totalIssues = phoneCount + emailCount + missingCount + dupRecords;
    if (chartIssuesBadge) chartIssuesBadge.textContent = `${totalIssues} Issues`;

    if (totalIssues === 0) {
      chartIssuesByCategory.innerHTML = `
        <div class="chart-empty-state">
          <strong style="color:#334155; font-size:12px;">No quality issues detected</strong>
          <span style="font-size:11px; color:#64748b; margin-top:2px;">All evaluated phone, email, and mandatory fields passed validation.</span>
        </div>
      `;
      return;
    }

    const maxVal = Math.max(1, ...categories.map(c => c.count));
    const trackWidth = 170;
    const trackX = 175;

    const bars = categories.map((cat, idx) => {
      const y = 14 + (idx * 34);
      const barWidth = cat.count > 0 ? Math.max(6, Math.round((cat.count / maxVal) * trackWidth)) : 0;
      const pct = totalIssues > 0 ? Math.round((cat.count / totalIssues) * 100) : 0;
      return `
        <g>
          <text x="8" y="${y + 11.5}" font-size="11" font-weight="600" fill="#334155">${escapeHtml(cat.name)}</text>
          <rect x="${trackX}" y="${y}" width="${trackWidth}" height="14" rx="4" fill="#f1f5f9" />
          <rect x="${trackX}" y="${y}" width="${barWidth}" height="14" rx="4" fill="${cat.color}" />
          <rect x="${trackX + trackWidth + 8}" y="${y}" width="58" height="14" rx="4" fill="${cat.bg}" />
          <text x="${trackX + trackWidth + 37}" y="${y + 10.5}" text-anchor="middle" font-size="10" font-weight="600" fill="${cat.color}">${cat.count} (${pct}%)</text>
        </g>
      `;
    }).join('');

    chartIssuesByCategory.innerHTML = `
      <svg viewBox="0 0 430 156" width="100%" height="156" style="display:block;" role="img" aria-label="Quality issues by category">
        ${bars}
      </svg>
    `;
  }

  // 3. Pure SVG Line Chart: Data Quality Trend
  function renderQualityTrendChart(summary) {
    if (!chartQualityTrend) return;

    const byDate = (summary && summary.byDate) || {};
    const dateEntries = Object.entries(byDate).sort(([a], [b]) => a.localeCompare(b));

    if (dateEntries.length === 0) {
      chartQualityTrend.innerHTML = `
        <div class="chart-empty-state">
          <strong style="color:#334155; font-size:12px;">No historical trend data available yet</strong>
          <span style="font-size:11px; color:#64748b; margin-top:2px;">Execute scans or merge operations to record activity over time.</span>
        </div>
      `;
      if (chartTrendBadge) chartTrendBadge.textContent = 'Baseline';
      return;
    }

    if (chartTrendBadge) chartTrendBadge.textContent = `${dateEntries.length} Date Point${dateEntries.length === 1 ? '' : 's'}`;

    const width = 760;
    const height = 148;
    const padLeft = 42;
    const padRight = 32;
    const padTop = 22;
    const padBottom = 26;

    const innerWidth = width - padLeft - padRight;
    const innerHeight = height - padTop - padBottom;

    const values = dateEntries.map(([_, v]) => v);
    const maxVal = Math.max(1, ...values);
    const minVal = 0;

    const points = dateEntries.map(([date, val], idx) => {
      const x = padLeft + (dateEntries.length > 1 ? (idx / (dateEntries.length - 1)) * innerWidth : innerWidth / 2);
      const y = padTop + innerHeight - ((val - minVal) / (maxVal - minVal)) * innerHeight;
      return { x, y, date, val };
    });

    const pathData = points.map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');

    const nodes = points.map(p => `
      <g>
        <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4.5" fill="#ffffff" stroke="#2563eb" stroke-width="2.5" />
        <text x="${p.x.toFixed(1)}" y="${(p.y - 9).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#0f172a">${p.val}</text>
        <text x="${p.x.toFixed(1)}" y="${(height - 7).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="500" fill="#64748b">${p.date.slice(5)}</text>
      </g>
    `).join('');

    chartQualityTrend.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" style="display:block;" role="img" aria-label="Merge and quality activity trend">
        <line x1="${padLeft}" y1="${padTop}" x2="${width - padRight}" y2="${padTop}" stroke="#f1f5f9" stroke-dasharray="3 3" />
        <line x1="${padLeft}" y1="${padTop + innerHeight / 2}" x2="${width - padRight}" y2="${padTop + innerHeight / 2}" stroke="#f1f5f9" stroke-dasharray="3 3" />
        <line x1="${padLeft}" y1="${height - padBottom}" x2="${width - padRight}" y2="${height - padBottom}" stroke="#cbd5e1" stroke-width="1" />
        <path d="${pathData}" fill="none" stroke="#2563eb" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
        ${nodes}
      </svg>
    `;
  }

  // 4. Populate Recent Activity List
  function populateRecentActivityList(txData, syncStatus, sObj, totalRecords, dupClusters, qualityCount) {
    if (!recentActivityList) return;

    const activities = [];

    // Scan activity
    activities.push({
      badge: 'SCAN',
      badgeClass: 'badge-info',
      title: `Dataset Scan • ${escapeHtml(sObj)}`,
      detail: `${totalRecords} records evaluated • ${dupClusters} duplicate cluster${dupClusters === 1 ? '' : 's'} identified`,
      time: 'Latest scan'
    });

    // Quality rule proposals activity
    activities.push({
      badge: 'CLEANUP',
      badgeClass: 'badge-warning',
      title: 'Quality Cleansing Rules',
      detail: `${qualityCount} formatting and hygiene cleanups ready for review`,
      time: 'Active proposals'
    });

    // Recent merge transactions
    const recentTxs = Array.isArray(txData) ? txData : (txData && Array.isArray(txData.transactions) ? txData.transactions : []);
    if (recentTxs.length > 0) {
      recentTxs.slice(0, 3).forEach(tx => {
        let badgeClass = 'badge-info';
        if (tx.status === 'SUCCESS') badgeClass = 'badge-success';
        else if (tx.status === 'FAILED') badgeClass = 'badge-danger';
        else if (tx.status === 'PARTIAL' || tx.status === 'PARTIALLY_COMPLETED') badgeClass = 'badge-warning';

        activities.push({
          badge: tx.status || 'MERGE',
          badgeClass: badgeClass,
          title: `Merge ${escapeHtml(tx.transactionId)}`,
          detail: `Master: ${escapeHtml(tx.masterRecordId || 'N/A')} • Target: ${escapeHtml(tx.sObjectType || sObj)}`,
          time: tx.createdAt ? tx.createdAt.slice(0, 10) : 'Recent'
        });
      });
    }

    // Salesforce Audit Sync Activity
    if (syncStatus) {
      const syncedNum = syncStatus.syncedToSalesforce ?? syncStatus.syncedCount ?? 0;
      const pendingNum = syncStatus.pendingSync ?? syncStatus.pendingCount ?? 0;
      activities.push({
        badge: syncStatus.salesforceConnected ? 'SYNCED' : 'PENDING',
        badgeClass: syncStatus.salesforceConnected ? 'badge-success' : 'badge-warning',
        title: 'Salesforce Audit Sync',
        detail: syncStatus.salesforceConnected
          ? `${syncedNum} transactions synchronized with active org`
          : `${pendingNum} transactions queued locally (Org disconnected)`,
        time: 'Sync state'
      });
    }

    if (activityCountBadge) activityCountBadge.textContent = `${activities.length} Events`;

    recentActivityList.innerHTML = activities.map(act => `
      <div class="activity-item">
        <div class="activity-content" style="width:100%;">
          <div class="activity-title">
            <span>${act.title}</span>
            <span class="activity-badge ${act.badgeClass}">${act.badge}</span>
          </div>
          <div class="activity-detail">${act.detail}</div>
          <div class="activity-time">${act.time}</div>
        </div>
      </div>
    `).join('');
  }

  // Phase 2M: Real-Time Active Salesforce Org Status Bar & Auto-Reconnection
  const orgStatusDot = document.getElementById('orgStatusDot');
  const orgStatusTitle = document.getElementById('orgStatusTitle');
  const orgNameDisplay = document.getElementById('orgNameDisplay');
  const orgIdDisplay = document.getElementById('orgIdDisplay');
  const orgEnvBadge = document.getElementById('orgEnvBadge');
  const orgConnBadge = document.getElementById('orgConnBadge');
  const orgLastSyncText = document.getElementById('orgLastSyncText');
  const orgActionBtn = document.getElementById('orgActionBtn');

  function renderOrgStatusBar(ctx) {
    if (!ctx) return;
    const headerSfPill = document.getElementById('headerSfPill');

    if (ctx.status === 'CONNECTED' && ctx.authorized) {
      const isMock = !!(ctx.isMock || ctx.isFixture);
      isSalesforceConnected = !isMock;
      updateLiveModeState();

      if (oauthStatusBadge && (oauthStatusBadge.textContent === 'Not Connected' || !oauthStatusBadge.textContent)) {
        oauthStatusBadge.textContent = isMock ? 'Connected [MOCK FIXTURE]' : 'Connected';
        oauthStatusBadge.className = isMock ? 'status-badge status-warning' : 'status-badge status-connected';
        if (oauthConnectedDetails) oauthConnectedDetails.classList.remove('hidden');
        if (oauthConfigGroup) oauthConfigGroup.classList.add('hidden');
        if (btnCancelAddOrg) btnCancelAddOrg.classList.add('hidden');
        if (reconnectSfBtn) reconnectSfBtn.classList.add('hidden');
        if (btnToggleAddOrg) btnToggleAddOrg.classList.remove('hidden');
        if (disconnectSfBtn) disconnectSfBtn.classList.remove('hidden');
        if (oauthEnvVal) {
          const envUpper = (ctx.environment || 'DEVELOPER').toUpperCase();
          oauthEnvVal.textContent = isMock ? `${envUpper} [MOCK FIXTURE]` : (envUpper === 'DEVELOPER' ? 'Developer Edition Org' : (envUpper === 'SANDBOX' ? 'Sandbox / Test' : 'Production / Enterprise'));
        }
          if (ctx.instanceUrl) activeSalesforceInstanceUrl = ctx.instanceUrl;
        setActiveOrgContext(ctx.environment, ctx.orgId, ctx.orgName);
        if (oauthOrgIdVal) oauthOrgIdVal.textContent = ctx.orgId || '-';
        if (oauthInstanceVal) oauthInstanceVal.textContent = ctx.instanceUrl || '-';
        if (oauthApiVerVal) oauthApiVerVal.textContent = isMock ? 'Simulated REST v60.0' : 'REST v60.0';
      }

      if (orgStatusDot) orgStatusDot.className = isMock ? 'org-status-dot warning' : 'org-status-dot connected';
      if (headerSfPill) headerSfPill.className = 'header-status-pill ' + (isMock ? 'pill-neutral' : 'pill-connected');
      if (orgConnBadge) orgConnBadge.textContent = isMock ? 'Mock Active' : 'Connected';
      if (headerOrgName) headerOrgName.textContent = ctx.orgName || (isMock ? '[FIXTURE] Mock Org' : 'Developer Edition OrgA');
      if (orgActionBtn) orgActionBtn.classList.add('hidden');

      if (orgStatusTitle) orgStatusTitle.textContent = isMock ? 'Salesforce [MOCK FIXTURE]:' : 'Salesforce Connected:';
      if (orgNameDisplay) orgNameDisplay.textContent = ctx.orgName || (isMock ? '[FIXTURE] Mock Org' : 'Developer Edition OrgA');
    } else if (ctx.status === 'AUTHORIZATION_REQUIRED') {
      if (orgStatusDot) orgStatusDot.className = 'org-status-dot warning';
      if (headerSfPill) headerSfPill.className = 'header-status-pill pill-disconnected';
      if (orgConnBadge) orgConnBadge.textContent = 'Disconnected';
      if (headerOrgName) headerOrgName.textContent = ctx.hostname || 'Auth Required';
      if (orgActionBtn) {
        orgActionBtn.textContent = 'Connect';
        orgActionBtn.classList.remove('hidden');
        orgActionBtn.onclick = () => { if (typeof switchView === 'function') switchView('settingsView'); };
      }
    } else if (ctx.status === 'CONNECTION_EXPIRED') {
      isSalesforceConnected = false;
      updateLiveModeState('EXPIRED');
      if (orgStatusDot) orgStatusDot.className = 'org-status-dot error';
      if (headerSfPill) headerSfPill.className = 'header-status-pill pill-error';
      if (orgConnBadge) orgConnBadge.textContent = 'Disconnected';
      if (headerOrgName) headerOrgName.textContent = ctx.orgName || ctx.hostname || 'Session Expired';
      if (orgActionBtn) {
        orgActionBtn.textContent = 'Reconnect';
        orgActionBtn.classList.remove('hidden');
        orgActionBtn.onclick = () => { if (typeof switchView === 'function') switchView('settingsView'); };
      }
    } else if (ctx.status === 'LOGIN_PAGE') {
      if (orgStatusDot) orgStatusDot.className = 'org-status-dot warning';
      if (headerSfPill) headerSfPill.className = 'header-status-pill pill-neutral';
      if (orgConnBadge) orgConnBadge.textContent = 'Authenticating';
      if (headerOrgName) headerOrgName.textContent = ctx.hostname || 'login.salesforce.com';
      if (orgActionBtn) orgActionBtn.classList.add('hidden');
    } else if (ctx.status === 'LOGGED_OUT' || ctx.status === 'BACKEND_OFFLINE') {
      isSalesforceConnected = false;
      updateLiveModeState('NOT_CONNECTED');
      if (orgStatusDot) orgStatusDot.className = 'org-status-dot error';
      if (headerSfPill) headerSfPill.className = 'header-status-pill pill-disconnected';
      if (orgConnBadge) orgConnBadge.textContent = 'Disconnected';
      if (headerOrgName) headerOrgName.textContent = '-';
      if (orgActionBtn) orgActionBtn.classList.add('hidden');
    } else {
      if (!isSalesforceConnected) {
        if (orgStatusDot) orgStatusDot.className = 'org-status-dot disconnected';
        if (headerSfPill) headerSfPill.className = 'header-status-pill pill-disconnected';
        if (orgConnBadge) orgConnBadge.textContent = 'Disconnected';
        if (headerOrgName) headerOrgName.textContent = '-';
      }
      if (orgActionBtn) orgActionBtn.classList.add('hidden');
    }
  }

  let lastTelemetryBackendStatus = null;
  let lastTelemetryOrgId = null;

  function renderTelemetryIndicators(snapshot) {
    if (!snapshot) return;
    const backend = snapshot.backend || {};
    const sfTab = snapshot.salesforceTab || {};
    const org = snapshot.orgContext || {};
    const obj = snapshot.objectContext || {};
    if (org.instanceUrl) activeSalesforceInstanceUrl = org.instanceUrl;
    if (org.environment || org.orgId) setActiveOrgContext(org.environment, org.orgId, org.orgName);

    const backendUp = backend.status === 'CONNECTED';
    const backendErr = backend.status === 'ERROR';
    const chipBackend = document.getElementById('chipBackend');
    if (indBackendDot) indBackendDot.className = 'chip-dot ' + (backendUp ? 'chip-ok' : 'chip-err');
    if (indBackendVal) indBackendVal.textContent = backendUp ? 'Running' : (backendErr ? 'Error' : 'Stopped');
    if (chipBackend) chipBackend.className = 'header-status-pill ' + (backendUp ? 'pill-connected' : (backendErr ? 'pill-error' : 'pill-disconnected'));

    if (tokenBadge) {
      if (backendUp) {
        tokenBadge.textContent = '256-bit Auto';
        tokenBadge.className = 'tag tag-token';
      } else {
        tokenBadge.textContent = 'Backend Offline';
        tokenBadge.className = 'tag tag-env';
      }
    }

    const tabDetected = !!sfTab.tabDetected;
    if (indSfTabDot) indSfTabDot.className = 'chip-dot ' + (tabDetected ? 'chip-ok' : 'chip-off');
    if (indSfTabVal) {
      indSfTabVal.textContent = tabDetected
        ? `Detected (${(sfTab.environment || 'PRODUCTION').toUpperCase()})`
        : 'Not Detected';
    }

    const tabAuth = tabDetected && !!sfTab.tabAuthenticated;
    const oauthExpired = org.status === 'CONNECTION_EXPIRED';
    if (indSfSessionDot) {
      indSfSessionDot.className = 'chip-dot ' + (oauthExpired ? 'chip-err' : (tabAuth ? (org.authorized ? 'chip-ok' : 'chip-warn') : 'chip-off'));
    }
    if (indSfSessionVal) {
      if (oauthExpired) {
        indSfSessionVal.textContent = 'OAuth Expired (Reconnect)';
      } else if (tabAuth) {
        indSfSessionVal.textContent = org.authorized ? 'Authenticated' : 'Tab Auth / OAuth Required';
      } else if (tabDetected && sfTab.isLoginPage) {
        indSfSessionVal.textContent = 'Not Authenticated (Login Page)';
      } else {
        indSfSessionVal.textContent = 'Not Authenticated';
      }
    }

    if (indOrgVal) {
      if (org.orgName && org.orgId) {
        indOrgVal.textContent = `${org.orgName} (${org.orgId})`;
      } else if (org.orgName) {
        indOrgVal.textContent = org.orgName;
      } else if (sfTab.myDomain) {
        indOrgVal.textContent = `${sfTab.myDomain} (${(sfTab.environment || 'SALESFORCE').toUpperCase()})`;
      } else {
        indOrgVal.textContent = 'None';
      }
    }

    const activeObjName = (sfTab && sfTab.sObjectType) || (obj && obj.sObjectType) || null;
    const activeRecId = (sfTab && sfTab.recordId) || (obj && obj.recordId) || null;
    if (indObjectVal) {
      if (activeObjName && activeRecId) {
        indObjectVal.textContent = `${activeObjName} (${activeRecId})`;
      } else {
        indObjectVal.textContent = activeObjName || 'None';
      }
    }

    // Automatically sync OAuth / Dashboard data when backend comes online or org switches
    const transitionedOnline = backendUp && lastTelemetryBackendStatus !== 'CONNECTED';
    const switchedOrg = backendUp && org.orgId && lastTelemetryOrgId && org.orgId !== lastTelemetryOrgId;
    lastTelemetryBackendStatus = backend.status || null;
    if (org.orgId) lastTelemetryOrgId = org.orgId;

    if (transitionedOnline || switchedOrg) {
      if (switchedOrg) {
        liveRecords = [];
        if (liveObjectDropdown) liveObjectDropdown.innerHTML = '';
        if (liveRecordsTableContainer) liveRecordsTableContainer.innerHTML = `<div class="empty-state">Organization switched (${escapeHtml(org.orgId || '')}). Select an object and click Fetch Live Records.</div>`;
        if (liveDuplicateList) liveDuplicateList.innerHTML = '<div class="empty-state">Fetch live records to detect duplicate clusters.</div>';
        if (liveDiffTableContainer) liveDiffTableContainer.innerHTML = '<div class="empty-state">Fetch live records to analyze quality issues.</div>';
        if (typeof closeAndResetComparisonWorkspace === 'function') closeAndResetComparisonWorkspace();
      }
      loadOAuthConfig();
      loadOAuthStatus();
      loadAuthorizedOrgs();
      loadDashboardData();
      checkDevTestingStatus();
      syncDynamicOrgObjects(true);
    }
  }

  // Initial fetch of active org context and live telemetry snapshot
  chrome.runtime.sendMessage({ type: 'GET_ACTIVE_ORG_CONTEXT' }, (res) => {
    if (res) renderOrgStatusBar(res);
  });
  chrome.runtime.sendMessage({ type: 'GET_CONNECTION_SNAPSHOT' }, (snap) => {
    if (snap) renderTelemetryIndicators(snap);
  });

  // Listen for real-time backend discovery, org context, and active tab changes
  if (chrome.runtime && chrome.runtime.onMessage && typeof chrome.runtime.onMessage.addListener === 'function') {
    chrome.runtime.onMessage.addListener((msg) => {
      if (!msg) return;
      if (msg.type === 'ORG_CONTEXT_CHANGED' && msg.payload) {
        renderOrgStatusBar(msg.payload);
      } else if (msg.type === 'CONNECTION_STATE_CHANGED' && msg.payload) {
        renderTelemetryIndicators(msg.payload);
        if (msg.payload.orgContext) {
          renderOrgStatusBar(msg.payload.orgContext);
        }
      } else if (msg.type === 'CONTEXT_UPDATED' && msg.payload && indObjectVal) {
        const o = msg.payload.sObjectType || 'None';
        indObjectVal.textContent = msg.payload.recordId ? `${o} (${msg.payload.recordId})` : o;
      }
    });
  }

  // Auto-detect context from content script
  chrome.runtime.sendMessage({ type: 'GET_CURRENT_CONTEXT' }, (res) => {
    if (res && res.sObjectType && objectSelect) {
      for (let i = 0; i < objectSelect.options.length; i++) {
        if (objectSelect.options[i].value.toLowerCase() === res.sObjectType.toLowerCase()) {
          objectSelect.selectedIndex = i;
          break;
        }
      }
    }
  });

  // Zero-Manual-Pairing: Automatic session bootstrap via Native Messaging
  function initializeAutomaticSession() {
    chrome.runtime.sendMessage({ type: 'ENSURE_SESSION' }, (res) => {
      if (!res) {
        if (tokenBadge) {
          tokenBadge.textContent = 'Worker Offline';
          tokenBadge.className = 'tag tag-env';
        }
        return;
      }
      if (res.snapshot) {
        renderTelemetryIndicators(res.snapshot);
      }
      if (res.status === 'CONNECTED') {
        if (tokenBadge) {
          tokenBadge.textContent = '256-bit Auto';
          tokenBadge.className = 'tag tag-token';
        }
        loadOAuthConfig();
        loadOAuthStatus();
        loadAuthorizedOrgs();
      } else {
        if (tokenBadge) {
          tokenBadge.textContent = 'Backend Offline';
          tokenBadge.className = 'tag tag-env';
        }
      }
    });
  }
  initializeAutomaticSession();
  loadDashboardData();
  checkDevTestingStatus();

  // Phase 2: OAuth Helper Functions
  function showOAuthFeedback(message, isSuccess) {
    if (!oauthFeedback) return;
    oauthFeedback.className = 'oauth-feedback ' + (isSuccess ? 'success' : 'error');
    oauthFeedback.textContent = message;
    oauthFeedback.classList.remove('hidden');
    if (isSuccess) {
      setTimeout(() => {
        oauthFeedback.classList.add('hidden');
      }, 6000);
    }
  }

  async function loadOAuthConfig() {
    try {
      const cfg = await sendApiRequest('/api/oauth/config');
      if (cfg && cfg.clientId && oauthClientIdInput) {
        oauthClientIdInput.value = cfg.clientId;
      }
      if (cfg && cfg.loginEnv && oauthEnvSelect) {
        oauthEnvSelect.value = cfg.loginEnv;
      }
    } catch (e) {
      console.warn('Could not load OAuth config:', e.message);
    }
  }

  async function loadOAuthStatus() {
    try {
      const status = await sendApiRequest('/api/oauth/status');
      if (!status) return;

      const isMock = !!(status.isMock || status.isFixture);

      if (status.status === 'CONNECTED') {
        isSalesforceConnected = !isMock;
        updateLiveModeState();
        oauthStatusBadge.textContent = isMock ? 'Connected [MOCK FIXTURE]' : 'Connected';
        oauthStatusBadge.className = isMock ? 'status-badge status-warning' : 'status-badge status-connected';
        oauthConnectedDetails.classList.remove('hidden');

        // Connected: hide the Consumer Key form container and connect button
        oauthConfigGroup.classList.add('hidden');
        if (btnCancelAddOrg) btnCancelAddOrg.classList.add('hidden');
        if (oauthConfigTitle) oauthConfigTitle.textContent = 'Connect Another Salesforce Organization';

        if (reconnectSfBtn) reconnectSfBtn.classList.add('hidden');
        if (btnToggleAddOrg) btnToggleAddOrg.classList.remove('hidden');
        if (disconnectSfBtn) disconnectSfBtn.classList.remove('hidden');

        let envLabel = 'Production / Enterprise';
        if (isMock) {
          envLabel = `${status.environment || 'MOCK'} [MOCK FIXTURE]`;
        } else if (status.environment === 'DEVELOPER') {
          envLabel = 'Developer Edition Org';
        } else if (status.environment === 'SANDBOX') {
          envLabel = 'Sandbox / Test';
        }
        oauthEnvVal.textContent = envLabel;
        setActiveOrgContext(status.environment, status.orgId, status.orgName);
        oauthOrgIdVal.textContent = status.orgId || '-';
        if (status.instanceUrl) activeSalesforceInstanceUrl = status.instanceUrl;
        oauthInstanceVal.textContent = status.instanceUrl || '-';
        oauthApiVerVal.textContent = isMock ? 'Simulated REST v60.0' : (status.verifiedApiVersion || 'REST v60.0');
      } else if (status.status === 'CONNECTION_EXPIRED') {
        isSalesforceConnected = false;
        updateLiveModeState('EXPIRED');
        oauthStatusBadge.textContent = 'Connection Expired';
        oauthStatusBadge.className = 'status-badge status-expired';
        oauthConnectedDetails.classList.remove('hidden');

        // Expired: keep Consumer Key input hidden by default, surface Reconnect action
        oauthConfigGroup.classList.add('hidden');
        if (btnCancelAddOrg) btnCancelAddOrg.classList.add('hidden');
        if (reconnectSfBtn) {
          reconnectSfBtn.classList.remove('hidden');
          reconnectSfBtn.disabled = false;
          reconnectSfBtn.textContent = 'Reconnect Salesforce';
        }
        if (btnToggleAddOrg) btnToggleAddOrg.classList.remove('hidden');
        if (disconnectSfBtn) disconnectSfBtn.classList.remove('hidden');

        let envLabel = status.environment === 'DEVELOPER' ? 'Developer Edition Org' : (status.environment === 'SANDBOX' ? 'Sandbox / Test' : 'Production');
        oauthEnvVal.textContent = envLabel;
        oauthOrgIdVal.textContent = status.orgId || '-';
        if (status.instanceUrl) activeSalesforceInstanceUrl = status.instanceUrl;
        oauthInstanceVal.textContent = status.instanceUrl || '-';
        oauthApiVerVal.textContent = status.verifiedApiVersion || 'REST v60.0 (Session Expired)';
        showOAuthFeedback(status.oauthError || 'Saved Salesforce OAuth connection expired or was revoked. Click Reconnect Salesforce to re-authorize.', false);
      } else {
        isSalesforceConnected = false;
        updateLiveModeState('NOT_CONNECTED');
        oauthStatusBadge.textContent = 'Not Connected';
        oauthStatusBadge.className = 'status-badge status-not-connected';
        oauthConnectedDetails.classList.add('hidden');

        // Initial setup / not connected: show Consumer Key form directly
        oauthConfigGroup.classList.remove('hidden');
        if (oauthConfigTitle) oauthConfigTitle.textContent = 'Connect Salesforce Organization (OAuth 2.0 PKCE)';
        if (btnCancelAddOrg) btnCancelAddOrg.classList.add('hidden');
        if (reconnectSfBtn) reconnectSfBtn.classList.add('hidden');
        if (btnToggleAddOrg) btnToggleAddOrg.classList.add('hidden');
        if (disconnectSfBtn) disconnectSfBtn.classList.add('hidden');
      }
      loadAuthorizedOrgs();
      checkDevTestingStatus();
    } catch (e) {
      console.warn('Could not load OAuth status:', e.message);
      // Fallback: synchronize from activeOrgContext if backend status request was delayed
      chrome.runtime.sendMessage({ type: 'GET_ACTIVE_ORG_CONTEXT' }, (activeCtx) => {
        if (activeCtx && activeCtx.status === 'CONNECTED' && activeCtx.authorized) {
          const isMock = !!(activeCtx.isMock || activeCtx.isFixture);
          isSalesforceConnected = !isMock;
          updateLiveModeState();
          if (oauthStatusBadge) {
            oauthStatusBadge.textContent = isMock ? 'Connected [MOCK FIXTURE]' : 'Connected';
            oauthStatusBadge.className = isMock ? 'status-badge status-warning' : 'status-badge status-connected';
          }
          if (oauthConnectedDetails) oauthConnectedDetails.classList.remove('hidden');
          if (oauthConfigGroup) oauthConfigGroup.classList.add('hidden');
          if (btnCancelAddOrg) btnCancelAddOrg.classList.add('hidden');
          if (reconnectSfBtn) reconnectSfBtn.classList.add('hidden');
          if (btnToggleAddOrg) btnToggleAddOrg.classList.remove('hidden');
          if (disconnectSfBtn) disconnectSfBtn.classList.remove('hidden');
          if (oauthEnvVal) {
            const envUpper = (activeCtx.environment || 'DEVELOPER').toUpperCase();
            oauthEnvVal.textContent = isMock ? `${envUpper} [MOCK FIXTURE]` : (envUpper === 'DEVELOPER' ? 'Developer Edition Org' : (envUpper === 'SANDBOX' ? 'Sandbox / Test' : 'Production / Enterprise'));
          }
          if (oauthOrgIdVal) oauthOrgIdVal.textContent = activeCtx.orgId || '-';
          if (oauthInstanceVal) oauthInstanceVal.textContent = activeCtx.instanceUrl || '-';
          if (oauthApiVerVal) oauthApiVerVal.textContent = isMock ? 'Simulated REST v60.0' : 'REST v60.0';
          checkDevTestingStatus();
        }
      });
    }
  }

  // Hook Reconnect Salesforce Button
  if (reconnectSfBtn) {
    reconnectSfBtn.addEventListener('click', async () => {
      reconnectSfBtn.disabled = true;
      reconnectSfBtn.textContent = 'Reconnecting...';
      try {
        const res = await sendApiRequest('/api/oauth/refresh', { method: 'POST' });
        if (res && res.status === 'CONNECTED') {
          showOAuthFeedback('Salesforce session successfully refreshed!', true);
          chrome.runtime.sendMessage({ type: 'SYNC_ACTIVE_ORG' }, () => {});
          await loadOAuthStatus();
          await loadAuthorizedOrgs();
        } else {
          showOAuthFeedback(`Failed to refresh session: ${res ? (res.error || 'Unknown error') : 'No response'}`, false);
        }
      } catch (err) {
        showOAuthFeedback(`Reconnect error: ${err.message}`, false);
      } finally {
        reconnectSfBtn.disabled = false;
        reconnectSfBtn.textContent = 'Reconnect Salesforce';
      }
    });
  }

  // Hook Toggle Add Org & Cancel Add Org
  if (btnToggleAddOrg) {
    btnToggleAddOrg.addEventListener('click', () => {
      oauthConfigGroup.classList.toggle('hidden');
      const isVisible = !oauthConfigGroup.classList.contains('hidden');
      if (btnCancelAddOrg) {
        if (isVisible) btnCancelAddOrg.classList.remove('hidden');
        else btnCancelAddOrg.classList.add('hidden');
      }
      if (isVisible && oauthClientIdInput) {
        oauthClientIdInput.focus();
      }
    });
  }

  if (btnCancelAddOrg) {
    btnCancelAddOrg.addEventListener('click', () => {
      oauthConfigGroup.classList.add('hidden');
      btnCancelAddOrg.classList.add('hidden');
    });
  }

  if (connectSfBtn) {
    connectSfBtn.addEventListener('click', async () => {
      const clientId = oauthClientIdInput ? oauthClientIdInput.value.trim() : '';
      if (!clientId) {
        showOAuthFeedback('Please enter the Salesforce Connected App Consumer Key (Client ID).', false);
        return;
      }

      oauthFeedback.classList.add('hidden');
      connectSfBtn.disabled = true;
      connectSfBtn.textContent = 'Connecting...';
      oauthStatusBadge.textContent = 'Connecting...';
      oauthStatusBadge.className = 'status-badge status-connecting';

      // 1. Save config first
      try {
        await sendApiRequest('/api/oauth/config', {
          method: 'POST',
          body: JSON.stringify({
            clientId: clientId,
            loginEnv: oauthEnvSelect.value
          })
        });
      } catch (e) {
        console.warn('Could not save config prior to auth flow:', e.message);
      }

      // 2. Launch OAuth flow via background service worker
      chrome.runtime.sendMessage({
        type: 'START_OAUTH_FLOW',
        environment: oauthEnvSelect.value,
        clientId: clientId
      }, (res) => {
        connectSfBtn.disabled = false;
        connectSfBtn.textContent = 'Connect Salesforce';

        if (!res) {
          showOAuthFeedback('No response from extension background service worker.', false);
          oauthStatusBadge.textContent = 'Connection Error';
          oauthStatusBadge.className = 'status-badge status-error';
          return;
        }

        if (res.error) {
          showOAuthFeedback(res.error, false);
          oauthStatusBadge.textContent = 'Connection Error';
          oauthStatusBadge.className = 'status-badge status-error';
          return;
        }

        showOAuthFeedback(`Connected to Salesforce! Read-only REST API access verified (${res.verifiedApiVersion || 'REST v60.0'}).`, true);
        loadOAuthStatus();
      });
    });
  }

  if (disconnectSfBtn) {
    disconnectSfBtn.addEventListener('click', () => {
      if (!confirm('Disconnect from Salesforce? This will revoke the active session and wipe locally stored tokens.')) {
        return;
      }
      disconnectSfBtn.disabled = true;
      disconnectSfBtn.textContent = 'Disconnecting...';

      chrome.runtime.sendMessage({ type: 'DISCONNECT_SALESFORCE' }, (res) => {
        disconnectSfBtn.disabled = false;
        disconnectSfBtn.textContent = 'Disconnect Salesforce';
        isSalesforceConnected = false;
        liveRecords = [];
        liveCurrentPage = 1;
        liveTotalPages = 1;
        liveTotalSize = 0;
        liveFetchedAt = null;
        updateLiveModeState();
        renderLiveRecordsTable('Account', []);
        if (liveDuplicateList) liveDuplicateList.innerHTML = '<div class="empty-state">Fetch live records to detect duplicate clusters.</div>';
        if (liveDiffTableContainer) liveDiffTableContainer.innerHTML = '<div class="empty-state">Fetch live records to analyze quality issues.</div>';
        if (liveTotalCountVal) liveTotalCountVal.textContent = '0';
        if (liveLoadedCountVal) liveLoadedCountVal.textContent = '0';
        if (liveDupClustersVal) liveDupClustersVal.textContent = '0';
        if (liveQualityIssuesVal) liveQualityIssuesVal.textContent = '0';
        if (liveRecTabCount) liveRecTabCount.textContent = '0';
        if (liveDupTabCount) liveDupTabCount.textContent = '0';
        if (liveQualityTabCount) liveQualityTabCount.textContent = '0';
        showOAuthFeedback('Salesforce connection revoked and tokens wiped.', true);
        loadOAuthStatus();
      });
    });
  }

  // Phase 2N: Multi-Org Management & Isolation Engine UI
  const authorizedOrgsList = document.getElementById('authorizedOrgsList');
  const multiOrgModeBadge = document.getElementById('multiOrgModeBadge');
  const loadMockFixturesBtn = document.getElementById('loadMockFixturesBtn');
  const unloadMockFixturesBtn = document.getElementById('unloadMockFixturesBtn');
  const multiOrgFeedback = document.getElementById('multiOrgFeedback');

  function showMultiOrgFeedback(msg, isSuccess = true) {
    if (!multiOrgFeedback) return;
    multiOrgFeedback.className = 'oauth-feedback ' + (isSuccess ? 'feedback-success' : 'feedback-error');
    multiOrgFeedback.textContent = msg;
    multiOrgFeedback.classList.remove('hidden');
    setTimeout(() => {
      multiOrgFeedback.classList.add('hidden');
    }, 4500);
  }

  async function loadAuthorizedOrgs() {
    if (!authorizedOrgsList) return;
    try {
      chrome.runtime.sendMessage({ type: 'GET_AUTHORIZED_ORGS' }, (res) => {
        if (!res || res.error) {
          authorizedOrgsList.innerHTML = `<div style="font-size:12px; color:#ef4444; padding:8px;">Unable to fetch authorized orgs: ${escapeHtml(res ? res.error : 'No response from background')}</div>`;
          return;
        }

        const orgs = Array.isArray(res) ? res : (res.orgs || []);
        const activeOrgId = res.activeOrgId || (orgs.find(o => o.isCurrent || o.isActive)?.orgId);
        const hasMockOrgs = orgs.some(o => o.isMock || o.isFixture);

        if (multiOrgModeBadge) {
          if (orgs.length <= 1 && !hasMockOrgs) {
            multiOrgModeBadge.textContent = 'Single Org Mode: 1 Connected';
            multiOrgModeBadge.className = 'badge-env badge-prod';
          } else {
            multiOrgModeBadge.textContent = `Multi-Org Mode (${orgs.length} Orgs${hasMockOrgs ? ' • Fixtures Active' : ''})`;
            multiOrgModeBadge.className = 'badge-env ' + (hasMockOrgs ? 'badge-sandbox' : 'badge-prod');
          }
        }

        if (loadMockFixturesBtn && unloadMockFixturesBtn) {
          if (hasMockOrgs) {
            loadMockFixturesBtn.classList.add('hidden');
            unloadMockFixturesBtn.classList.remove('hidden');
          } else {
            loadMockFixturesBtn.classList.remove('hidden');
            unloadMockFixturesBtn.classList.add('hidden');
          }
        }

        if (orgs.length === 0) {
          authorizedOrgsList.innerHTML = `
            <div style="font-size:12px; color:#64748b; text-align:center; padding:12px; border:1px dashed #cbd5e1; border-radius:6px;">
              No Salesforce organizations authorized yet. Connect above to get started.
            </div>
          `;
          return;
        }

        authorizedOrgsList.innerHTML = orgs.map(org => {
          const isActive = org.isActive || (org.orgId === activeOrgId);
          const isMock = !!(org.isMock || org.isFixture);
          const env = (org.environment || 'PRODUCTION').toUpperCase();
          const envBadgeClass = isMock ? 'badge-mock' : (env === 'SANDBOX' ? 'badge-sandbox' : (env === 'DEVELOPER' ? 'badge-dev' : 'badge-prod'));
          const displayName = isMock ? `[FIXTURE] ${org.environment === 'SANDBOX' ? 'Acme Enterprise Full Sandbox (CS88)' : 'EMEA Regional Production'}` : (org.orgName || 'Developer Edition OrgA');

          const isConnected = org.tokenStatus === 'CONNECTED' || (org.hasValidAccessToken && !isMock);
          const isExpired = org.tokenStatus === 'EXPIRED' || (!org.hasValidAccessToken && org.hasRefreshToken);

          return `
            <div class="org-item-card" style="border:1px solid ${isActive ? '#3b82f6' : '#e2e8f0'}; background:${isActive ? '#f8fafc' : '#ffffff'}; border-radius:6px; padding:10px 12px; display:flex; justify-content:space-between; align-items:center;">
              <div style="display:flex; flex-direction:column; gap:4px;">
                <div style="display:flex; align-items:center; gap:8px;">
                  <span style="font-weight:600; font-size:13px; color:#1e293b;">${escapeHtml(displayName)}</span>
                  <span class="badge-env ${envBadgeClass}" style="font-size:10px; padding:2px 6px;">${escapeHtml(env)}</span>
                  ${isMock ? '<span class="badge-env badge-mock" style="font-size:10px; padding:2px 6px; font-weight:700;">[MOCK FIXTURE]</span>' : '<span class="badge-conn badge-connected" style="font-size:10px; padding:2px 6px;">[LIVE ORG]</span>'}
                  ${isActive ? (isConnected ? '<span class="badge-conn badge-connected" style="font-size:10px; padding:2px 6px; font-weight:700;">ACTIVE</span>' : (isExpired ? '<span class="status-badge status-expired" style="font-size:10px; padding:2px 6px; font-weight:700;">SESSION EXPIRED</span>' : '<span class="status-badge status-not-connected" style="font-size:10px; padding:2px 6px; font-weight:700;">UNAUTHORIZED</span>')) : ''}
                </div>
                <div style="font-size:11px; color:#64748b; font-family:monospace;">
                  Org ID: <strong>${escapeHtml(org.orgId)}</strong> | Instance: <code>${escapeHtml(org.instanceUrl || 'https://login.salesforce.com')}</code>
                </div>
                ${org.authenticatedUser ? `<div style="font-size:11px; color:#64748b;">User: ${escapeHtml(org.authenticatedUser)}</div>` : ''}
              </div>
              <div style="display:flex; align-items:center; gap:8px;">
                ${isActive ? (isConnected ? `
                  <span style="font-size:11px; color:#15803d; font-weight:600;">Current Org</span>
                ` : `
                  <button class="btn btn-xs btn-warning btn-reconnect-org" data-org-id="${escapeHtml(org.orgId)}">Reconnect</button>
                `) : `
                  <button class="btn btn-xs btn-outline-primary btn-switch-org" data-org-id="${escapeHtml(org.orgId)}">Switch to this Org</button>
                `}
              </div>
            </div>
          `;
        }).join('');

        // Attach switch handlers
        authorizedOrgsList.querySelectorAll('.btn-switch-org').forEach(btn => {
          btn.addEventListener('click', async (e) => {
            const orgId = e.target.getAttribute('data-org-id');
            if (!orgId) return;
            btn.disabled = true;
            btn.textContent = 'Switching...';
            chrome.runtime.sendMessage({ type: 'SWITCH_ORG', orgId }, (resp) => {
              if (resp && resp.status === 'SWITCHED') {
                if (typeof resetLiveScanUiState === 'function') resetLiveScanUiState();
                if (typeof closeAndResetComparisonWorkspace === 'function') closeAndResetComparisonWorkspace();
                showMultiOrgFeedback(`Switched active organization to ${orgId}. Metadata & live caches refreshed.`, true);
                loadAuthorizedOrgs();
                loadOAuthStatus();
                syncDynamicOrgObjects(true);
              } else {
                showMultiOrgFeedback(`Failed to switch org: ${resp ? (resp.error || 'Unknown error') : 'No response'}`, false);
                btn.disabled = false;
                btn.textContent = 'Switch to this Org';
              }
            });
          });
        });

        // Attach reconnect handlers for expired orgs
        authorizedOrgsList.querySelectorAll('.btn-reconnect-org').forEach(btn => {
          btn.addEventListener('click', async (e) => {
            const orgId = e.target.getAttribute('data-org-id');
            btn.disabled = true;
            btn.textContent = 'Reconnecting...';
            try {
              const resp = await sendApiRequest('/api/oauth/refresh', {
                method: 'POST',
                body: JSON.stringify({ orgId })
              });
              if (resp && resp.status === 'CONNECTED') {
                showMultiOrgFeedback(`Successfully reconnected org ${orgId}!`, true);
                chrome.runtime.sendMessage({ type: 'SYNC_ACTIVE_ORG' }, () => {});
                await loadOAuthStatus();
                await loadAuthorizedOrgs();
                syncDynamicOrgObjects(true);
              } else {
                showMultiOrgFeedback(`Reconnect failed: ${resp ? (resp.error || 'Unknown error') : 'No response'}`, false);
                btn.disabled = false;
                btn.textContent = 'Reconnect';
              }
            } catch (err) {
              showMultiOrgFeedback(`Error: ${err.message}`, false);
              btn.disabled = false;
              btn.textContent = 'Reconnect';
            }
          });
        });
      });
    } catch (err) {
      console.error('[DQ] Error loading authorized orgs:', err);
    }
  }

  // Hook Load / Unload Test Fixtures buttons
  if (loadMockFixturesBtn) {
    loadMockFixturesBtn.addEventListener('click', () => {
      loadMockFixturesBtn.disabled = true;
      loadMockFixturesBtn.textContent = 'Loading...';
      chrome.runtime.sendMessage({ type: 'LOAD_MOCK_FIXTURES' }, (resp) => {
        loadMockFixturesBtn.disabled = false;
        loadMockFixturesBtn.textContent = 'Load Test Fixtures';
        if (resp && resp.status === 'LOADED') {
          showMultiOrgFeedback('Loaded 2 Mock Org Fixtures (Sandbox CS88 & EMEA Prod) for multi-org isolation testing.', true);
          loadAuthorizedOrgs();
        } else {
          showMultiOrgFeedback(`Failed to load fixtures: ${resp ? (resp.error || 'Unknown error') : 'No response'}`, false);
        }
      });
    });
  }

  if (unloadMockFixturesBtn) {
    unloadMockFixturesBtn.addEventListener('click', () => {
      unloadMockFixturesBtn.disabled = true;
      unloadMockFixturesBtn.textContent = 'Unloading...';
      chrome.runtime.sendMessage({ type: 'UNLOAD_MOCK_FIXTURES' }, (resp) => {
        unloadMockFixturesBtn.disabled = false;
        unloadMockFixturesBtn.textContent = 'Unload Test Fixtures';
        if (resp && resp.status === 'UNLOADED') {
          showMultiOrgFeedback('Unloaded test fixtures. Restored clean single-org state with Developer Edition OrgA.', true);
          loadAuthorizedOrgs();
          loadOAuthStatus();
        } else {
          showMultiOrgFeedback(`Failed to unload fixtures: ${resp ? (resp.error || 'Unknown error') : 'No response'}`, false);
        }
      });
    });
  }

  window.loadAuthorizedOrgs = loadAuthorizedOrgs;
  window.loadOAuthStatus = loadOAuthStatus;
  window.renderOrgStatusBar = renderOrgStatusBar;

  // =========================================================================
  // Windows Backend Lifecycle & Configurable Matching Weights Controllers
  // =========================================================================
  const lifecycleStateBadge = document.getElementById('lifecycleStateBadge');
  const lifecycleStateText = document.getElementById('lifecycleStateText');
  const lifecyclePidVal = document.getElementById('lifecyclePidVal');
  const lifecycleTrayVal = document.getElementById('lifecycleTrayVal');
  const btnStartBackend = document.getElementById('btnStartBackend');
  const btnRestartBackend = document.getElementById('btnRestartBackend');
  const btnStopBackend = document.getElementById('btnStopBackend');
  const btnRefreshLifecycle = document.getElementById('btnRefreshLifecycle');
  const chkLoginStartup = document.getElementById('chkLoginStartup');
  const lifecycleFeedback = document.getElementById('lifecycleFeedback');

  function showLifecycleFeedback(msg, isSuccess = true) {
    if (!lifecycleFeedback) return;
    lifecycleFeedback.textContent = msg;
    lifecycleFeedback.className = 'oauth-feedback ' + (isSuccess ? 'oauth-success' : 'oauth-error');
    lifecycleFeedback.classList.remove('hidden');
  }

  function renderLifecycleStatusUi(data) {
    if (!data) return;
    const state = data.state || 'Stopped';
    if (lifecycleStateBadge) {
      lifecycleStateBadge.textContent = state;
      if (state === 'Running') lifecycleStateBadge.className = 'status-badge status-connected';
      else if (state === 'Starting' || state === 'Stopping') lifecycleStateBadge.className = 'status-badge status-warning';
      else if (state === 'Error') lifecycleStateBadge.className = 'status-badge status-expired';
      else lifecycleStateBadge.className = 'status-badge status-not-connected';
    }
    if (lifecycleStateText) lifecycleStateText.textContent = state;
    if (lifecyclePidVal) lifecyclePidVal.textContent = data.managedPid ? String(data.managedPid) : '-';
    if (lifecycleTrayVal) lifecycleTrayVal.textContent = data.trayRunning ? 'Active in Windows Tray' : 'Background Mode';
    if (chkLoginStartup && typeof data.loginStartup === 'boolean') {
      chkLoginStartup.checked = data.loginStartup;
    }
    if (btnStartBackend) btnStartBackend.disabled = (state === 'Running' || state === 'Starting');
    if (btnStopBackend) btnStopBackend.disabled = (state === 'Stopped' || state === 'Stopping');
    if (btnRestartBackend) btnRestartBackend.disabled = (state === 'Starting' || state === 'Stopping');
    if (data.error) {
      showLifecycleFeedback(data.error, false);
    }
    syncAdvancedDetailsUi();
  }

  async function loadLifecycleStatus() {
    chrome.runtime.sendMessage({ type: 'GET_BACKEND_LIFECYCLE' }, (resp) => {
      if (resp) renderLifecycleStatusUi(resp);
    });
  }

  if (btnStartBackend) {
    btnStartBackend.addEventListener('click', () => {
      renderLifecycleStatusUi({ state: 'Starting' });
      chrome.runtime.sendMessage({ type: 'START_BACKEND_VIA_NATIVE' }, (resp) => {
        if (resp && resp.ok) {
          showLifecycleFeedback(resp.message || 'Local backend started successfully.', true);
        } else {
          showLifecycleFeedback((resp && (resp.error || resp.message)) || 'Failed to start backend.', false);
        }
        renderLifecycleStatusUi(resp || { state: 'Error' });
      });
    });
  }

  if (btnStopBackend) {
    btnStopBackend.addEventListener('click', () => {
      renderLifecycleStatusUi({ state: 'Stopping' });
      chrome.runtime.sendMessage({ type: 'STOP_BACKEND_VIA_NATIVE' }, (resp) => {
        if (resp && resp.ok) {
          showLifecycleFeedback(resp.message || 'Local backend stopped safely.', true);
        } else {
          showLifecycleFeedback((resp && (resp.error || resp.message)) || 'Failed to stop backend.', false);
        }
        renderLifecycleStatusUi(resp || { state: 'Error' });
      });
    });
  }

  if (btnRestartBackend) {
    btnRestartBackend.addEventListener('click', () => {
      renderLifecycleStatusUi({ state: 'Starting' });
      chrome.runtime.sendMessage({ type: 'RESTART_BACKEND_VIA_NATIVE' }, (resp) => {
        if (resp && resp.ok) {
          showLifecycleFeedback(resp.message || 'Local backend restarted.', true);
        } else {
          showLifecycleFeedback((resp && (resp.error || resp.message)) || 'Failed to restart backend.', false);
        }
        renderLifecycleStatusUi(resp || { state: 'Error' });
      });
    });
  }

  if (btnRefreshLifecycle) {
    btnRefreshLifecycle.addEventListener('click', () => {
      loadLifecycleStatus();
    });
  }

  if (chkLoginStartup) {
    chkLoginStartup.addEventListener('change', () => {
      const enabled = !!chkLoginStartup.checked;
      chrome.runtime.sendMessage({ type: 'SET_LOGIN_STARTUP_VIA_NATIVE', enabled }, (resp) => {
        if (resp && resp.ok) {
          showLifecycleFeedback(
            enabled
              ? 'Enabled: DQM tray agent will start automatically at Windows login.'
              : 'Disabled: DQM will start manually when launched.',
            true
          );
        } else {
          chkLoginStartup.checked = !enabled;
          showLifecycleFeedback((resp && resp.error) || 'Unable to update Windows startup preference.', false);
        }
      });
    });
  }

  const cfgNameWeight = document.getElementById('cfgNameWeight');
  const cfgPhoneWeight = document.getElementById('cfgPhoneWeight');
  const cfgEmailWeight = document.getElementById('cfgEmailWeight');
  const cfgDomainWeight = document.getElementById('cfgDomainWeight');
  const cfgAddressWeight = document.getElementById('cfgAddressWeight');
  const cfgSecondaryWeight = document.getElementById('cfgSecondaryWeight');
  const cfgLegalPenalty = document.getElementById('cfgLegalPenalty');
  const cfgGeoPenalty = document.getElementById('cfgGeoPenalty');
  const btnSaveMatchingConfig = document.getElementById('btnSaveMatchingConfig');
  const btnResetMatchingConfig = document.getElementById('btnResetMatchingConfig');
  const matchingConfigFeedback = document.getElementById('matchingConfigFeedback');

  function applyMatchingConfigFields(raw) {
    const cfg = (raw && (raw.weights || raw.config)) ? (raw.weights || raw.config) : raw;
    if (!cfg) return;
    if (cfgNameWeight && cfg.nameWeight != null) cfgNameWeight.value = cfg.nameWeight;
    if (cfgPhoneWeight && cfg.phoneWeight != null) cfgPhoneWeight.value = cfg.phoneWeight;
    if (cfgEmailWeight && cfg.emailWeight != null) cfgEmailWeight.value = cfg.emailWeight;
    if (cfgDomainWeight && cfg.domainWeight != null) cfgDomainWeight.value = cfg.domainWeight;
    if (cfgAddressWeight && cfg.addressWeight != null) cfgAddressWeight.value = cfg.addressWeight;
    if (cfgSecondaryWeight && cfg.secondaryFieldWeight != null) cfgSecondaryWeight.value = cfg.secondaryFieldWeight;
    if (cfgLegalPenalty && cfg.legalSuffixPenalty != null) cfgLegalPenalty.value = cfg.legalSuffixPenalty;
    if (cfgGeoPenalty && cfg.geographicPenalty != null) cfgGeoPenalty.value = cfg.geographicPenalty;
  }

  async function loadMatchingConfig() {
    try {
      const cfg = await sendApiRequest('/api/matching/config');
      applyMatchingConfigFields(cfg);
    } catch (e) {
      console.warn('Matching config load warning:', e);
    }
  }

  if (btnSaveMatchingConfig) {
    btnSaveMatchingConfig.addEventListener('click', async () => {
      try {
        const payload = {
          nameWeight: Number(cfgNameWeight?.value ?? 50),
          phoneWeight: Number(cfgPhoneWeight?.value ?? 45),
          emailWeight: Number(cfgEmailWeight?.value ?? 45),
          domainWeight: Number(cfgDomainWeight?.value ?? 20),
          addressWeight: Number(cfgAddressWeight?.value ?? 25),
          secondaryFieldWeight: Number(cfgSecondaryWeight?.value ?? 25),
          legalSuffixPenalty: Number(cfgLegalPenalty?.value ?? 25),
          geographicPenalty: Number(cfgGeoPenalty?.value ?? 20),
        };
        const res = await sendApiRequest('/api/matching/config', {
          method: 'POST',
          body: JSON.stringify(payload)
        });
        applyMatchingConfigFields(res.weights || res.config || payload);
        if (matchingConfigFeedback) {
          matchingConfigFeedback.textContent = 'Matching weights saved. Fetch or refresh records to apply new scores.';
          matchingConfigFeedback.className = 'oauth-feedback oauth-success';
          matchingConfigFeedback.classList.remove('hidden');
        }
      } catch (e) {
        if (matchingConfigFeedback) {
          matchingConfigFeedback.textContent = 'Unable to save matching weights: ' + e.message;
          matchingConfigFeedback.className = 'oauth-feedback oauth-error';
          matchingConfigFeedback.classList.remove('hidden');
        }
      }
    });
  }

  if (btnResetMatchingConfig) {
    btnResetMatchingConfig.addEventListener('click', async () => {
      try {
        const res = await sendApiRequest('/api/matching/config/reset', { method: 'POST' });
        applyMatchingConfigFields(res.weights || res.config || res);
        if (matchingConfigFeedback) {
          matchingConfigFeedback.textContent = 'Restored default matching rule weights.';
          matchingConfigFeedback.className = 'oauth-feedback oauth-success';
          matchingConfigFeedback.classList.remove('hidden');
        }
      } catch (e) {
        if (matchingConfigFeedback) {
          matchingConfigFeedback.textContent = 'Unable to reset weights: ' + e.message;
          matchingConfigFeedback.className = 'oauth-feedback oauth-error';
          matchingConfigFeedback.classList.remove('hidden');
        }
      }
    });
  }

  window.loadLifecycleStatus = loadLifecycleStatus;
  window.loadMatchingConfig = loadMatchingConfig;

  // Phase 2B: Mode Switcher & Salesforce Live Mode Handlers
  function updateLiveModeState(reason) {
    if (!liveAuthNotice || !fetchLiveRecordsBtn) return;
    if (isSalesforceConnected) {
      liveAuthNotice.classList.add('hidden');
      fetchLiveRecordsBtn.disabled = false;
      const curObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || (liveObjectSearchInput && liveObjectSearchInput.value) || 'Account';
      if (liveLoadedFieldsObject !== curObj) {
        loadEligibleFieldsForObject(curObj);
      }
    } else {
      liveAuthNotice.classList.remove('hidden');
      fetchLiveRecordsBtn.disabled = true;
      liveLoadedFieldsObject = null;
      if (reason === 'EXPIRED') {
        liveAuthNotice.innerHTML = '<span><strong>Salesforce Session Expired:</strong> Please click <strong>Reconnect</strong> in Settings or the Organization list to refresh your connection.</span>';
      } else {
        liveAuthNotice.innerHTML = '<span><strong>Salesforce Disconnected:</strong> Please connect your Salesforce Organization in Settings before fetching live records.</span>';
      }
    }
  }

  async function syncDynamicOrgObjects(forceRefresh = false) {
    if (!isSalesforceConnected) return;
    try {
      const url = forceRefresh ? '/api/salesforce/objects?refresh=true' : '/api/salesforce/objects';
      const objects = await sendApiRequest(url);
      if (!Array.isArray(objects) || objects.length === 0) return;

      const eligibleDupObjs = objects.filter(o => o.duplicateDetectionSupported || o.queryable);
      const snapSelect = document.getElementById('snapshotSObjectType');
      if (snapSelect) {
        const prev = snapSelect.value || 'Account';
        snapSelect.innerHTML = eligibleDupObjs.slice(0, 60).map(o =>
          `<option value="${escapeHtml(o.name)}">${escapeHtml(o.label || o.name)} (${escapeHtml(o.name)})</option>`
        ).join('');
        if (eligibleDupObjs.some(o => o.name === prev)) snapSelect.value = prev;
      }

      const propFilter = document.getElementById('proposalObjectFilter');
      if (propFilter) {
        const prev = propFilter.value || 'ALL';
        propFilter.innerHTML = '<option value="ALL">All Objects</option>' +
          eligibleDupObjs.slice(0, 40).map(o =>
            `<option value="${escapeHtml(o.name)}">${escapeHtml(o.label || o.name)}</option>`
          ).join('');
        if (prev === 'ALL' || eligibleDupObjs.some(o => o.name === prev)) propFilter.value = prev;
      }
    } catch (_) {}
  }
  window.syncDynamicOrgObjects = syncDynamicOrgObjects;

  function showLiveFeedback(message, isSuccess) {
    if (!liveQueryFeedback) return;
    liveQueryFeedback.className = 'oauth-feedback ' + (isSuccess ? 'success' : 'error');
    liveQueryFeedback.textContent = message;
    liveQueryFeedback.classList.remove('hidden');
    if (isSuccess) {
      setTimeout(() => {
        liveQueryFeedback.classList.add('hidden');
      }, 5000);
    }
  }

  if (modeMockBtn && modeLiveBtn) {
    modeMockBtn.addEventListener('click', () => {
      currentMode = 'MOCK';
      modeMockBtn.classList.add('active');
      modeLiveBtn.classList.remove('active');
      if (mockModeContainer) mockModeContainer.classList.remove('hidden');
      if (liveModeContainer) liveModeContainer.classList.add('hidden');
    });

    modeLiveBtn.addEventListener('click', () => {
      currentMode = 'LIVE';
      modeLiveBtn.classList.add('active');
      modeMockBtn.classList.remove('active');
      if (liveModeContainer) liveModeContainer.classList.remove('hidden');
      if (mockModeContainer) mockModeContainer.classList.add('hidden');
      updateLiveModeState();
    });
  }

  // Phase 2B.1: Dynamic Object Search & Explorer
  let searchDebounceTimeout = null;

  function initLiveObjectSearch() {
    if (!liveObjectSearchInput || !liveObjectDropdown) return;

    liveObjectSearchInput.addEventListener('focus', () => {
      const typed = liveObjectSearchInput.value.trim();
      const selected = liveObjectSelectedValue ? liveObjectSelectedValue.value : '';
      // When clicking the box without changing the currently selected object, browse all standard & custom objects
      searchLiveObjects(typed === selected ? '' : typed);
    });

    liveObjectSearchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        liveObjectDropdown.classList.add('hidden');
        liveObjectDropdown.style.display = 'none';
      }
    });

    liveObjectSearchInput.addEventListener('input', () => {
      clearTimeout(searchDebounceTimeout);
      searchDebounceTimeout = setTimeout(() => {
        searchLiveObjects(liveObjectSearchInput.value.trim());
      }, 250);
    });

    if (liveObjectRefreshBtn) {
      liveObjectRefreshBtn.addEventListener('click', async (e) => {
        e.stopPropagation();
        liveObjectRefreshBtn.disabled = true;
        try {
          await searchLiveObjects(liveObjectSearchInput.value.trim(), true);
          showLiveFeedback('Salesforce Describe Global metadata refreshed.', true);
        } catch (err) {
          showLiveFeedback('Metadata refresh failed: ' + err.message, false);
        } finally {
          liveObjectRefreshBtn.disabled = false;
        }
      });
    }

    document.addEventListener('click', (e) => {
      if (!e.target.closest('.object-search-container')) {
        liveObjectDropdown.classList.add('hidden');
        liveObjectDropdown.style.display = 'none';
      }
    });
  }

  async function searchLiveObjects(query, forceRefresh = false) {
    if (!isSalesforceConnected) {
      liveObjectDropdown.innerHTML = `<div class="object-dropdown-item" style="color:#64748b; font-style:italic;">Connect Salesforce Org to query objects dynamically.</div>`;
      liveObjectDropdown.classList.remove('hidden');
      liveObjectDropdown.style.display = 'block';
      return;
    }

    liveObjectDropdown.innerHTML = `<div class="object-dropdown-item" style="color:#64748b; font-style:italic;">Searching Salesforce objects...</div>`;
    liveObjectDropdown.classList.remove('hidden');
    liveObjectDropdown.style.display = 'block';

    try {
      let url = '/api/salesforce/objects';
      const params = [];
      if (query) params.push('q=' + encodeURIComponent(query));
      if (forceRefresh) params.push('refresh=true');
      if (params.length > 0) url += '?' + params.join('&');

      const objects = await sendApiRequest(url);
      liveObjectDropdown.innerHTML = '';

      if (!objects || objects.length === 0) {
        liveObjectDropdown.innerHTML = `<div class="object-dropdown-item" style="color:#94a3b8;">No matching Salesforce objects found</div>`;
        return;
      }

      objects.forEach(obj => {
        const item = document.createElement('div');
        const isQuery = obj.queryable !== false;
        const isDup = !!obj.duplicateDetectionSupported;
        const selectedVal = liveObjectSelectedValue ? liveObjectSelectedValue.value : '';
        item.className = 'object-dropdown-item' + (obj.name === selectedVal ? ' selected' : '') + (!isQuery ? ' is-unsupported' : '');

        const objTypeLabel = obj.custom ? (obj.managed ? 'Managed Custom' : 'Custom') : 'Standard';
        const statusSummary = !isQuery
          ? 'Not Queryable'
          : (isDup ? 'Queryable · Duplicate Detection Supported' : 'Queryable · Duplicate Detection Unsupported');

        item.innerHTML = `
          <div class="obj-item-top">
            <span><strong>${escapeHtml(obj.label || obj.name)}</strong> <span style="color:#64748b; font-size:11px;">(${escapeHtml(obj.name)})</span></span>
            <span class="${obj.custom ? 'badge-custom' : 'badge-standard'}">${escapeHtml(objTypeLabel)}</span>
          </div>
          <div class="obj-item-caps">
            <span class="cap-badge ${isDup ? 'cap-dup' : 'cap-unsupported'}">${escapeHtml(statusSummary)}</span>
          </div>
          ${obj.unsupportedReason ? `<div class="obj-unsupported-note">${escapeHtml(obj.unsupportedReason)}</div>` : ''}
        `;
        item.addEventListener('click', () => {
          const targetObj = obj.name;
          if (liveObjectSearchInput) liveObjectSearchInput.value = targetObj;
          if (liveObjectSelectedValue) liveObjectSelectedValue.value = targetObj;
          liveObjectDropdown.classList.add('hidden');
          liveObjectDropdown.style.display = 'none';
          liveObjectDropdown.innerHTML = '';
          if (liveObjectSearchInput) liveObjectSearchInput.blur();

          // Invalidate any in-flight async requests for the previous object
          liveQueryRequestSeq++;
          liveAnalysisRequestSeq++;
          liveEligibleFieldsRequestSeq++;

          // Stop any active scan polling and reset scan/pagination state
          if (typeof resetLiveScanUiState === 'function') {
            resetLiveScanUiState();
          }

          // Close and clear any open Side-by-Side Comparison Workspace immediately
          if (typeof closeAndResetComparisonWorkspace === 'function') {
            closeAndResetComparisonWorkspace();
          }

          // Reset pagination, fields, clusters, and records state for new object selection
          liveRecords = [];
          liveLastScannedClusters = [];
          liveSelectedFields = [];
          liveEligibleFieldsMeta = [];
          liveLoadedFieldsObject = targetObj;
          liveCurrentPage = 1;
          liveTotalPages = 1;
          liveTotalSize = 0;
          liveHasNext = false;
          liveHasPrev = false;

          if (liveFieldFilterInput) liveFieldFilterInput.value = '';
          updateFieldSelectionSummary();
          if (liveTotalCountVal) liveTotalCountVal.textContent = '0';
          if (liveLoadedCountVal) liveLoadedCountVal.textContent = '0';
          if (liveDupClustersVal) liveDupClustersVal.textContent = '0';
          if (liveQualityIssuesVal) liveQualityIssuesVal.textContent = '0';
          if (liveRecTabCount) liveRecTabCount.textContent = '0';
          if (liveDupTabCount) liveDupTabCount.textContent = '0';
          if (liveQualityTabCount) liveQualityTabCount.textContent = '0';
          if (clusterCountSummary) clusterCountSummary.textContent = '';
          if (livePageIndicator) livePageIndicator.textContent = 'Page 1 of 1';
          if (livePrevPageBtn) livePrevPageBtn.disabled = true;
          if (liveNextPageBtn) liveNextPageBtn.disabled = true;

          if (!isQuery) {
            const reason = obj.unsupportedReason || `Salesforce object ${targetObj} is not queryable for this user.`;
            showLiveFeedback(reason, false);
            if (liveRecordsTableContainer) liveRecordsTableContainer.innerHTML = `<div class="empty-state">${escapeHtml(reason)}</div>`;
            if (liveDuplicateList) liveDuplicateList.innerHTML = `<div class="empty-state">${escapeHtml(reason)}</div>`;
            if (liveDiffTableContainer) liveDiffTableContainer.innerHTML = `<div class="empty-state">${escapeHtml(reason)}</div>`;
            if (liveFieldChecklist) liveFieldChecklist.innerHTML = `<span class="field-checklist-empty">${escapeHtml(reason)}</span>`;
            return;
          }

          if (obj.unsupportedReason) {
            showLiveFeedback(`${targetObj}: ${obj.unsupportedReason}`, true);
          }

          if (liveRecordsTableContainer) liveRecordsTableContainer.innerHTML = `<div class="empty-state">Loading ${escapeHtml(targetObj)} records...</div>`;
          if (liveDuplicateList) liveDuplicateList.innerHTML = `<div class="empty-state">Detecting duplicate clusters...</div>`;
          if (liveDiffTableContainer) liveDiffTableContainer.innerHTML = `<div class="empty-state">Analyzing quality issues...</div>`;

          loadEligibleFieldsForObject(targetObj);
          // Fetch Page 1 for newly selected object
          fetchLiveRecords('FIRST');
        });
        liveObjectDropdown.appendChild(item);
      });
    } catch (err) {
      liveObjectDropdown.innerHTML = `<div class="object-dropdown-item" style="color:#ef4444;">Error: ${escapeHtml(err.message)}</div>`;
    }
  }

  function getRecordDisplayName(rec, fallback = 'Record') {
    if (!rec || typeof rec !== 'object') return fallback;
    const direct = rec.Name || rec.name || rec.Product_Name__c || rec.Title__c || rec.Subject || rec.CaseNumber || rec.Title || rec.Label;
    if (direct && String(direct).trim()) return String(direct).trim();
    const firstLast = `${rec.FirstName || ''} ${rec.LastName || ''}`.trim();
    if (firstLast) return firstLast;
    for (const [k, v] of Object.entries(rec)) {
      if (k === 'Id' || k === 'id' || k === 'attributes') continue;
      if (typeof v === 'string' && v.trim() && !/^[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?$/.test(v.trim())) {
        return v.trim();
      }
    }
    return rec.Id || rec.id || fallback;
  }

  function updateFieldSelectionSummary() {
    if (!liveFieldSelectionStatus) return;
    const total = liveEligibleFieldsMeta.length;
    if (!liveSelectedFields || liveSelectedFields.length === 0) {
      liveFieldSelectionStatus.textContent = total > 0
        ? `All ${total} eligible fields (default)`
        : 'All eligible fields (default)';
    } else {
      liveFieldSelectionStatus.textContent = total > 0
        ? `${liveSelectedFields.length} of ${total} selected`
        : `${liveSelectedFields.length} selected`;
    }
  }

  function renderLiveFieldSelection(fields, filterQuery = '') {
    if (!liveFieldChecklist) return;
    const q = String(filterQuery || '').trim().toLowerCase();
    const list = (fields || []).filter(f => {
      if (!q) return true;
      return (
        String(f.label || '').toLowerCase().includes(q) ||
        String(f.name || '').toLowerCase().includes(q) ||
        String(f.type || '').toLowerCase().includes(q) ||
        String(f.category || '').toLowerCase().includes(q)
      );
    });

    if (list.length === 0) {
      liveFieldChecklist.innerHTML = `<span class="field-checklist-empty">${fields && fields.length > 0 ? 'No eligible fields match your search.' : 'No eligible business matching fields returned for this object.'}</span>`;
      updateFieldSelectionSummary();
      return;
    }

    const selectedSet = new Set(liveSelectedFields.map(s => String(s).toLowerCase()));
    const showAdv = isAdvancedDetailsEnabled();
    liveFieldChecklist.innerHTML = list.map(f => {
      const isChecked = selectedSet.has(String(f.name).toLowerCase());
      const badgeText = f.custom ? (f.type || 'custom') : (f.category || f.type || 'field');
      return `
        <label class="field-check-pill ${isChecked ? 'checked' : ''}" data-field-name="${escapeHtml(f.name)}" data-field-label="${escapeHtml(f.label || f.name)}" title="${escapeHtml(f.name)} (${escapeHtml(f.type || 'string')})">
          <input type="checkbox" class="live-match-field-cb" value="${escapeHtml(f.name)}" ${isChecked ? 'checked' : ''} />
          <span>${escapeHtml(f.label || f.name)}</span>
          ${showAdv && f.label !== f.name ? `<span class="field-check-cat">${escapeHtml(f.name)}</span>` : `<span class="field-check-cat">${escapeHtml(badgeText)}</span>`}
        </label>
      `;
    }).join('');

    liveFieldChecklist.querySelectorAll('.live-match-field-cb').forEach(cb => {
      cb.addEventListener('change', () => {
        const fname = cb.value;
        const idx = liveSelectedFields.findIndex(s => String(s).toLowerCase() === fname.toLowerCase());
        if (cb.checked && idx === -1) {
          liveSelectedFields.push(fname);
        } else if (!cb.checked && idx !== -1) {
          liveSelectedFields.splice(idx, 1);
        }
        const pill = cb.closest('.field-check-pill');
        if (pill) pill.classList.toggle('checked', cb.checked);
        updateFieldSelectionSummary();
      });
    });

    updateFieldSelectionSummary();
  }

  async function loadEligibleFieldsForObject(sObjectType) {
    if (!isSalesforceConnected || !sObjectType) return;
    const reqSeq = ++liveEligibleFieldsRequestSeq;
    liveLoadedFieldsObject = sObjectType;
    if (liveFieldChecklist) {
      liveFieldChecklist.innerHTML = `<span class="field-checklist-empty">Loading eligible business fields for ${escapeHtml(sObjectType)}...</span>`;
    }
    try {
      const data = await sendApiRequest(`/api/salesforce/objects/${encodeURIComponent(sObjectType)}/eligible-fields`);
      if (reqSeq !== liveEligibleFieldsRequestSeq || liveLoadedFieldsObject !== sObjectType) return;
      liveEligibleFieldsMeta = Array.isArray(data?.fields) ? data.fields : [];
      if (liveFieldFilterInput) liveFieldFilterInput.value = '';
      renderLiveFieldSelection(liveEligibleFieldsMeta, '');
    } catch (err) {
      if (reqSeq !== liveEligibleFieldsRequestSeq || liveLoadedFieldsObject !== sObjectType) return;
      console.warn('Could not load eligible fields:', err);
      liveEligibleFieldsMeta = [];
      if (liveFieldChecklist) {
        liveFieldChecklist.innerHTML = `<span class="field-checklist-empty">Using all eligible business fields by default.</span>`;
      }
      updateFieldSelectionSummary();
    }
  }

  async function fetchLiveRecords(action = 'FIRST') {
    if (!isSalesforceConnected) {
      showLiveFeedback('Please connect your Salesforce Developer Org first.', false);
      return;
    }

    const queryReqSeq = ++liveQueryRequestSeq;
    const sObjectType = liveObjectSelectedValue ? liveObjectSelectedValue.value : (liveObjectSearchInput ? liveObjectSearchInput.value : 'Account');

    if (liveLoadedFieldsObject !== sObjectType) {
      loadEligibleFieldsForObject(sObjectType);
    }

    if (action === 'FIRST' || action === 'REFRESH' || action === 'PAGESIZE') {
      liveCurrentPage = 1;
    } else if (action === 'NEXT') {
      liveCurrentPage++;
    } else if (action === 'PREV') {
      liveCurrentPage = Math.max(1, liveCurrentPage - 1);
    } else if (action === 'JUMP') {
      const targetP = livePageInput ? parseInt(livePageInput.value, 10) : 1;
      liveCurrentPage = Math.max(1, Math.min(liveTotalPages || 1, Number.isFinite(targetP) ? targetP : 1));
    }

    if (fetchLiveRecordsBtn) fetchLiveRecordsBtn.disabled = true;
    if (fetchLiveBtnText) fetchLiveBtnText.textContent = 'Querying Salesforce...';
    if (refreshLiveRecordsBtn) refreshLiveRecordsBtn.disabled = true;
    if (livePrevPageBtn) livePrevPageBtn.disabled = true;
    if (liveNextPageBtn) liveNextPageBtn.disabled = true;

    try {
      let res = null;
      const canUseScanWorkspacePages =
        activeScanJobId &&
        activeScanJobObject === sObjectType &&
        (action === 'NEXT' || action === 'PREV' || action === 'JUMP' || action === 'PAGESIZE' || action === 'FROM_SCAN');

      if (canUseScanWorkspacePages) {
        res = await sendApiRequest(
          `/api/scan/jobs/${encodeURIComponent(activeScanJobId)}/records?page=${liveCurrentPage}&pageSize=${liveRecPageSize}`
        );
      } else {
        const payload = {
          sObjectType: sObjectType,
          action: action === 'FROM_SCAN' ? 'FIRST' : action,
          page: liveCurrentPage,
          pageSize: liveRecPageSize,
          selectedFields: liveSelectedFields.length > 0 ? liveSelectedFields : null
        };

        res = await sendApiRequest('/api/salesforce/records/query', {
          method: 'POST',
          body: JSON.stringify(payload)
        });
      }

      const currentObjAfterQuery = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
      if (queryReqSeq !== liveQueryRequestSeq || currentObjAfterQuery !== sObjectType) return;

      if (!res || res.error) {
        throw new Error((res && res.error) || 'Failed to query Salesforce records');
      }

      liveRecords = res.records || [];
      liveCurrentPage = res.page || 1;
      liveTotalPages = res.totalPages || 1;
      liveTotalSize = res.totalRecords !== undefined ? res.totalRecords : (res.totalSize || 0);
      liveHasNext = !!res.hasNext;
      liveHasPrev = !!res.hasPrev;
      liveFetchedAt = new Date().toLocaleTimeString();

      // Update Pagination & Metrics UI
      if (liveTotalCountVal) liveTotalCountVal.textContent = liveTotalSize;
      if (liveLoadedCountVal) liveLoadedCountVal.textContent = liveRecords.length;
      if (liveRecTabCount) liveRecTabCount.textContent = liveTotalSize > liveRecords.length ? liveTotalSize : liveRecords.length;
      if (livePageIndicator) livePageIndicator.textContent = `Page ${liveCurrentPage} of ${liveTotalPages}`;
      if (livePageInput) {
        livePageInput.value = String(liveCurrentPage);
        livePageInput.max = String(Math.max(1, liveTotalPages));
      }
      if (livePrevPageBtn) livePrevPageBtn.disabled = !liveHasPrev;
      if (liveNextPageBtn) liveNextPageBtn.disabled = !liveHasNext;

      // Render records table
      renderLiveRecordsTable(sObjectType, liveRecords);

      // Run unified duplicate + quality scan on initial fetch/refresh (preserve active scan across page flips)
      if (!canUseScanWorkspacePages && (action === 'FIRST' || action === 'REFRESH' || action === 'CURRENT' || (!activeScanJobId && liveLastScannedClusters.length === 0))) {
        await fetchLiveAnalysis(sObjectType, { forceRefresh: action === 'REFRESH' });
      }

      const currentObjAfterAnalysis = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
      if (queryReqSeq !== liveQueryRequestSeq || currentObjAfterAnalysis !== sObjectType) return;

      showLiveFeedback(`Retrieved ${liveRecords.length} ${sObjectType} records (Page ${liveCurrentPage}/${liveTotalPages}, Total: ${liveTotalSize})`, true);
    } catch (err) {
      if (queryReqSeq !== liveQueryRequestSeq) return;
      console.error('Salesforce query error:', err);
      showLiveFeedback('Query error: ' + err.message, false);
    } finally {
      if (queryReqSeq === liveQueryRequestSeq) {
        if (fetchLiveRecordsBtn) fetchLiveRecordsBtn.disabled = false;
        if (fetchLiveBtnText) fetchLiveBtnText.textContent = 'Fetch Live Records';
        if (refreshLiveRecordsBtn) refreshLiveRecordsBtn.disabled = false;
      }
    }
  }

  function renderLiveRecordsTable(sObjectType, records) {
    if (!liveRecordsTableContainer) return;
    liveRecordsTableContainer.innerHTML = '';

    if (!records || records.length === 0) {
      liveRecordsTableContainer.innerHTML = `<div class="empty-state">No ${escapeHtml(sObjectType)} records found in Salesforce Developer Org.</div>`;
      return;
    }

    const table = document.createElement('table');
    table.className = 'live-table';

    // Dynamically derive columns from record keys, prioritizing Id, Name, and primary fields
    const keySet = new Set();
    records.forEach(r => Object.keys(r).forEach(k => keySet.add(k)));

    const prioritized = ['Name', 'FirstName', 'LastName', 'Company', 'Title', 'Phone', 'Email', 'Website', 'Status', 'BillingCity', 'BillingState'];
    const columns = [];
    const describe = cachedObjectDescribes[sObjectType];
    const descFieldMap = {};
    if (describe && Array.isArray(describe.fields)) {
      describe.fields.forEach(f => { descFieldMap[f.name] = f; });
    }

    if (isAdvancedDetailsEnabled() && keySet.has('Id')) {
      columns.push({ key: 'Id', label: 'Record ID' });
    }
    keySet.delete('Id');

    // Add prioritized business keys
    prioritized.forEach(pk => {
      if (keySet.has(pk)) {
        const meta = descFieldMap[pk];
        columns.push({ key: pk, label: (meta && meta.label) || pk });
        keySet.delete(pk);
      }
    });

    // Add remaining non-system fields up to 8 total columns
    keySet.forEach(rem => {
      if (SYSTEM_METADATA_FIELDS && SYSTEM_METADATA_FIELDS.has(rem.toLowerCase())) return;
      if (columns.length < 8) {
        const meta = descFieldMap[rem];
        columns.push({ key: rem, label: (meta && meta.label) || rem });
      }
    });

    if (keySet.has('attributes')) {
      // keep clean display without raw attributes object
    }

    // Table Header
    const thead = document.createElement('thead');
    const headerRow = document.createElement('tr');
    columns.forEach(col => {
      const th = document.createElement('th');
      th.innerHTML = isAdvancedDetailsEnabled() && col.key !== 'Id' && col.label !== col.key
        ? `${escapeHtml(col.label)} <span class="api-hint-sub">${escapeHtml(col.key)}</span>`
        : escapeHtml(col.label);
      headerRow.appendChild(th);
    });
    const thAction = document.createElement('th');
    thAction.textContent = 'Salesforce';
    headerRow.appendChild(thAction);
    thead.appendChild(headerRow);
    table.appendChild(thead);

    // Table Body
    const tbody = document.createElement('tbody');
    records.forEach(rec => {
      const tr = document.createElement('tr');
      columns.forEach(col => {
        const td = document.createElement('td');
        let val = rec[col.key];

        if (col.key === 'Id') {
          td.innerHTML = `<span class="live-record-id">${escapeHtml(String(val || ''))}</span>`;
        } else if (val === null || val === undefined || val === '') {
          td.innerHTML = `<span style="color:#94a3b8;">—</span>`;
        } else if (typeof val === 'object') {
          td.textContent = val.Name || val.Title || val.CaseNumber || '[Related Record]';
        } else {
          td.textContent = String(val);
        }
        tr.appendChild(td);
      });
      const tdLink = document.createElement('td');
      tdLink.innerHTML = renderViewInSalesforceLink(rec.Id || rec.id, 'View in Salesforce');
      tr.appendChild(tdLink);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);

    liveRecordsTableContainer.appendChild(table);
  }

  function stopActiveScanPolling() {
    scanPollSeq++;
    if (activeScanPollTimer) {
      clearTimeout(activeScanPollTimer);
      activeScanPollTimer = null;
    }
  }

  function resetLiveScanUiState(cancelRunningJob = true) {
    const prevJobId = activeScanJobId;
    stopActiveScanPolling();
    if (cancelRunningJob && prevJobId) {
      sendApiRequest(`/api/scan/jobs/${encodeURIComponent(prevJobId)}/cancel`, { method: 'POST' }).catch(() => {});
    }
    activeScanJobId = null;
    activeScanJobObject = null;
    dupCurrentPage = 1;
    dupTotalPages = 1;
    dupTotalClusters = 0;
    dupTotalDupRecords = 0;
    dupSortBy = 'score_desc';
    dupClassFilterVal = 'ALL';
    dupMinScoreVal = null;

    if (dupClassFilter) dupClassFilter.value = 'ALL';
    if (dupMinScoreFilter) dupMinScoreFilter.value = '';
    if (dupSortSelect) dupSortSelect.value = 'score_desc';
    if (dupPageIndicator) dupPageIndicator.textContent = 'Page 1 of 1';
    if (dupPageInput) {
      dupPageInput.value = '1';
      dupPageInput.max = '1';
    }
    if (dupPrevPageBtn) dupPrevPageBtn.disabled = true;
    if (dupNextPageBtn) dupNextPageBtn.disabled = true;
    if (scanJobProgressPanel) scanJobProgressPanel.classList.add('hidden');
    if (scanPausedLimitBanner) {
      scanPausedLimitBanner.classList.add('hidden');
      scanPausedLimitBanner.textContent = '';
    }
  }

  function renderScanApiUsageBadge(apiUsage) {
    if (!scanApiUsageBadge || !apiUsage) return;
    const dqmReqs = apiUsage.dqmRequestsTotal || 0;
    let text = `DQM Reqs: ${dqmReqs}`;
    let cls = 'scan-api-pill';
    if (apiUsage.orgUsageAvailable && apiUsage.orgUsageUsed != null && apiUsage.orgUsageMax != null) {
      const pct = apiUsage.orgUsagePct != null ? ` (${apiUsage.orgUsagePct}%)` : '';
      text += ` | Org Usage: ${apiUsage.orgUsageUsed}/${apiUsage.orgUsageMax}${pct}`;
      if (apiUsage.warningState === 'CRITICAL' || apiUsage.warningState === 'PAUSED_LIMIT') {
        cls += ' api-critical';
      } else if (apiUsage.warningState === 'HIGH' || apiUsage.warningState === 'ELEVATED') {
        cls += ' api-warn';
      }
    } else {
      text += ' | Org Usage: Unavailable';
    }
    scanApiUsageBadge.className = cls;
    scanApiUsageBadge.textContent = text;
    if (apiUsage.orgUsageNote) {
      scanApiUsageBadge.title = `${apiUsage.orgUsageNote} | Adaptive interval: ${Math.round(apiUsage.currentIntervalMs || 0)} ms`;
    }
  }

  function renderScanJobStatus(job) {
    if (!scanJobProgressPanel || !job) return;
    scanJobProgressPanel.classList.remove('hidden');

    const st = String(job.state || 'QUEUED').toUpperCase();
    const isActive = ['QUEUED', 'RETRIEVING', 'INDEXING', 'MATCHING', 'CLUSTERING', 'CANCELLING'].includes(st);
    const isPausedOrFailedRec = (st === 'PAUSED_LIMIT' || st === 'FAILED' || st === 'CANCELLED') && !!job.recoverable;

    if (scanJobStateBadge) {
      let badgeCls = 'scan-state-badge state-running';
      if (st === 'COMPLETED') badgeCls = 'scan-state-badge state-completed';
      else if (st === 'PAUSED_LIMIT') badgeCls = 'scan-state-badge state-paused';
      else if (st === 'FAILED' || st === 'CANCELLED') badgeCls = 'scan-state-badge state-failed';
      scanJobStateBadge.className = badgeCls;
      scanJobStateBadge.textContent = st;
    }

    if (scanJobStrategyBadge) {
      const strat = job.retrievalStrategyUsed || job.retrievalStrategyRequested || 'AUTO';
      scanJobStrategyBadge.textContent = strat === 'BULK_2_0' ? 'Bulk API 2.0' : strat;
    }

    if (cancelScanJobBtn) {
      cancelScanJobBtn.classList.toggle('hidden', !isActive);
      cancelScanJobBtn.disabled = st === 'CANCELLING';
    }
    if (resumeScanJobBtn) {
      resumeScanJobBtn.classList.toggle('hidden', !isPausedOrFailedRec);
      resumeScanJobBtn.disabled = false;
    }

    const retPct = Math.max(0, Math.min(100, Number(job.retrievalProgressPct || 0)));
    const procPct = Math.max(0, Math.min(100, Number(job.processingProgressPct || 0)));
    if (scanRetrievalPct) scanRetrievalPct.textContent = `${retPct}%`;
    if (scanRetrievalBar) scanRetrievalBar.style.width = `${retPct}%`;
    if (scanProcessingPct) scanProcessingPct.textContent = `${procPct}%`;
    if (scanProcessingBar) scanProcessingBar.style.width = `${procPct}%`;

    if (scanStageText) scanStageText.textContent = job.stage || st;
    if (scanCntRetrieved) {
      const exp = job.totalExpectedRecords != null ? ` / ${job.totalExpectedRecords}` : '';
      scanCntRetrieved.textContent = `${job.recordsRetrieved || 0}${exp}`;
    }
    if (scanCntProcessed) scanCntProcessed.textContent = String(job.recordsProcessed || 0);
    if (scanCntCandidates) scanCntCandidates.textContent = String(job.candidatePairsEvaluated || job.candidatePairsGenerated || 0);
    if (scanCntGroups) scanCntGroups.textContent = String(job.duplicateGroupsFound || 0);

    if (job.apiUsage) {
      renderScanApiUsageBadge(job.apiUsage);
    }

    if (scanPausedLimitBanner) {
      if (st === 'PAUSED_LIMIT' || (st === 'FAILED' && job.error)) {
        const msg = st === 'PAUSED_LIMIT'
          ? (job.pausedReason || 'Salesforce API request limit or throttling threshold reached. Scan checkpoint saved safely — click Resume Scan when ready.')
          : job.error;
        scanPausedLimitBanner.textContent = msg;
        scanPausedLimitBanner.classList.remove('hidden');
      } else {
        scanPausedLimitBanner.classList.add('hidden');
        scanPausedLimitBanner.textContent = '';
      }
    }
  }

  async function loadPaginatedScanResults(scanId, sObjectType, page = 1) {
    const reqSeq = ++liveAnalysisRequestSeq;
    try {
      const params = new URLSearchParams({
        page: String(Math.max(1, page)),
        pageSize: String(dupPageSize || 50),
        sortBy: dupSortBy || 'score_desc',
      });
      if (dupClassFilterVal && dupClassFilterVal !== 'ALL') {
        params.set('classification', dupClassFilterVal);
      }
      if (dupMinScoreVal != null && dupMinScoreVal !== '') {
        params.set('minScore', String(dupMinScoreVal));
      }

      const data = await sendApiRequest(`/api/scan/jobs/${encodeURIComponent(scanId)}/results?${params.toString()}`);
      const currentObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
      if (reqSeq !== liveAnalysisRequestSeq || currentObj !== sObjectType || activeScanJobId !== scanId) return;

      const items = Array.isArray(data?.items) ? data.items : [];
      liveLastScannedClusters = items;
      dupCurrentPage = data?.page || 1;
      dupTotalPages = data?.totalPages || 1;
      dupTotalClusters = data?.totalClusters != null ? data.totalClusters : items.length;
      dupTotalDupRecords = data?.totalDuplicateRecords != null ? data.totalDuplicateRecords : items.length;

      renderLiveDuplicates(sObjectType, items, {
        page: dupCurrentPage,
        pageSize: data?.pageSize || dupPageSize,
        totalPages: dupTotalPages,
        totalClusters: dupTotalClusters,
        totalDuplicateRecords: dupTotalDupRecords,
        hasNext: !!data?.hasNext,
        hasPrev: !!data?.hasPrev,
        fromServer: true,
      });
    } catch (e) {
      console.warn('Failed loading paginated scan results:', e);
    }
  }

  function scheduleScanJobPoll(scanId, sObjectType, myPollSeq) {
    activeScanPollTimer = setTimeout(async () => {
      const currentObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
      if (myPollSeq !== scanPollSeq || currentObj !== sObjectType || activeScanJobId !== scanId) return;

      try {
        const job = await sendApiRequest(`/api/scan/jobs/${encodeURIComponent(scanId)}`);
        const currentObjAfter = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
        if (myPollSeq !== scanPollSeq || currentObjAfter !== sObjectType || activeScanJobId !== scanId) return;

        renderScanJobStatus(job);
        const st = String(job?.state || '').toUpperCase();

        if (job?.recordsRetrieved != null && liveTotalCountVal) {
          const totalDisplay = job.totalExpectedRecords != null ? job.totalExpectedRecords : job.recordsRetrieved;
          if (totalDisplay > 0) {
            liveTotalCountVal.textContent = String(totalDisplay);
            if (liveRecTabCount) liveRecTabCount.textContent = String(totalDisplay);
          }
        }

        if (st === 'COMPLETED') {
          stopActiveScanPolling();
          const grpCount = job.duplicateGroupsFound || 0;
          const qCount = job.qualityIssuesFound || 0;
          if (liveDupClustersVal) liveDupClustersVal.textContent = String(grpCount);
          if (liveQualityIssuesVal) liveQualityIssuesVal.textContent = String(qCount);
          if (liveDupTabCount) liveDupTabCount.textContent = String(grpCount);
          if (liveQualityTabCount) liveQualityTabCount.textContent = String(qCount);

          dupCurrentPage = 1;
          await loadPaginatedScanResults(scanId, sObjectType, 1);

          try {
            const qRes = await sendApiRequest(`/api/scan/jobs/${encodeURIComponent(scanId)}/quality`);
            if (myPollSeq === scanPollSeq && activeScanJobId === scanId) {
              const previews = Array.isArray(qRes?.previews) ? qRes.previews : [];
              renderLiveQualityDiffs(sObjectType, previews);
            }
          } catch (_) {}

          // Refresh page 1 from encrypted workspace if total records exceed initial quick query
          if ((job.recordsRetrieved || 0) > (liveRecords ? liveRecords.length : 0)) {
            fetchLiveRecords('FROM_SCAN');
          }
          return;
        }

        if (st === 'PAUSED_LIMIT' || st === 'FAILED' || st === 'CANCELLED') {
          stopActiveScanPolling();
          return;
        }

        scheduleScanJobPoll(scanId, sObjectType, myPollSeq);
      } catch (err) {
        if (myPollSeq === scanPollSeq) {
          console.warn('Scan status poll error:', err);
          scheduleScanJobPoll(scanId, sObjectType, myPollSeq);
        }
      }
    }, 600);
  }

  async function fetchLiveAnalysis(sObjectType, opts = {}) {
    const reqSeq = ++liveAnalysisRequestSeq;
    const prevJobId = activeScanJobId;
    stopActiveScanPolling();
    if (prevJobId && opts.forceRefresh) {
      await sendApiRequest(`/api/scan/jobs/${encodeURIComponent(prevJobId)}/cancel`, { method: 'POST' }).catch(() => {});
    }

    try {
      const defaultRegion = getEffectiveRegion();
      const enforceExplicit = getEffectiveEnforceExplicit();
      const myPollSeq = ++scanPollSeq;

      const job = await sendApiRequest('/api/scan/jobs', {
        method: 'POST',
        body: JSON.stringify({
          sObjectType: sObjectType,
          defaultRegion: defaultRegion,
          enforceExplicitCountryCode: enforceExplicit,
          selectedFields: liveSelectedFields.length > 0 ? liveSelectedFields : null,
          retrievalStrategy: 'AUTO',
        })
      });

      const currentObj1 = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
      if (reqSeq !== liveAnalysisRequestSeq || currentObj1 !== sObjectType) return;

      activeScanJobId = job.scanId;
      activeScanJobObject = sObjectType;
      renderScanJobStatus(job);
      scheduleScanJobPoll(job.scanId, sObjectType, myPollSeq);
    } catch (e) {
      console.warn('Background scan job start failed, falling back cleanly:', e);
      showLiveFeedback(`Scan start warning: ${e.message}`, false);
    }
  }

  // =========================================================================
  // Phase 2R.2: Professional Duplicate Decision & Merge Workspace
  // =========================================================================
  let activeWorkspaceCluster = null;
  let activeWorkspaceMasterId = null;
  let activeWorkspaceRecords = [];
  let activeWorkspaceOverrides = {};
  let activeWorkspaceCompareIndex = 0;
  let activeWorkspaceExplainCache = {};
  let activeWorkspaceObject = null;
  let activeWorkspaceSessionSeq = 0;
  let cachedObjectDescribes = {};

  const duplicateComparisonWorkspace = document.getElementById('duplicateComparisonWorkspace');
  const clusterCountSummary = document.getElementById('clusterCountSummary');

  function getClusterClassification(confidenceScore, classification) {
    if (classification === 'CONFIRMED_DUPLICATE' || confidenceScore >= 85) {
      return { label: 'Strong Rule Match', badgeClass: 'high' };
    } else if (classification === 'POSSIBLE_DUPLICATE' || confidenceScore >= 65) {
      return { label: 'Possible Rule Match', badgeClass: 'possible' };
    } else {
      return { label: 'Review Required', badgeClass: 'review' };
    }
  }

  function formatDisplayVal(val) {
    if (val === null || val === undefined || val === '') {
      return '<span class="val-blank">Blank / Not populated</span>';
    }
    if (typeof val === 'boolean') {
      return val ? 'True' : 'False';
    }
    if (typeof val === 'object') {
      return escapeHtml(JSON.stringify(val));
    }
    return escapeHtml(String(val));
  }

  const SYSTEM_METADATA_FIELDS = new Set([
    'id', 'isdeleted', 'createddate', 'createdbyid', 'lastmodifieddate',
    'lastmodifiedbyid', 'systemmodstamp', 'masterrecordid', 'ownerid',
    'recordtypeid', 'lastactivitydate', 'lastvieweddate', 'lastreferenceddate',
    'connectionreceivedid', 'connectionsentid', 'photourl', 'jigsaw',
    'jigsawcompanyid', 'jigsawcontactid', 'cleanstatus', 'dandbcompanyid',
    'ispartner', 'iscustomerportal', 'isemailbounced', 'emailbouncedreason',
    'emailbounceddate', 'attributes', 'ismerged', 'mergedintoid', 'mergedat',
    'lastcurequestdate', 'lastcuupdatedate', 'islocked', 'mayedit',
    'convertedaccountid', 'convertedcontactid', 'convertedopportunityid',
    'converteddate', 'isconverted', 'isunreadbyowner', 'individualid',
    'activitymetricid', 'oldvalue', 'newvalue'
  ]);

  const NON_COMPARABLE_FIELD_TYPES = new Set([
    'id', 'address', 'location', 'base64', 'complexvalue', 'encryptedstring', 'datacategorygroupreference'
  ]);

  const WORKSPACE_FIELD_GROUPS = [
    'Basic Information',
    'Contact Information',
    'Company Information',
    'Address',
    'Custom Business Fields'
  ];

  let activeWorkspaceLookupNames = {};
  let activeWorkspaceExplanation = null;

  function closeAndResetComparisonWorkspace() {
    activeWorkspaceSessionSeq++;
    activeWorkspaceCluster = null;
    activeWorkspaceMasterId = null;
    activeWorkspaceRecords = [];
    activeWorkspaceOverrides = {};
    activeWorkspaceLookupNames = {};
    activeWorkspaceExplanation = null;
    activeWorkspaceCompareIndex = 0;
    activeWorkspaceExplainCache = {};
    activeWorkspaceObject = null;
    document.querySelectorAll('.cluster-card-pro.active-workspace').forEach(el => el.classList.remove('active-workspace'));
    if (duplicateComparisonWorkspace) {
      duplicateComparisonWorkspace.classList.add('hidden');
      duplicateComparisonWorkspace.innerHTML = '';
    }
    const mdModal = document.getElementById('matchDetailsModal');
    if (mdModal) mdModal.classList.add('hidden');
  }

  function isFieldSystemOrNonEditable(fieldName, fieldMeta) {
    if (!fieldName) return true;
    const kl = fieldName.toLowerCase();
    if (SYSTEM_METADATA_FIELDS.has(kl)) return true;
    if (fieldName.endsWith('__r')) return true;
    if (/(?:^|_)(?:createdby|lastmodifiedby|systemmodstamp|recordtype|masterrecord|owner)id$/i.test(fieldName)) return true;
    if (fieldMeta) {
      const ftype = String(fieldMeta.type || '').toLowerCase();
      if (NON_COMPARABLE_FIELD_TYPES.has(ftype)) return true;
      if (fieldMeta.autoNumber === true || fieldMeta.calculated === true) return true;
      if (fieldMeta.updateable === false) return true;
    }
    return false;
  }

  function isExcludedFromBusinessComparison(fieldName, fieldMeta, relationshipNamesSet = null) {
    if (!fieldName) return true;
    if (relationshipNamesSet && relationshipNamesSet.has(fieldName)) return true;
    return isFieldSystemOrNonEditable(fieldName, fieldMeta);
  }

  function humanizeApiName(apiName) {
    if (!apiName) return '';
    let clean = String(apiName)
      .replace(/__(?:c|r|mdt|e|b|x)$/i, '')
      .replace(/^[A-Za-z0-9]+__/, '')
      .replace(/_/g, ' ')
      .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
      .replace(/\s+/g, ' ')
      .trim();
    return clean.replace(/\bId$/i, '').trim() || apiName;
  }

  function getFriendlyFieldLabel(fieldName, fieldMeta) {
    const rawLabel = (fieldMeta && fieldMeta.label) ? String(fieldMeta.label).trim() : humanizeApiName(fieldName);
    const isRef = (fieldMeta && String(fieldMeta.type || '').toLowerCase() === 'reference') || /(?:Id|__c)$/i.test(fieldName);
    if (isRef && /\s+ID$/i.test(rawLabel)) {
      return rawLabel.replace(/\s+ID$/i, '').trim();
    }
    return rawLabel;
  }

  function classifyComparisonFieldGroup(fieldName, fieldMeta, sObjectType) {
    if ((fieldMeta && fieldMeta.custom === true) || String(fieldName).endsWith('__c')) {
      return 'Custom Business Fields';
    }
    const fl = String(fieldName || '').toLowerCase();
    if (/^(billing|shipping|mailing|other)?(street|city|state|statecode|postalcode|zip|country|countrycode|latitude|longitude|geocodeaccuracy|address)$/i.test(fieldName) || /(street|city|state|postal|zip|country)/i.test(fl)) {
      return 'Address';
    }
    const ftype = fieldMeta ? String(fieldMeta.type || '').toLowerCase() : '';
    const contactFields = new Set([
      'email', 'phone', 'mobilephone', 'homephone', 'otherphone', 'fax',
      'assistantphone', 'assistantname', 'title', 'department', 'reportstoid',
      'hasoptedoutofemail', 'donotcall', 'hasoptedoutoffax'
    ]);
    if (contactFields.has(fl) || ftype === 'email' || ftype === 'phone') {
      return 'Contact Information';
    }
    const companyFields = new Set([
      'company', 'accountid', 'parentid', 'website', 'industry', 'annualrevenue',
      'numberofemployees', 'ownership', 'sic', 'sicdesc', 'tickersymbol',
      'site', 'accountnumber', 'operatinghoursid', 'rating'
    ]);
    if (companyFields.has(fl) || (fl === 'type' && String(sObjectType || '').toLowerCase() === 'account')) {
      return 'Company Information';
    }
    return 'Basic Information';
  }

  function computeMatchSignals(masterRec, secRec, describe = null) {
    const signals = [];
    if (!masterRec || !secRec) return signals;

    const metaMap = new Map();
    if (describe && Array.isArray(describe.fields)) {
      describe.fields.forEach(f => {
        if (f && f.name) metaMap.set(f.name.toLowerCase(), f);
      });
    }
    const isEligibleMatchField = (key) => {
      if (!key) return false;
      const kl = key.toLowerCase();
      if (SYSTEM_METADATA_FIELDS.has(kl)) return false;
      const m = metaMap.get(kl);
      if (m) {
        if (m.autoNumber === true || m.calculated === true) return false;
        const ft = String(m.type || '').toLowerCase();
        if (['id', 'reference', 'datetime', 'date', 'boolean', 'base64'].includes(ft)) return false;
        if (m.createable === false && m.updateable === false) return false;
      }
      return true;
    };

    const getFirstEligible = (rec, keys) => {
      for (const k of keys) {
        const matchKey = Object.keys(rec).find(rk => rk.toLowerCase() === k.toLowerCase());
        if (matchKey && isEligibleMatchField(matchKey) && rec[matchKey] != null && String(rec[matchKey]).trim()) {
          return String(rec[matchKey]).trim();
        }
      }
      return '';
    };

    // 1. Email Signal (standard + custom email fields)
    let mEmail = getFirstEligible(masterRec, ['Email']).toLowerCase();
    let sEmail = getFirstEligible(secRec, ['Email']).toLowerCase();
    if (!mEmail || !sEmail) {
      const emailKey = Object.keys(masterRec).find(k => isEligibleMatchField(k) && (k.toLowerCase().includes('email') || (metaMap.get(k.toLowerCase())?.type === 'email')));
      if (emailKey) {
        mEmail = String(masterRec[emailKey] || '').trim().toLowerCase();
        sEmail = String(secRec[emailKey] || '').trim().toLowerCase();
      }
    }
    if (mEmail && sEmail) {
      if (mEmail === sEmail) {
        signals.push({ field: 'Email', status: 'Exact Match', type: 'exact', detail: mEmail });
      } else {
        const mDom = mEmail.split('@')[1];
        const sDom = sEmail.split('@')[1];
        if (mDom && mDom === sDom) {
          signals.push({ field: 'Email', status: 'Domain Match', type: 'fuzzy', detail: '@' + mDom });
        } else {
          signals.push({ field: 'Email', status: 'Conflicting', type: 'none', detail: `${mEmail} vs ${sEmail}` });
        }
      }
    } else {
      signals.push({ field: 'Email', status: 'Not Populated', type: 'none', detail: 'Missing on one or both' });
    }

    // 2. Company / Entity Name Signal (never falls back to Id or Auto-Number!)
    const mComp = getFirstEligible(masterRec, ['Company', 'Name', 'Title', 'Subject']);
    const sComp = getFirstEligible(secRec, ['Company', 'Name', 'Title', 'Subject']);
    if (mComp && sComp) {
      const ml = mComp.toLowerCase();
      const sl = sComp.toLowerCase();
      if (ml === sl) {
        signals.push({ field: 'Entity Name', status: 'Exact Match', type: 'exact', detail: mComp });
      } else if (ml.includes(sl) || sl.includes(ml)) {
        signals.push({ field: 'Entity Name', status: 'Partial / Fuzzy Match', type: 'fuzzy', detail: 'Shared root tokens' });
      } else {
        signals.push({ field: 'Entity Name', status: 'Distinct', type: 'none', detail: `${mComp} vs ${sComp}` });
      }
    }

    // 3. Name (FirstName / LastName) Signal
    const mFirst = getFirstEligible(masterRec, ['FirstName']).toLowerCase();
    const sFirst = getFirstEligible(secRec, ['FirstName']).toLowerCase();
    const mLast = getFirstEligible(masterRec, ['LastName']).toLowerCase();
    const sLast = getFirstEligible(secRec, ['LastName']).toLowerCase();
    if (mLast && sLast) {
      if (mLast === sLast && mFirst === sFirst) {
        signals.push({ field: 'Contact Name', status: 'Exact Match', type: 'exact', detail: `${masterRec.FirstName || ''} ${masterRec.LastName || ''}`.trim() });
      } else if (mLast === sLast) {
        signals.push({ field: 'Contact Name', status: 'Same Last Name', type: 'fuzzy', detail: masterRec.LastName });
      } else {
        signals.push({ field: 'Contact Name', status: 'Fuzzy Match', type: 'fuzzy', detail: `${masterRec.LastName || ''} / ${secRec.LastName || ''}` });
      }
    }

    // 4. Phone Signal (standard + custom phone fields)
    let rawMPhone = getFirstEligible(masterRec, ['Phone', 'MobilePhone']);
    let rawSPhone = getFirstEligible(secRec, ['Phone', 'MobilePhone']);
    if (!rawMPhone || !rawSPhone) {
      const phoneKey = Object.keys(masterRec).find(k => isEligibleMatchField(k) && (k.toLowerCase().includes('phone') || (metaMap.get(k.toLowerCase())?.type === 'phone')));
      if (phoneKey) {
        rawMPhone = String(masterRec[phoneKey] || '').trim();
        rawSPhone = String(secRec[phoneKey] || '').trim();
      }
    }
    const mPhone = rawMPhone.replace(/\D/g, '');
    const sPhone = rawSPhone.replace(/\D/g, '');
    if (mPhone && sPhone) {
      if (mPhone === sPhone || mPhone.endsWith(sPhone) || sPhone.endsWith(mPhone)) {
        signals.push({ field: 'Phone Number', status: 'Exact Match', type: 'exact', detail: rawMPhone });
      } else {
        signals.push({ field: 'Phone Number', status: 'Conflicting', type: 'none', detail: 'Different numbers' });
      }
    } else {
      signals.push({ field: 'Phone Number', status: 'Blank / Unspecified', type: 'none', detail: 'Missing on one record' });
    }

    return signals;
  }

  function renderLiveDuplicates(sObjectType, clusters, meta = null) {
    if (!liveDuplicateList) return;
    liveDuplicateList.innerHTML = '';

    const rawList = Array.isArray(clusters) ? clusters : [];
    const pageSize = (meta && meta.pageSize) ? meta.pageSize : (dupPageSize || 50);
    const totalClusters = (meta && meta.totalClusters != null) ? meta.totalClusters : rawList.length;
    const totalPages = (meta && meta.totalPages != null) ? meta.totalPages : Math.max(1, Math.ceil(totalClusters / pageSize));
    const curPage = (meta && meta.page != null) ? meta.page : Math.max(1, Math.min(totalPages, dupCurrentPage || 1));
    const totalRecordsInClusters = (meta && meta.totalDuplicateRecords != null)
      ? meta.totalDuplicateRecords
      : rawList.reduce((acc, c) => acc + (Array.isArray(c.records) ? c.records.length : (c.recordCount || 0)), 0);

    const visibleClusters = (meta && meta.fromServer)
      ? rawList
      : rawList.slice((curPage - 1) * pageSize, curPage * pageSize);

    dupCurrentPage = curPage;
    dupTotalPages = totalPages;
    dupTotalClusters = totalClusters;

    if (dupPageIndicator) dupPageIndicator.textContent = `Page ${curPage} of ${totalPages}`;
    if (dupPageInput) {
      dupPageInput.value = String(curPage);
      dupPageInput.max = String(Math.max(1, totalPages));
    }
    if (dupPrevPageBtn) dupPrevPageBtn.disabled = meta && meta.fromServer ? !meta.hasPrev : curPage <= 1;
    if (dupNextPageBtn) dupNextPageBtn.disabled = meta && meta.fromServer ? !meta.hasNext : curPage >= totalPages;

    if (!dupClassFilterVal || dupClassFilterVal === 'ALL') {
      if (liveDupClustersVal && !meta?.fromServer) liveDupClustersVal.textContent = totalClusters;
      if (liveDupTabCount && !meta?.fromServer) liveDupTabCount.textContent = totalClusters;
    }

    if (clusterCountSummary) {
      const scopeNote = liveSelectedFields && liveSelectedFields.length > 0
        ? ` · Fields: ${liveSelectedFields.join(', ')}`
        : ' · All eligible fields';
      clusterCountSummary.textContent = `${totalClusters} Group${totalClusters === 1 ? '' : 's'} (${totalRecordsInClusters} records)${scopeNote}`;
    }

    if (!visibleClusters || visibleClusters.length === 0) {
      liveDuplicateList.innerHTML = `<div class="empty-state">No duplicate groups match the current filter criteria for ${escapeHtml(sObjectType)}${liveSelectedFields.length > 0 ? ` (${escapeHtml(liveSelectedFields.join(', '))})` : ''}.</div>`;
      return;
    }

    visibleClusters.forEach(c => {
      const card = document.createElement('div');
      card.className = 'cluster-card-pro';
      if (activeWorkspaceCluster && activeWorkspaceCluster.clusterId === c.clusterId) {
        card.classList.add('active-workspace');
      }
      card.id = `cluster-card-${escapeHtml(c.clusterId)}`;

      const confidence = c.confidenceScore != null ? c.confidenceScore : 88;
      const { label: classLabel, badgeClass } = getClusterClassification(confidence, c.matchClassification);

      const reasons = c.matchReasons && c.matchReasons.length > 0
          ? c.matchReasons
          : ['Match on selected business identifiers'];
      const conflictingFields = Array.isArray(c.conflictingFields) ? c.conflictingFields : [];
      const responsibleFields = Array.isArray(c.responsibleFields) ? c.responsibleFields : [];

      const recCount = (c.records && c.records.length > 0) ? c.records.length : (c.recordIds ? c.recordIds.length : 2);
      const masterRecObj = (c.records || []).find(r => (r.Id || r.id) === c.suggestedMasterId) || (c.records && c.records[0]);
      const masterName = c.suggestedMasterName || (masterRecObj ? getRecordDisplayName(masterRecObj, 'Recommended Record') : 'Recommended Record');
      const recNamesList = (c.records && c.records.length > 0)
        ? c.records.map((r, i) => getRecordDisplayName(r, `Record ${i + 1}`))
        : (c.recordNames || []);
      const showAdv = isAdvancedDetailsEnabled();
      const masterWhyText = (Array.isArray(c.masterSelectionReasons) && c.masterSelectionReasons.length > 0)
        ? c.masterSelectionReasons[0]
        : (c.masterSelectionReason || 'Highest verified business data completeness');

      card.innerHTML = `
        <div class="cluster-card-header">
          <div class="cluster-title-group">
            ${showAdv ? `<span class="cluster-id-badge">${escapeHtml(c.clusterId)}</span>` : ''}
            <span class="sobject-pill">${escapeHtml(humanizeApiName(sObjectType))}</span>
            <span class="classification-badge ${badgeClass}">
              <span>●</span> Match Score: ${confidence}/100 &middot; ${classLabel}
            </span>
          </div>
          <div style="font-size:11px; color:#64748b; font-weight:600;">
            ${recCount} duplicate records
          </div>
        </div>

        <div class="cluster-meta-row">
          <div class="master-info">
            <span style="color:#64748b;">Recommended Record to Keep:</span>
            <strong style="color:#0f172a;">${escapeHtml(masterName)}</strong>
            ${c.suggestedMasterId ? renderViewInSalesforceLink(c.suggestedMasterId, 'View in Salesforce') : ''}
            ${showAdv && c.suggestedMasterId ? `<span class="live-record-id" style="font-size:10px;">${escapeHtml(c.suggestedMasterId)}</span>` : ''}
          </div>
          <div style="font-size:11px; color:#15803d; font-weight:600;">
            ${escapeHtml(masterWhyText)}
          </div>
        </div>

        <div class="signals-tag-bar">
          <span style="font-size:10px; font-weight:700; color:#475569; margin-right:4px;">Why These Records Match${responsibleFields.length > 0 ? ` (${escapeHtml(responsibleFields.join(', '))})` : ''}:</span>
          ${reasons.map(r => `<span class="signal-pill">${escapeHtml(r)}</span>`).join('')}
        </div>

        ${conflictingFields.length > 0 ? `
          <div class="conflict-identity-banner">
            <span>Conflicting Identity Fields:</span>
            <span>${escapeHtml(conflictingFields.join(', '))}</span>
          </div>
        ` : ''}

        <div class="cluster-footer">
          <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center; font-size:11px; color:#64748b;">
            <span>Records in group:</span>
            ${recNamesList.length > 0
              ? recNamesList.map(nm => `<span style="background:#f1f5f9; color:#334155; padding:2px 7px; border-radius:4px; font-weight:600;">${escapeHtml(nm)}</span>`).join(' ')
              : ''}
            ${showAdv ? (c.recordIds || []).map(id => `<span class="live-record-id">${escapeHtml(id)}</span>`).join(' ') : ''}
          </div>
          <div style="display:flex; gap:8px;">
            <button class="btn btn-sm btn-primary btn-review-cluster" data-cluster-id="${escapeHtml(c.clusterId)}">
              Review &amp; Compare
            </button>
            <button class="btn btn-sm btn-outline-secondary btn-match-details" data-cluster-id="${escapeHtml(c.clusterId)}" title="Preview compared fields, matching values, conflicts, and score breakdown">
              Matching Preview
            </button>
            <button class="btn btn-sm btn-outline-secondary btn-quick-wizard" data-cluster-id="${escapeHtml(c.clusterId)}" title="Open 5-Stage Guided Merge">
              Merge Records
            </button>
          </div>
        </div>
      `;

      // Event listener for Review Cluster
      const reviewBtn = card.querySelector('.btn-review-cluster');
      if (reviewBtn) {
        reviewBtn.addEventListener('click', () => openDuplicateWorkspace(sObjectType, c));
      }

      // Event listener for Match Details
      const matchDetailsBtn = card.querySelector('.btn-match-details');
      if (matchDetailsBtn) {
        matchDetailsBtn.addEventListener('click', () => openMatchDetailsModal(sObjectType, c));
      }

      // Event listener for Quick Wizard
      const quickWizardBtn = card.querySelector('.btn-quick-wizard');
      if (quickWizardBtn) {
        quickWizardBtn.addEventListener('click', () => {
          const masterId = c.suggestedMasterId || (c.recordIds && c.recordIds[0]);
          openMergeProposal(sObjectType, masterId, c.clusterId, c);
        });
      }

      liveDuplicateList.appendChild(card);
    });
  }

  async function fetchDuplicateMatchExplanation(sObjectType, cluster, masterRec, secRec) {
    try {
      const mId = (masterRec && (masterRec.Id || masterRec.id)) || (cluster && cluster.suggestedMasterId) || null;
      const sId = (secRec && (secRec.Id || secRec.id)) || null;
      const activeFields = (cluster && Array.isArray(cluster.selectedFieldsUsed) && cluster.selectedFieldsUsed.length > 0)
        ? cluster.selectedFieldsUsed
        : (liveSelectedFields.length > 0 ? liveSelectedFields : null);
      return await sendApiRequest('/api/duplicates/explain', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sObjectType,
          scanId: activeScanJobId || null,
          clusterId: cluster ? cluster.clusterId : null,
          masterRecordId: mId,
          secondaryRecordId: sId,
          masterRecord: masterRec || null,
          secondaryRecord: secRec || null,
          selectedFields: activeFields
        })
      });
    } catch (err) {
      console.warn('Match details explain endpoint fallback:', err);
      return null;
    }
  }

  function buildMatchDetailsHtml(explain, masterName, dupName, clusterConfidence = null) {
    if (!explain) {
      return '<div class="empty-state">Unable to load detailed match explanation from backend.</div>';
    }
    const compared = Array.isArray(explain.comparedFields) ? explain.comparedFields : [];
    const negEvidence = Array.isArray(explain.negativeEvidence) ? explain.negativeEvidence : [];
    const ignored = Array.isArray(explain.ignoredFields) ? explain.ignoredFields : [];
    const conflictingFields = Array.isArray(explain.conflictingFields) ? explain.conflictingFields : [];
    const responsibleFields = Array.isArray(explain.responsibleFields) ? explain.responsibleFields : [];
    const selectedFieldsUsed = Array.isArray(explain.selectedFieldsUsed) ? explain.selectedFieldsUsed : [];
    const calc = explain.scoreCalculation || {};

    const sumPos = compared.reduce((acc, f) => acc + (Number(f.positiveContribution) || 0), 0);
    const sumPen = compared.reduce((acc, f) => acc + (Number(f.negativePenalty) || 0), 0);
    const calcPos = Number(calc.positiveTotal != null ? calc.positiveTotal : sumPos);
    const calcPen = Number(calc.penaltyTotal != null ? calc.penaltyTotal : sumPen);
    const rawScore = Number(calc.rawScore != null ? calc.rawScore : (calcPos - calcPen));
    const finalScore = Number(calc.finalScore != null ? calc.finalScore : explain.backendConfidenceScore || 0);
    const isReconciled = (sumPos === calcPos) && (sumPen === calcPen) && (finalScore === Number(explain.backendConfidenceScore != null ? explain.backendConfidenceScore : finalScore));

    const outcomePill = (outcome) => {
      if (outcome === 'MATCH') return '<span class="comp-status-chip chip-matching">Same</span>';
      if (outcome === 'PARTIAL_MATCH') return '<span class="comp-status-chip chip-partial">Similar</span>';
      if (outcome === 'CONFLICT' || outcome === 'MISMATCH') return '<span class="comp-status-chip chip-conflict">Different</span>';
      return '<span class="comp-status-chip chip-missing-one">Missing</span>';
    };

    const unpopulatedFields = ignored.filter(i => i.category === 'Unpopulated' || (i.reason && /populated in only one record/i.test(i.reason)));
    const nonSystemIgnored = ignored.filter(i => i.category !== 'Excluded Schema Field' && !unpopulatedFields.includes(i));
    const systemExcludedIgnored = ignored.filter(i => i.category === 'Excluded Schema Field');

    return `
      <div class="match-explain-disclaimer">
        <strong>Match Score (${finalScore}/100)</strong> &mdash;
        ${responsibleFields.length > 0 ? `Matched primarily on <strong>${escapeHtml(responsibleFields.join(', '))}</strong>.` : 'Calculated deterministically from business field rules.'}
        ${selectedFieldsUsed.length > 0 ? ` <span class="scope-summary-pill">Scope: ${escapeHtml(selectedFieldsUsed.join(', '))}</span>` : ' <span class="scope-summary-pill">Scope: All Eligible Business Fields</span>'}
        ${calc.capReason ? `<div style="margin-top:4px; color:#b45309;"><strong>Score Safeguard:</strong> ${escapeHtml(calc.capReason)}</div>` : ''}
      </div>

      ${conflictingFields.length > 0 ? `
        <div class="conflict-identity-banner" style="margin-bottom:10px;">
          <strong>Conflicting Identity Warning:</strong> Records differ on key identity field(s): <strong>${escapeHtml(conflictingFields.join(', '))}</strong>. Review carefully before merging.
        </div>
      ` : ''}

      <div class="match-explain-section">
        <div class="match-explain-section-title">Matching Preview &mdash; Compared Records &amp; Business Fields (${compared.length} compared, ${unpopulatedFields.length} missing)</div>
        ${(compared.length === 0 && unpopulatedFields.length === 0) ? '<div class="empty-state">No eligible business fields were populated in these records for comparison.</div>' : `
          <div class="workspace-table-container">
            <table class="match-explain-table">
              <thead>
                <tr>
                  <th>Business Field</th>
                  <th>Record A (${escapeHtml(masterName || 'Record A')})</th>
                  <th>Record B (${escapeHtml(dupName || 'Record B')})</th>
                  <th>Status / Method</th>
                  <th>Added Pts</th>
                  <th>Penalty</th>
                </tr>
              </thead>
              <tbody>
                ${compared.map(f => {
                  const simText = (typeof f.similarity === 'number' && f.similarity > 0 && f.similarity < 1) ? ` (${Math.round(f.similarity * 100)}% similar)` : '';
                  const posVal = Number(f.positiveContribution) || 0;
                  const penVal = Number(f.negativePenalty) || 0;
                  return `
                    <tr>
                      <td>
                        <strong>${escapeHtml(f.fieldLabel || f.fieldName)}</strong>
                        ${isAdvancedDetailsEnabled() && f.fieldName ? `<span class="api-hint-sub">${escapeHtml(f.fieldName)}</span>` : ''}
                        <div>${outcomePill(f.outcome)}</div>
                      </td>
                      <td>${f.masterValue ? escapeHtml(String(f.masterValue)) : '<span class="val-blank">Missing</span>'}</td>
                      <td>${f.duplicateValue ? escapeHtml(String(f.duplicateValue)) : '<span class="val-blank">Missing</span>'}</td>
                      <td><span class="match-method-text">${escapeHtml(f.matchingMethod || '')}${escapeHtml(simText)}</span></td>
                      <td class="score-pos-cell">${posVal > 0 ? `+${posVal}` : '0'}</td>
                      <td class="score-neg-cell">${penVal > 0 ? `&minus;${penVal}` : '0'}</td>
                    </tr>
                  `;
                }).join('')}
                ${unpopulatedFields.slice(0, 12).map(u => `
                  <tr style="opacity:0.85; background:#fafafa;">
                    <td>
                      <strong>${escapeHtml(u.fieldLabel || u.fieldName)}</strong>
                      <div>${outcomePill('MISSING')}</div>
                    </td>
                    <td colspan="2" style="color:#64748b; font-style:italic;">${escapeHtml(u.reason || 'Missing in one or both records')}</td>
                    <td><span class="match-method-text">Ignored (Missing Value)</span></td>
                    <td>0</td>
                    <td>0</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        `}
      </div>

      <div class="match-explain-two-col">
        <div class="match-explain-section">
          <div class="match-explain-section-title">Conflicting Values &amp; Differences (${negEvidence.length})</div>
          ${negEvidence.length === 0 ? '<div class="match-explain-clean">No conflicting entity signals detected.</div>' : `
            <ul class="match-evidence-list">
              ${negEvidence.map(ne => `
                <li class="${ne.isHardConflict ? 'evidence-hard' : 'evidence-advisory'}">
                  <strong>${escapeHtml(ne.fieldLabel || ne.fieldName)}:</strong> ${escapeHtml(ne.reason || '')}
                  <span class="evidence-pts">${ne.penaltyPoints > 0 ? `(&minus;${ne.penaltyPoints} pts)` : '(advisory note, 0 pts penalty)'}</span>
                </li>
              `).join('')}
            </ul>
          `}
        </div>

        <div class="match-explain-section">
          <div class="match-explain-section-title">Score Breakdown &amp; Verification</div>
          <div class="match-calc-box" id="matchScoreCalcBox">
            <div class="calc-row"><span>Matching Field Points</span><strong>+${calcPos} pts</strong></div>
            <div class="calc-row"><span>Conflict Penalties</span><strong>&minus;${calcPen} pts</strong></div>
            <div class="calc-row"><span>Unbounded Subtotal</span><strong>${rawScore} pts</strong></div>
            <div class="calc-row calc-row-final"><span>Final Match Score</span><strong>${finalScore} / 100</strong></div>
            <div class="calc-formula">${escapeHtml(calc.formula || `${calcPos} - ${calcPen} = ${finalScore}/100`)}</div>
            <div class="calc-meta-row">
              <span>Match Tier: <strong>${escapeHtml(getClusterClassification(finalScore, calc.classification || explain.classification).label)}</strong></span>
              <span class="reconcile-badge ${isReconciled ? 'reconciled-ok' : 'reconciled-warn'}">
                ${isReconciled ? `Verified Score Match (${finalScore}/100)` : 'Score Mismatch'}
              </span>
            </div>
            ${clusterConfidence != null && Number(clusterConfidence) !== finalScore ? `
              <div class="calc-cluster-note">
                Pair Score: ${finalScore}/100 &middot; Group Minimum Edge Score: ${Number(clusterConfidence)}/100 across multi-record group.
              </div>
            ` : ''}
          </div>
        </div>
      </div>

      <details class="workspace-collapsible-details" style="margin-top:8px;">
        <summary>
          Ignored Fields &amp; Exclusions (${ignored.length} total: ${nonSystemIgnored.length} business/non-text, ${systemExcludedIgnored.length} system/audit schema fields never scored)
        </summary>
        <div class="workspace-collapsible-body">
          ${ignored.length === 0 ? '<div class="match-explain-clean">No additional fields were ignored.</div>' : `
            <div class="ignored-fields-scroll">
              <table class="match-explain-table match-ignored-table">
                <thead>
                  <tr>
                    <th>Field Label</th>
                    <th>Category</th>
                    <th>Reason Not Scored</th>
                  </tr>
                </thead>
                <tbody>
                  ${ignored.map(ig => `
                    <tr>
                      <td>${escapeHtml(ig.fieldLabel || ig.fieldName)}</td>
                      <td><span class="badge-system-ro">${escapeHtml(ig.category || 'Ignored')}</span></td>
                      <td>${escapeHtml(ig.reason || '')}</td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          `}
        </div>
      </details>
    `;
  }

  async function openMatchDetailsModal(sObjectType, cluster, masterRecOverride = null, secRecOverride = null) {
    let modal = document.getElementById('matchDetailsModal');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'matchDetailsModal';
      modal.className = 'modal-backdrop hidden';
      modal.innerHTML = `
        <div class="modal-card modal-card-wide" role="dialog" aria-modal="true" aria-labelledby="matchDetailsModalTitle">
          <div class="modal-header">
            <h3 id="matchDetailsModalTitle">Match Details &amp; Score Explainability</h3>
            <button id="closeMatchDetailsModalBtn" class="btn-icon" type="button" title="Close">X</button>
          </div>
          <div id="matchDetailsModalBody" class="modal-body" style="max-height:75vh; overflow-y:auto;"></div>
          <div class="modal-footer">
            <button id="dismissMatchDetailsModalBtn" class="btn btn-secondary" type="button">Close</button>
          </div>
        </div>
      `;
      document.body.appendChild(modal);
      const hideFn = () => modal.classList.add('hidden');
      modal.querySelector('#closeMatchDetailsModalBtn')?.addEventListener('click', hideFn);
      modal.querySelector('#dismissMatchDetailsModalBtn')?.addEventListener('click', hideFn);
      modal.addEventListener('click', (e) => {
        if (e.target === modal) hideFn();
      });
    }

    const titleEl = modal.querySelector('#matchDetailsModalTitle');
    const bodyEl = modal.querySelector('#matchDetailsModalBody');
    const recs = Array.isArray(cluster?.records) ? cluster.records : [];
    const masterId = (masterRecOverride && (masterRecOverride.Id || masterRecOverride.id)) || cluster?.suggestedMasterId || (recs[0] && (recs[0].Id || recs[0].id));
    const mRec = masterRecOverride || recs.find(r => (r.Id || r.id) === masterId) || recs[0] || {};
    const sRec = secRecOverride || recs.find(r => (r.Id || r.id) !== masterId) || recs[1] || {};
    const mName = mRec.Name || `${mRec.FirstName || ''} ${mRec.LastName || ''}`.trim() || 'Master Record';
    const sName = sRec.Name || `${sRec.FirstName || ''} ${sRec.LastName || ''}`.trim() || 'Duplicate Record';

    if (titleEl) titleEl.textContent = `Match Details — ${cluster?.clusterId || sObjectType}`;
    if (bodyEl) bodyEl.innerHTML = '<div style="padding:20px; text-align:center; color:#64748b;">Computing exact backend match explanation...</div>';
    modal.classList.remove('hidden');

    const mdSeq = activeWorkspaceSessionSeq;
    const explain = await fetchDuplicateMatchExplanation(sObjectType, cluster, mRec, sRec);
    const currentObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
    if (mdSeq !== activeWorkspaceSessionSeq || currentObj !== sObjectType || modal.classList.contains('hidden')) return;
    if (bodyEl) {
      bodyEl.innerHTML = buildMatchDetailsHtml(explain, mName, sName, cluster?.confidenceScore);
    }
  }

  async function openDuplicateWorkspace(sObjectType, cluster) {
    if (!duplicateComparisonWorkspace) return;
    const wsSeq = ++activeWorkspaceSessionSeq;
    const isStaleWorkspaceSession = () => {
      const currentObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
      return wsSeq !== activeWorkspaceSessionSeq || currentObj !== sObjectType;
    };

    activeWorkspaceObject = sObjectType;
    activeWorkspaceCluster = cluster;
    activeWorkspaceMasterId = cluster.suggestedMasterId || (cluster.recordIds && cluster.recordIds[0]);
    activeWorkspaceOverrides = {};
    activeWorkspaceLookupNames = {};
    activeWorkspaceExplanation = null;
    activeWorkspaceCompareIndex = 0;
    activeWorkspaceExplainCache = {};

    // Mark active card
    document.querySelectorAll('.cluster-card-pro').forEach(el => el.classList.remove('active-workspace'));
    const cardEl = document.getElementById(`cluster-card-${cluster.clusterId}`);
    if (cardEl) cardEl.classList.add('active-workspace');

    duplicateComparisonWorkspace.classList.remove('hidden');
    duplicateComparisonWorkspace.innerHTML = `
      <div style="text-align:center; padding:24px; color:#64748b;">
        <div style="font-size:15px; font-weight:600; margin-bottom:8px;">Loading Live Salesforce Records &amp; Field Metadata...</div>
        <div style="font-size:12px;">Querying object schema and live field values for cluster <strong>${escapeHtml(cluster.clusterId)}</strong>...</div>
      </div>
    `;
    duplicateComparisonWorkspace.scrollIntoView({ behavior: 'smooth', block: 'start' });

    try {
      // 1. Gather all live records for cluster
      const recordIds = cluster.recordIds || (cluster.records ? cluster.records.map(r => r.Id || r.id) : []);
      const recordsMap = new Map();

      // Check in-memory liveRecords first as fallback, while fetching full record fields from Salesforce
      const localRecs = (typeof liveRecords !== 'undefined' && Array.isArray(liveRecords)) ? liveRecords : [];
      for (const r of localRecs) {
        if (recordIds.includes(r.Id)) {
          recordsMap.set(r.Id, { ...r });
        }
      }

      // Fetch full live record payloads so completeness uses all dynamic object fields (not only table preview columns)
      for (const rid of recordIds) {
        if (isStaleWorkspaceSession()) return;
        try {
          const rec = await sendApiRequest(`/api/salesforce/record/${encodeURIComponent(sObjectType)}/${encodeURIComponent(rid)}?refresh=true`);
          if (isStaleWorkspaceSession()) return;
          if (rec && rec.Id) {
            recordsMap.set(rec.Id, rec);
            continue;
          }
        } catch (fetchErr) {
          if (isStaleWorkspaceSession()) return;
          console.warn(`Could not refresh full live record ${rid}:`, fetchErr);
        }
        if (!recordsMap.has(rid) && cluster.records) {
          const matched = cluster.records.find(r => (r.Id || r.id) === rid);
          if (matched) recordsMap.set(rid, matched);
        }
      }

      if (isStaleWorkspaceSession()) return;
      activeWorkspaceRecords = Array.from(recordsMap.values());

      if (activeWorkspaceRecords.length < 2 && cluster.records && cluster.records.length >= 2) {
        activeWorkspaceRecords = cluster.records;
      }

      // 2. Fetch or reuse Describe metadata
      let describe = cachedObjectDescribes[sObjectType];
      if (!describe) {
        try {
          describe = await sendApiRequest(`/api/salesforce/describe/${encodeURIComponent(sObjectType)}`);
          if (isStaleWorkspaceSession()) return;
          if (describe && describe.fields) {
            cachedObjectDescribes[sObjectType] = describe;
          }
        } catch (descErr) {
          if (isStaleWorkspaceSession()) return;
          console.warn('Describe metadata lookup warning:', descErr);
        }
      }

      // 3. Resolve lookup relationship names so IDs are replaced with friendly record names
      try {
        localRecs.forEach(lr => {
          const lid = lr && (lr.Id || lr.id);
          const lName = lr && (lr.Name || `${lr.FirstName || ''} ${lr.LastName || ''}`.trim());
          if (lid && lName) activeWorkspaceLookupNames[lid] = lName;
        });
        const lookupRes = await sendApiRequest('/api/salesforce/lookups/resolve', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sObjectType, records: activeWorkspaceRecords })
        });
        if (isStaleWorkspaceSession()) return;
        if (lookupRes && lookupRes.lookupNames && typeof lookupRes.lookupNames === 'object') {
          Object.assign(activeWorkspaceLookupNames, lookupRes.lookupNames);
        }
      } catch (lookupErr) {
        if (isStaleWorkspaceSession()) return;
        console.warn('Lookup resolution fallback:', lookupErr);
      }

      // 4. Fetch exact backend match explanation for current Master vs active Duplicate pair
      const masterForExplain = activeWorkspaceRecords.find(r => (r.Id || r.id) === activeWorkspaceMasterId) || activeWorkspaceRecords[0];
      const dupListForExplain = activeWorkspaceRecords.filter(r => (r.Id || r.id) !== activeWorkspaceMasterId);
      const secForExplain = dupListForExplain[activeWorkspaceCompareIndex] || dupListForExplain[0] || activeWorkspaceRecords[1];
      activeWorkspaceExplanation = await fetchDuplicateMatchExplanation(
        sObjectType,
        cluster,
        masterForExplain,
        secForExplain
      );
      if (isStaleWorkspaceSession()) return;
      if (masterForExplain && secForExplain) {
        activeWorkspaceExplainCache[`${masterForExplain.Id || masterForExplain.id}:${secForExplain.Id || secForExplain.id}`] = activeWorkspaceExplanation;
      }

      renderWorkspaceComparison(sObjectType, cluster, describe);

    } catch (err) {
      if (isStaleWorkspaceSession()) return;
      duplicateComparisonWorkspace.innerHTML = `
        <div class="oauth-feedback oauth-error" style="margin:0;">
          Failed to load workspace for cluster ${escapeHtml(cluster.clusterId)}: ${escapeHtml(err.message)}
          <button type="button" class="btn btn-xs btn-outline-secondary btn-dismiss-workspace-error" style="margin-left:12px;">Dismiss</button>
        </div>
      `;
      const dismissErrBtn = duplicateComparisonWorkspace.querySelector('.btn-dismiss-workspace-error');
      if (dismissErrBtn) dismissErrBtn.addEventListener('click', closeAndResetComparisonWorkspace);
    }
  }

  function getCompactRecordSummary(rec) {
    if (!rec || typeof rec !== 'object') return '';
    const bits = [];
    for (const k of ['Email', 'Phone', 'Company', 'Title', 'BillingCity', 'City', 'Industry']) {
      if (rec[k] && String(rec[k]).trim()) {
        bits.push(String(rec[k]).trim());
        if (bits.length >= 2) break;
      }
    }
    if (bits.length < 2) {
      for (const [k, v] of Object.entries(rec)) {
        if (!k.endsWith('__c') || v === null || v === undefined || v === '') continue;
        bits.push(String(v).trim());
        if (bits.length >= 2) break;
      }
    }
    return bits.join(' · ');
  }

  function renderWorkspaceComparison(sObjectType, cluster, describe) {
    if (!duplicateComparisonWorkspace) return;
    const currentObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
    if ((activeWorkspaceObject && activeWorkspaceObject !== sObjectType) || currentObj !== sObjectType || !activeWorkspaceCluster) {
      return;
    }

    // Identify master record vs duplicate records (record IDs retained strictly in internal state)
    const masterRecord = activeWorkspaceRecords.find(r => (r.Id || r.id) === activeWorkspaceMasterId) || activeWorkspaceRecords[0] || {};
    const duplicateRecords = activeWorkspaceRecords.filter(r => (r.Id || r.id) !== (masterRecord.Id || masterRecord.id));
    if (activeWorkspaceCompareIndex < 0 || activeWorkspaceCompareIndex >= duplicateRecords.length) {
      activeWorkspaceCompareIndex = 0;
    }
    const secondaryRecord = duplicateRecords[activeWorkspaceCompareIndex] || duplicateRecords[0] || {};

    const masterId = masterRecord.Id || masterRecord.id || activeWorkspaceMasterId;
    const secondaryId = secondaryRecord.Id || secondaryRecord.id || '';
    const masterName = getRecordDisplayName(masterRecord, 'Primary Record');
    const secondaryName = getRecordDisplayName(secondaryRecord, 'Duplicate Record');

    // Build Field Metadata Map & Relationship Names Set from describe metadata
    const fieldMetaMap = new Map();
    const fieldMetaLowerMap = new Map();
    const relationshipNamesSet = new Set();
    if (describe && Array.isArray(describe.fields)) {
      describe.fields.forEach(f => {
        if (!f || !f.name) return;
        fieldMetaMap.set(f.name, f);
        fieldMetaLowerMap.set(f.name.toLowerCase(), f);
        if (f.relationshipName) relationshipNamesSet.add(f.relationshipName);
      });
    }

    const getFieldMeta = (name) => fieldMetaMap.get(name) || fieldMetaLowerMap.get(String(name).toLowerCase());

    // Collect meaningful business fields from records and Describe schema
    const businessFieldSet = new Set();
    const addIfBusinessField = (rawName) => {
      if (!rawName) return;
      const meta = getFieldMeta(rawName);
      const canonicalName = meta ? meta.name : rawName;
      if (isExcludedFromBusinessComparison(canonicalName, meta, relationshipNamesSet)) return;
      // Exclude nested object helper blobs
      const mSample = masterRecord[canonicalName];
      const sSample = secondaryRecord[canonicalName];
      if ((mSample && typeof mSample === 'object' && !Array.isArray(mSample)) || (sSample && typeof sSample === 'object' && !Array.isArray(sSample))) {
        return;
      }
      businessFieldSet.add(canonicalName);
    };

    activeWorkspaceRecords.forEach(r => {
      Object.keys(r).forEach(k => addIfBusinessField(k));
    });
    if (describe && Array.isArray(describe.fields)) {
      describe.fields.forEach(f => {
        if (f && f.name) addIfBusinessField(f.name);
      });
    }

    const sfIdRegex = /^[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?$/;
    const MISSING_PLACEHOLDERS = new Set([
      '', 'n/a', 'na', 'none', 'nil', 'null', 'tbd', '-', '--', '---', 'undefined', 'unknown'
    ]);
    const resolveFieldPresentation = (fName, record, meta) => {
      const rawVal = record ? record[fName] : undefined;
      if (rawVal === null || rawVal === undefined || rawVal === '') {
        return { rawStr: '', displayStr: '', isBlank: true, isReference: false };
      }
      if (typeof rawVal === 'boolean') {
        const bText = rawVal ? 'True' : 'False';
        return { rawStr: String(rawVal), displayStr: bText, isBlank: false, isReference: false };
      }
      if (typeof rawVal === 'object') {
        const objLabel = rawVal.Name || rawVal.Subject || rawVal.CaseNumber || rawVal.Title || rawVal.DeveloperName || '';
        const text = objLabel ? String(objLabel).trim() : JSON.stringify(rawVal);
        const blank = MISSING_PLACEHOLDERS.has(text.toLowerCase());
        return { rawStr: blank ? '' : text, displayStr: blank ? '' : text, isBlank: blank, isReference: false };
      }

      const rawStr = String(rawVal).trim();
      if (MISSING_PLACEHOLDERS.has(rawStr.toLowerCase())) {
        return { rawStr: '', displayStr: '', isBlank: true, isReference: false };
      }

      const isRef = (meta && String(meta.type || '').toLowerCase() === 'reference') || (sfIdRegex.test(rawStr) && /(?:Id|__c)$/i.test(fName));
      if (isRef) {
        let resolvedName = '';
        if (meta && meta.relationshipName && record && record[meta.relationshipName] && typeof record[meta.relationshipName] === 'object') {
          const relObj = record[meta.relationshipName];
          resolvedName = relObj.Name || relObj.Subject || relObj.CaseNumber || relObj.Title || relObj.DeveloperName || '';
        }
        if (!resolvedName && activeWorkspaceLookupNames[rawStr]) {
          resolvedName = activeWorkspaceLookupNames[rawStr];
        }
        if (!resolvedName) {
          const selfMatch = activeWorkspaceRecords.find(r => (r.Id || r.id) === rawStr);
          if (selfMatch) {
            resolvedName = selfMatch.Name || `${selfMatch.FirstName || ''} ${selfMatch.LastName || ''}`.trim();
          }
        }
        if (resolvedName) {
          return { rawStr, displayStr: String(resolvedName).trim(), isBlank: false, isReference: true };
        }
        if (sfIdRegex.test(rawStr)) {
          const targetType = (meta && Array.isArray(meta.referenceTo) && meta.referenceTo[0]) ? humanizeApiName(meta.referenceTo[0]) : 'Record';
          return { rawStr, displayStr: `Related ${targetType}`, isBlank: false, isReference: true };
        }
      }

      return { rawStr, displayStr: rawStr, isBlank: false, isReference: isRef };
    };

    const PRIORITY_ORDER = {
      Name: 1, FirstName: 2, LastName: 3, Salutation: 4, Status: 5, LeadSource: 6, Description: 7,
      Email: 1, Phone: 2, MobilePhone: 3, HomePhone: 4, OtherPhone: 5, Fax: 6, Title: 7, Department: 8, ReportsToId: 9,
      Company: 1, AccountId: 2, ParentId: 3, Website: 4, Industry: 5, Type: 6, AnnualRevenue: 7, NumberOfEmployees: 8, Rating: 9,
      BillingStreet: 1, BillingCity: 2, BillingState: 3, BillingPostalCode: 4, BillingCountry: 5,
      ShippingStreet: 6, ShippingCity: 7, ShippingState: 8, ShippingPostalCode: 9, ShippingCountry: 10,
      MailingStreet: 1, MailingCity: 2, MailingState: 3, MailingPostalCode: 4, MailingCountry: 5,
      Street: 1, City: 2, State: 3, PostalCode: 4, Country: 5
    };

    // Group fields into the 5 canonical categories
    const groupedFields = new Map(WORKSPACE_FIELD_GROUPS.map(g => [g, []]));
    Array.from(businessFieldSet).forEach(fName => {
      const meta = getFieldMeta(fName);
      const grp = classifyComparisonFieldGroup(fName, meta, sObjectType);
      groupedFields.get(grp).push(fName);
    });

    groupedFields.forEach((fieldsList, grpName) => {
      fieldsList.sort((a, b) => {
        const pa = PRIORITY_ORDER[a] || 999;
        const pb = PRIORITY_ORDER[b] || 999;
        if (pa !== pb) return pa - pb;
        return getFriendlyFieldLabel(a, getFieldMeta(a)).localeCompare(getFriendlyFieldLabel(b, getFieldMeta(b)));
      });
    });

    const signals = computeMatchSignals(masterRecord, secondaryRecord, describe);

    let conflictCount = 0;
    let identicalCount = 0;
    let missingOneCount = 0;
    let onlyInMasterCount = 0;
    let onlyInDuplicateCount = 0;
    let emptyBothCount = 0;
    let masterPopulatedCount = 0;
    let dupPopulatedCount = 0;

    const rowsHtmlParts = [];
    WORKSPACE_FIELD_GROUPS.forEach(groupName => {
      const fieldsInGroup = groupedFields.get(groupName) || [];
      if (fieldsInGroup.length === 0) return;

      rowsHtmlParts.push(`
        <tr class="comp-group-header" data-group-header="${escapeHtml(groupName)}">
          <td colspan="4">
            <div class="comp-group-header-inner">
              <span>${escapeHtml(groupName)}</span>
              <span class="comp-group-count">${fieldsInGroup.length} field${fieldsInGroup.length === 1 ? '' : 's'}</span>
            </div>
          </td>
        </tr>
      `);

      fieldsInGroup.forEach(fName => {
        const meta = getFieldMeta(fName);
        const label = getFriendlyFieldLabel(fName, meta);

        const mPres = resolveFieldPresentation(fName, masterRecord, meta);
        const sPres = resolveFieldPresentation(fName, secondaryRecord, meta);

        const isBlankM = mPres.isBlank;
        const isBlankS = sPres.isBlank;
        if (!isBlankM) masterPopulatedCount++;
        if (!isBlankS) dupPopulatedCount++;

        const normStr = (s) => String(s || '').trim().toLowerCase().replace(/\s+/g, ' ');
        const isIdentical = !isBlankM && !isBlankS && mPres.rawStr === sPres.rawStr;
        const isSimilar = !isBlankM && !isBlankS && !isIdentical && (
          normStr(mPres.displayStr) === normStr(sPres.displayStr) ||
          (meta && ['phone', 'url'].includes(String(meta.type || '').toLowerCase()) && mPres.rawStr.replace(/\D/g, '').length >= 7 && mPres.rawStr.replace(/\D/g, '').slice(-10) === sPres.rawStr.replace(/\D/g, '').slice(-10))
        );
        const isConflict = !isBlankM && !isBlankS && !isIdentical && !isSimilar;
        const isMissingOne = (isBlankM && !isBlankS) || (!isBlankM && isBlankS);
        const isEmptyBoth = isBlankM && isBlankS;

        let rowStatus = 'matching';
        if (isConflict) {
          conflictCount++;
          rowStatus = 'conflict';
        } else if (isIdentical || isSimilar) {
          identicalCount++;
          rowStatus = 'matching';
        } else if (isMissingOne) {
          missingOneCount++;
          if (!isBlankM) onlyInMasterCount++;
          else onlyInDuplicateCount++;
          rowStatus = 'missing-one';
        } else {
          emptyBothCount++;
          rowStatus = 'empty-both';
        }

        const chosenVal = activeWorkspaceOverrides[fName] !== undefined
          ? activeWorkspaceOverrides[fName]
          : mPres.rawStr;

        const renderCellValue = (pres) => {
          if (pres.isBlank) {
            return '<span class="val-blank">Blank</span>';
          }
          if (pres.isReference) {
            return `<span class="val-lookup-name">${escapeHtml(pres.displayStr)}</span>`;
          }
          return escapeHtml(pres.displayStr);
        };

        let valueControlHtml = '';
        const hasExplicitOverride = activeWorkspaceOverrides[fName] !== undefined;
        const savedOverrideBadgeHtml = (hasExplicitOverride && chosenVal !== mPres.rawStr && (isIdentical || isSimilar || !isBlankS ? chosenVal !== sPres.rawStr : true))
          ? `<div class="comp-override-saved" data-field-override="${escapeHtml(fName)}"><span>Saved selection: <strong>${escapeHtml(chosenVal || 'Blank')}</strong></span> <button type="button" class="btn-xs btn-outline-secondary btn-clear-field-override" data-field="${escapeHtml(fName)}" title="Clear group override for this field">Reset</button></div>`
          : '';
        if (isIdentical) {
          valueControlHtml = `<span class="comp-status-chip chip-matching">Same</span> <span class="val-identical">${escapeHtml(mPres.displayStr)}</span>${savedOverrideBadgeHtml}`;
        } else if (isSimilar) {
          valueControlHtml = `<span class="comp-status-chip chip-partial">Similar</span> <span class="val-identical">${escapeHtml(mPres.displayStr)}</span>${savedOverrideBadgeHtml}`;
        } else if (isConflict) {
          const isMasterSelected = chosenVal === mPres.rawStr;
          const isDuplicateSelected = chosenVal === sPres.rawStr;
          valueControlHtml = `
            <div style="margin-bottom:4px;"><span class="comp-status-chip chip-conflict">Different</span></div>
            <div style="display:flex; flex-direction:column; gap:4px;">
              <label class="survivorship-option-box ${isMasterSelected ? 'selected' : ''}">
                <input type="radio" name="survivor_${escapeHtml(fName)}" value="MASTER" ${isMasterSelected ? 'checked' : ''} data-field="${escapeHtml(fName)}" data-val="${escapeHtml(mPres.rawStr)}">
                <span>Keep Record A: <strong>${escapeHtml(mPres.displayStr)}</strong></span>
              </label>
              <label class="survivorship-option-box ${isDuplicateSelected ? 'selected' : ''}">
                <input type="radio" name="survivor_${escapeHtml(fName)}" value="DUPLICATE" ${isDuplicateSelected ? 'checked' : ''} data-field="${escapeHtml(fName)}" data-val="${escapeHtml(sPres.rawStr)}">
                <span>Use Record B: <strong>${escapeHtml(sPres.displayStr)}</strong></span>
              </label>
              ${(!isMasterSelected && !isDuplicateSelected && hasExplicitOverride) ? savedOverrideBadgeHtml : ''}
            </div>
          `;
        } else if (isBlankM && !isBlankS) {
          const isAdoptSelected = chosenVal === sPres.rawStr;
          valueControlHtml = `
            <div style="margin-bottom:4px;"><span class="comp-status-chip chip-missing-one">Missing in Record A</span></div>
            <label class="survivorship-option-box ${isAdoptSelected ? 'selected' : ''}">
              <input type="checkbox" class="chk-adopt-field" ${isAdoptSelected ? 'checked' : ''} data-field="${escapeHtml(fName)}" data-val="${escapeHtml(sPres.rawStr)}">
              <span>Fill from Record B: <strong>${escapeHtml(sPres.displayStr)}</strong></span>
            </label>
            ${(!isAdoptSelected && hasExplicitOverride) ? savedOverrideBadgeHtml : ''}
          `;
        } else if (!isBlankM && isBlankS) {
          valueControlHtml = `<span class="comp-status-chip chip-missing-one">Missing in Record B</span> <span class="val-identical">Recommended: ${escapeHtml(mPres.displayStr)}</span>${savedOverrideBadgeHtml}`;
        } else {
          valueControlHtml = `<span class="comp-status-chip chip-empty-both">Missing in Both</span>${savedOverrideBadgeHtml}`;
        }

        const showAdvRow = isAdvancedDetailsEnabled();
        rowsHtmlParts.push(`
          <tr class="comp-field-row ${isConflict ? 'row-conflict' : (isEmptyBoth ? 'row-empty-both' : '')}" data-field-api="${escapeHtml(fName)}" data-field-group="${escapeHtml(groupName)}" data-field-status="${rowStatus}">
            <td class="field-label-cell" title="${escapeHtml(label)}">
              ${escapeHtml(label)}
              ${showAdvRow && label !== fName ? `<span class="api-hint-sub">${escapeHtml(fName)}</span>` : ''}
            </td>
            <td>
              ${renderCellValue(mPres)}
            </td>
            <td>
              ${renderCellValue(sPres)}
            </td>
            <td style="width:30%;">
              ${valueControlHtml}
            </td>
          </tr>
        `);
      });
    });

    const rowsHtml = rowsHtmlParts.length > 0
      ? rowsHtmlParts.join('')
      : `<tr><td colspan="4" class="empty-state">No eligible business fields available for comparison on this object.</td></tr>`;

    const confidence = (activeWorkspaceExplanation && typeof activeWorkspaceExplanation.backendConfidenceScore === 'number')
      ? activeWorkspaceExplanation.backendConfidenceScore
      : (cluster.confidenceScore != null ? cluster.confidenceScore : 88);
    const effectiveClass = (activeWorkspaceExplanation && activeWorkspaceExplanation.classification) || cluster.matchClassification;
    const { label: classLabel, badgeClass } = getClusterClassification(confidence, effectiveClass);

    const explainSignals = (activeWorkspaceExplanation && Array.isArray(activeWorkspaceExplanation.comparedFields) && activeWorkspaceExplanation.comparedFields.length > 0)
      ? activeWorkspaceExplanation.comparedFields.map(f => ({
          field: f.fieldLabel || f.fieldName,
          status: f.positiveContribution > 0
            ? `+${f.positiveContribution} pts (${f.outcome === 'MATCH' ? 'Match' : 'Partial'})`
            : (f.negativePenalty > 0 ? `-${f.negativePenalty} pts (Conflict)` : '0 pts (Mismatch)'),
          type: f.positiveContribution > 0 ? (f.outcome === 'MATCH' ? 'exact' : 'fuzzy') : 'none',
          detail: f.matchingMethod || ''
        }))
      : signals;

    const totalComparableFields = conflictCount + identicalCount + missingOneCount + emptyBothCount;
    const masterMissingCount = totalComparableFields - masterPopulatedCount;
    const dupMissingCount = totalComparableFields - dupPopulatedCount;
    const masterCompletenessPct = totalComparableFields > 0 ? Math.round((masterPopulatedCount / totalComparableFields) * 100) : 0;
    const dupCompletenessPct = totalComparableFields > 0 ? Math.round((dupPopulatedCount / totalComparableFields) * 100) : 0;
    const differencesCount = conflictCount + missingOneCount;
    const missingDataCount = missingOneCount + emptyBothCount;

    const showAdv = isAdvancedDetailsEnabled();
    const recReasonsList = Array.isArray(cluster.masterSelectionReasons) && cluster.masterSelectionReasons.length > 0
      ? cluster.masterSelectionReasons
      : [cluster.masterSelectionReason || 'Most verified business fields populated'];
    const pairConflicts = (activeWorkspaceExplanation && Array.isArray(activeWorkspaceExplanation.conflictingFields))
      ? activeWorkspaceExplanation.conflictingFields
      : (Array.isArray(cluster.conflictingFields) ? cluster.conflictingFields : []);
    const pairResponsible = (activeWorkspaceExplanation && Array.isArray(activeWorkspaceExplanation.responsibleFields))
      ? activeWorkspaceExplanation.responsibleFields
      : (Array.isArray(cluster.responsibleFields) ? cluster.responsibleFields : []);
    const totalGroupCount = activeWorkspaceRecords.length;
    const totalDupsCount = duplicateRecords.length;
    const currentDupPos = totalDupsCount > 0 ? (activeWorkspaceCompareIndex + 1) : 0;

    const groupOverviewChipsHtml = activeWorkspaceRecords.map((rec, idx) => {
      const rid = rec.Id || rec.id;
      const isMaster = rid === masterId;
      const dupIdx = duplicateRecords.findIndex(d => (d.Id || d.id) === rid);
      const isActiveDup = !isMaster && dupIdx === activeWorkspaceCompareIndex;
      const rName = getRecordDisplayName(rec, `Record ${idx + 1}`);
      const rSummary = getCompactRecordSummary(rec);
      return `
        <div class="group-member-chip ${isMaster ? 'is-master' : (isActiveDup ? 'is-active-dup' : '')}"
             data-group-record-id="${escapeHtml(rid)}"
             data-group-dup-index="${dupIdx}"
             title="${escapeHtml(rName)}${rSummary ? ` — ${escapeHtml(rSummary)}` : ''}">
          <span>${isMaster ? 'Master:' : (isActiveDup ? 'Comparing:' : '')} <strong>${escapeHtml(rName)}</strong></span>
          ${rSummary ? `<span class="group-member-meta">${escapeHtml(rSummary)}</span>` : ''}
          ${!isMaster ? `<button type="button" class="btn btn-xs btn-outline-secondary btn-chip-set-master" data-new-master-id="${escapeHtml(rid)}" title="Set as Master">Set Master</button>` : ''}
        </div>
      `;
    }).join('');

    duplicateComparisonWorkspace.innerHTML = `
      <div class="workspace-header-bar">
        <div class="workspace-title">
          <span>Side-by-Side Duplicate Comparison</span>
          ${showAdv ? `<span class="cluster-id-badge" style="background:#f1f5f9; padding:2px 8px; border-radius:4px;">${escapeHtml(cluster.clusterId)}</span>` : ''}
          <span class="classification-badge ${badgeClass}">Match Score: ${confidence}/100 &middot; ${classLabel}</span>
          ${isDevTestingMode ? `<span class="tag tag-testing-mode">TESTING MODE ACTIVE</span>` : ''}
        </div>
        <button id="btnCloseWorkspace" class="btn btn-sm btn-outline-secondary" type="button" title="Close Comparison">
          Close Review
        </button>
      </div>

      <!-- Compact Match & Master Strip -->
      <div class="workspace-compact-summary">
        <div>
          <strong>Master:</strong> ${escapeHtml(masterName)}
          <span style="color:#64748b; margin-left:6px;">(${escapeHtml(recReasonsList[0])})</span>
          ${pairResponsible.length > 0 ? `<span class="scope-summary-pill" style="margin-left:6px;">Matched on: ${escapeHtml(pairResponsible.join(', '))}</span>` : ''}
        </div>
        <div>
          <span style="color:#475569; font-weight:600;">Completeness:</span> Master ${masterCompletenessPct}% vs Compare ${dupCompletenessPct}%
        </div>
      </div>

      ${pairConflicts.length > 0 ? `
        <div class="conflict-identity-banner" style="margin-bottom:8px;">
          <strong>Conflicting Identity Fields:</strong> ${escapeHtml(pairConflicts.join(', '))}
        </div>
      ` : ''}

      <!-- Collapsible Completeness & Match Breakdown -->
      <details class="workspace-collapsible-details">
        <summary>
          Match Breakdown &amp; Business Data Completeness (${totalComparableFields} eligible fields &middot; Master ${masterCompletenessPct}% / Compare ${dupCompletenessPct}%)
        </summary>
        <div class="workspace-collapsible-body">
          <div class="master-reason-card" style="margin-bottom:10px;">
            <strong>Recommended Record to Keep: ${escapeHtml(cluster.suggestedMasterName || masterName)}</strong>
            <ul class="master-reason-list">
              ${recReasonsList.map(r => `<li>${escapeHtml(r)}</li>`).join('')}
            </ul>
          </div>
          <div id="workspaceCompletenessPanel" class="completeness-panel" style="margin-bottom:10px;">
            <div class="completeness-grid">
              <div class="completeness-card">
                <span class="completeness-label">Total Eligible Fields</span>
                <div class="completeness-value" id="compTotalEligibleVal">${totalComparableFields}</div>
                <div class="completeness-sub">Same: ${identicalCount} &middot; Different: ${conflictCount}</div>
              </div>
              <div class="completeness-card completeness-card-master">
                <div class="completeness-card-head">
                  <span class="completeness-label">Master: ${escapeHtml(masterName)}</span>
                  <span class="completeness-pct" id="compMasterPctVal">${masterCompletenessPct}%</span>
                </div>
                <div class="completeness-bar-track"><div class="completeness-bar-fill bar-master" style="width:${masterCompletenessPct}%;"></div></div>
                <div class="completeness-counts"><span>Populated: <strong id="compMasterPopulatedVal">${masterPopulatedCount}</strong></span><span>Missing: <strong id="compMasterMissingVal">${masterMissingCount}</strong></span></div>
              </div>
              <div class="completeness-card completeness-card-dup">
                <div class="completeness-card-head">
                  <span class="completeness-label">Compared: ${escapeHtml(secondaryName)}</span>
                  <span class="completeness-pct" id="compDupPctVal">${dupCompletenessPct}%</span>
                </div>
                <div class="completeness-bar-track"><div class="completeness-bar-fill bar-dup" style="width:${dupCompletenessPct}%;"></div></div>
                <div class="completeness-counts"><span>Populated: <strong id="compDupPopulatedVal">${dupPopulatedCount}</strong></span><span>Missing: <strong id="compDupMissingVal">${dupMissingCount}</strong></span></div>
              </div>
              <div class="completeness-card">
                <span class="completeness-label">Coverage Summary</span>
                <div class="completeness-counts" style="margin-top:6px;"><span>One Record Only: <strong id="compOnlyOneVal">${missingOneCount}</strong></span></div>
                <div class="completeness-counts" style="margin-top:4px;"><span>Missing in Both: <strong id="compEmptyBothVal">${emptyBothCount}</strong></span></div>
              </div>
            </div>
          </div>
          <div id="workspaceMatchDetailsPanel">
            ${buildMatchDetailsHtml(activeWorkspaceExplanation, masterName, secondaryName, cluster.confidenceScore)}
          </div>
        </div>
      </details>

      <!-- A. Multi-Record Group Overview -->
      <div class="group-overview-bar" id="workspaceGroupOverview">
        <div class="group-overview-head">
          <span style="font-weight:700; color:#0f172a;">Group Overview &mdash; ${totalGroupCount} record${totalGroupCount === 1 ? '' : 's'} in duplicate group</span>
          <span style="font-size:10px; color:#64748b;">Select any record below to inspect side-by-side against the fixed Master record, or change the Master.</span>
        </div>
        <div class="group-records-strip">${groupOverviewChipsHtml}</div>
      </div>

      <!-- B. Master Comparison Navigation & Filter Controls -->
      <div class="group-nav-bar">
        <div style="display:flex; align-items:center; gap:8px;">
          <button id="btnPrevDupRecord" type="button" class="btn btn-xs btn-secondary" ${activeWorkspaceCompareIndex <= 0 ? 'disabled' : ''}>Previous Record</button>
          <strong id="workspaceGroupNavCounter">Comparing ${currentDupPos} of ${totalDupsCount} duplicate record${totalDupsCount === 1 ? '' : 's'}</strong>
          <button id="btnNextDupRecord" type="button" class="btn btn-xs btn-secondary" ${activeWorkspaceCompareIndex >= totalDupsCount - 1 ? 'disabled' : ''}>Next Record</button>
        </div>
        <div class="comp-filter-bar" role="group" aria-label="Filter comparison fields">
          <span style="font-size:11px; color:#475569; align-self:center; margin-right:4px;">Showing <span id="compVisibleCountVal">${totalComparableFields}</span>/${totalComparableFields} fields:</span>
          <button type="button" class="comp-filter-pill active" data-filter="all">All Fields (${totalComparableFields})</button>
          <button type="button" class="comp-filter-pill" data-filter="differences">Differences (${differencesCount})</button>
          <button type="button" class="comp-filter-pill" data-filter="missing">Missing (${missingDataCount})</button>
        </div>
      </div>

      <div class="workspace-table-container">
        <table class="comp-workspace-table">
          <thead>
            <tr>
              <th style="width:22%;">Field</th>
              <th class="th-master" style="width:25%;">
                <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:6px;">
                  <div>
                    <span style="font-size:10px; font-weight:700; text-transform:uppercase; letter-spacing:0.5px; color:#15803d;">Master Record (Fixed)</span>
                    <div style="font-size:12px; font-weight:700; color:#0f172a;">${escapeHtml(masterName)}</div>
                    <div style="margin-top:4px; display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                      ${renderViewInSalesforceLink(masterId, 'View in Salesforce')}
                      ${showAdv ? `<span class="api-hint-sub">${escapeHtml(masterId)}</span>` : ''}
                    </div>
                  </div>
                  <span class="badge" style="background:#dcfce7; color:#166534; font-size:10px;">KEEP</span>
                </div>
              </th>
              <th class="th-dup" style="width:25%;">
                <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:6px;">
                  <div>
                    <span style="font-size:10px; font-weight:700; text-transform:uppercase; letter-spacing:0.5px; color:#b91c1c;">Compared Record (${currentDupPos}/${totalDupsCount})</span>
                    <div style="font-size:12px; font-weight:700; color:#0f172a;">${escapeHtml(secondaryName)}</div>
                    <div style="margin-top:4px; display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                      ${renderViewInSalesforceLink(secondaryId, 'View in Salesforce')}
                      ${showAdv ? `<span class="api-hint-sub">${escapeHtml(secondaryId)}</span>` : ''}
                    </div>
                  </div>
                  <button class="btn-set-master" data-new-master-id="${escapeHtml(secondaryId)}" title="Keep this record as Master instead">
                    Set as Master
                  </button>
                </div>
              </th>
              <th style="width:28%; background:#f8fafc;">Status &amp; Value Selection</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml}
          </tbody>
        </table>
      </div>

      <!-- Action Footer -->
      <div class="workspace-action-bar">
        <div style="font-size:11px; color:#334155;">
          <div>Comparing <strong>${escapeHtml(secondaryName)}</strong> against fixed Master <strong>${escapeHtml(masterName)}</strong>.</div>
          <div style="color:#64748b; margin-top:2px;">Reviewing records does not trigger any merge; execution uses standard Salesforce merge constraints via the Merge Wizard.</div>
          ${isDevTestingMode ? `<div style="color:#b45309; font-weight:600; margin-top:2px;">Developer Testing Mode ON: Preview Merge will enable live execution.</div>` : ''}
        </div>
        <div style="display:flex; gap:8px;">
          <button id="btnCancelWorkspace" class="btn btn-secondary" type="button">
            Cancel Review
          </button>
          <button id="btnLaunchWizardFromWorkspace" class="btn btn-primary" type="button">
            Preview Merge &amp; Safety Wizard
          </button>
        </div>
      </div>
    `;

    // Attach status filter pill listeners (All Fields, Differences Only, Missing Data)
    duplicateComparisonWorkspace.querySelectorAll('.comp-filter-pill').forEach(pill => {
      pill.addEventListener('click', () => {
        duplicateComparisonWorkspace.querySelectorAll('.comp-filter-pill').forEach(p => p.classList.remove('active'));
        pill.classList.add('active');
        const filter = pill.getAttribute('data-filter') || 'all';
        let visibleCount = 0;
        duplicateComparisonWorkspace.querySelectorAll('tr.comp-field-row').forEach(row => {
          const st = row.getAttribute('data-field-status');
          let show = true;
          if (filter === 'differences') {
            show = (st === 'conflict' || st === 'missing-one');
          } else if (filter === 'missing') {
            show = (st === 'missing-one' || st === 'empty-both');
          }
          row.style.display = show ? '' : 'none';
          if (show) visibleCount++;
        });
        const visEl = duplicateComparisonWorkspace.querySelector('#compVisibleCountVal');
        if (visEl) visEl.textContent = String(visibleCount);
        duplicateComparisonWorkspace.querySelectorAll('tr.comp-group-header').forEach(headerRow => {
          const grp = headerRow.getAttribute('data-group-header');
          const visibleInGroup = Array.from(
            duplicateComparisonWorkspace.querySelectorAll('tr.comp-field-row')
          ).some(r => r.getAttribute('data-field-group') === grp && r.style.display !== 'none');
          headerRow.style.display = visibleInGroup ? '' : 'none';
        });
      });
    });

    // Attach survivorship radio change listeners
    duplicateComparisonWorkspace.querySelectorAll('input[type="radio"]').forEach(radio => {
      radio.addEventListener('change', (e) => {
        const field = e.target.getAttribute('data-field');
        const val = e.target.getAttribute('data-val');
        activeWorkspaceOverrides[field] = val;
        const parentGroup = e.target.closest('td');
        if (parentGroup) {
          parentGroup.querySelectorAll('.survivorship-option-box').forEach(box => box.classList.remove('selected'));
          e.target.closest('.survivorship-option-box').classList.add('selected');
        }
      });
    });

    // Attach adopt field checkbox listeners
    duplicateComparisonWorkspace.querySelectorAll('.chk-adopt-field').forEach(chk => {
      chk.addEventListener('change', (e) => {
        const field = e.target.getAttribute('data-field');
        const val = e.target.getAttribute('data-val');
        if (e.target.checked) {
          activeWorkspaceOverrides[field] = val;
          e.target.closest('.survivorship-option-box').classList.add('selected');
        } else {
          delete activeWorkspaceOverrides[field];
          e.target.closest('.survivorship-option-box').classList.remove('selected');
        }
      });
    });

    duplicateComparisonWorkspace.querySelectorAll('.btn-clear-field-override').forEach(btn => {
      btn.addEventListener('click', () => {
        const field = btn.getAttribute('data-field');
        if (field) {
          delete activeWorkspaceOverrides[field];
          renderWorkspaceComparison(sObjectType, cluster, describe);
        }
      });
    });

    const comparePairAndRender = async (targetIdx) => {
      const wsSeq = activeWorkspaceSessionSeq;
      const currentObj = () => (liveObjectSelectedValue && liveObjectSelectedValue.value) || sObjectType;
      if (wsSeq !== activeWorkspaceSessionSeq || activeWorkspaceObject !== sObjectType || currentObj() !== sObjectType) return;
      const clamped = Math.max(0, Math.min(duplicateRecords.length - 1, targetIdx));
      activeWorkspaceCompareIndex = clamped;
      const mRec = activeWorkspaceRecords.find(r => (r.Id || r.id) === activeWorkspaceMasterId) || activeWorkspaceRecords[0];
      const dupList = activeWorkspaceRecords.filter(r => (r.Id || r.id) !== (mRec.Id || mRec.id));
      const sRec = dupList[clamped] || dupList[0];
      if (mRec && sRec) {
        const pairKey = `${mRec.Id || mRec.id}:${sRec.Id || sRec.id}`;
        if (activeWorkspaceExplainCache[pairKey]) {
          activeWorkspaceExplanation = activeWorkspaceExplainCache[pairKey];
        } else {
          const expRes = await fetchDuplicateMatchExplanation(sObjectType, cluster, mRec, sRec);
          if (wsSeq !== activeWorkspaceSessionSeq || activeWorkspaceObject !== sObjectType || currentObj() !== sObjectType) return;
          activeWorkspaceExplanation = expRes;
          activeWorkspaceExplainCache[pairKey] = expRes;
        }
      }
      renderWorkspaceComparison(sObjectType, cluster, describe);
    };

    const prevDupBtn = duplicateComparisonWorkspace.querySelector('#btnPrevDupRecord');
    if (prevDupBtn) {
      prevDupBtn.addEventListener('click', () => comparePairAndRender(activeWorkspaceCompareIndex - 1));
    }

    const nextDupBtn = duplicateComparisonWorkspace.querySelector('#btnNextDupRecord');
    if (nextDupBtn) {
      nextDupBtn.addEventListener('click', () => comparePairAndRender(activeWorkspaceCompareIndex + 1));
    }

    duplicateComparisonWorkspace.querySelectorAll('.group-member-chip').forEach(chip => {
      chip.addEventListener('click', (e) => {
        if (e.target.closest('.btn-chip-set-master')) return;
        const dupIdx = Number(chip.getAttribute('data-group-dup-index'));
        if (!Number.isNaN(dupIdx) && dupIdx >= 0) {
          comparePairAndRender(dupIdx);
        }
      });
    });

    // Attach "Set as Master" buttons (header + group overview chips)
    duplicateComparisonWorkspace.querySelectorAll('.btn-set-master, .btn-chip-set-master').forEach(btn => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const newMasterId = btn.getAttribute('data-new-master-id');
        if (newMasterId) {
          activeWorkspaceMasterId = newMasterId;
          activeWorkspaceCompareIndex = 0;
          await comparePairAndRender(0);
        }
      });
    });

    // Close / Cancel buttons
    const closeBtn = duplicateComparisonWorkspace.querySelector('#btnCloseWorkspace');
    if (closeBtn) closeBtn.addEventListener('click', closeAndResetComparisonWorkspace);

    const cancelBtn = duplicateComparisonWorkspace.querySelector('#btnCancelWorkspace');
    if (cancelBtn) cancelBtn.addEventListener('click', closeAndResetComparisonWorkspace);

    // Launch Wizard button
    const launchWizardBtn = duplicateComparisonWorkspace.querySelector('#btnLaunchWizardFromWorkspace');
    if (launchWizardBtn) {
      launchWizardBtn.addEventListener('click', async () => {
        const wsOverrides = { ...activeWorkspaceOverrides };
        await openMergeProposal(sObjectType, activeWorkspaceMasterId, cluster.clusterId, cluster, wsOverrides);
      });
    }
  }

  function renderLiveQualityDiffs(sObjectType, proposals) {
    if (!liveDiffTableContainer) return;
    liveDiffTableContainer.innerHTML = '';

    if (!proposals || proposals.length === 0) {
      liveDiffTableContainer.innerHTML = `<div class="empty-state">No quality formatting issues detected in loaded ${escapeHtml(sObjectType)} records.</div>`;
      return;
    }

    const showAdv = isAdvancedDetailsEnabled();
    const recNameMap = {};
    (liveRecords || []).forEach(r => {
      const rid = r && (r.Id || r.id);
      if (rid) recNameMap[rid] = r.Name || `${r.FirstName || ''} ${r.LastName || ''}`.trim() || rid;
    });
    const table = document.createElement('table');
    table.className = 'diff-table';
    table.innerHTML = `
      <thead>
        <tr>
          <th>Record</th>
          <th>Field</th>
          <th>Current Value</th>
          <th>Suggested Fix</th>
          <th>Rule Applied</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>
        ${proposals.map(p => {
          const rid = p.recordId || '';
          const recLabel = p.recordName || recNameMap[rid] || 'Salesforce Record';
          return `
          <tr>
            <td>
              <strong>${escapeHtml(recLabel)}</strong>
              <div>${renderViewInSalesforceLink(rid, 'View in Salesforce')}</div>
              ${showAdv && rid ? `<span class="api-hint-sub">${escapeHtml(rid)}</span>` : ''}
            </td>
            <td><strong>${escapeHtml(p.fieldLabel || p.fieldName || '')}</strong>${showAdv && p.fieldName ? `<span class="api-hint-sub">${escapeHtml(p.fieldName)}</span>` : ''}</td>
            <td><code style="color:#dc2626;">${escapeHtml(p.currentValue || '')}</code></td>
            <td><code style="color:#16a34a;">${escapeHtml(p.proposedValue || '')}</code></td>
            <td><span class="tag ${p.severity === 'WARNING' ? 'tag-warn' : 'tag-token'}">${escapeHtml(p.ruleApplied || '')}</span></td>
            <td><span style="font-size:10px; color:#64748b; font-style:italic;">Preview Only (Not Applied Yet)</span></td>
          </tr>
        `;
        }).join('')}
      </tbody>
    `;

    liveDiffTableContainer.appendChild(table);
  }

  async function openLiveMergeModal(sObjectType, cluster) {
    if (!cluster) return;
    const masterId = cluster.suggestedMasterId || (cluster.recordIds && cluster.recordIds[0]);
    await openMergeProposal(sObjectType, masterId, cluster.clusterId, cluster);
  }

  // Event Listeners for Live Mode Controls
  if (fetchLiveRecordsBtn) {
    fetchLiveRecordsBtn.addEventListener('click', () => fetchLiveRecords('FIRST'));
  }

  if (runDuplicateDetectionBtn) {
    runDuplicateDetectionBtn.addEventListener('click', async () => {
      if (!isSalesforceConnected) {
        showLiveFeedback('Please connect your Salesforce Organization first.', false);
        return;
      }
      const sObj = liveObjectSelectedValue ? liveObjectSelectedValue.value : (liveObjectSearchInput ? liveObjectSearchInput.value : 'Account');
      runDuplicateDetectionBtn.disabled = true;
      try {
        if (!liveRecords || liveRecords.length === 0) {
          await fetchLiveRecords('FIRST');
        } else {
          await fetchLiveAnalysis(sObj, { forceRefresh: true });
        }
        const dupTabBtn = document.querySelector('#liveTabNav .tab-btn[data-live-tab="liveDuplicatesTab"]');
        if (dupTabBtn) dupTabBtn.click();
      } finally {
        runDuplicateDetectionBtn.disabled = false;
      }
    });
  }

  if (liveFieldFilterInput) {
    liveFieldFilterInput.addEventListener('input', () => {
      renderLiveFieldSelection(liveEligibleFieldsMeta, liveFieldFilterInput.value);
    });
  }

  if (selectAllMatchFieldsBtn) {
    selectAllMatchFieldsBtn.addEventListener('click', () => {
      liveSelectedFields = liveEligibleFieldsMeta.map(f => f.name);
      renderLiveFieldSelection(liveEligibleFieldsMeta, liveFieldFilterInput ? liveFieldFilterInput.value : '');
    });
  }

  if (clearMatchFieldsBtn) {
    clearMatchFieldsBtn.addEventListener('click', () => {
      liveSelectedFields = [];
      renderLiveFieldSelection(liveEligibleFieldsMeta, liveFieldFilterInput ? liveFieldFilterInput.value : '');
    });
  }

  if (refreshLiveRecordsBtn) {
    refreshLiveRecordsBtn.addEventListener('click', () => fetchLiveRecords('REFRESH'));
  }

  if (livePrevPageBtn) {
    livePrevPageBtn.addEventListener('click', () => fetchLiveRecords('PREV'));
  }

  if (liveNextPageBtn) {
    liveNextPageBtn.addEventListener('click', () => fetchLiveRecords('NEXT'));
  }

  if (liveRecPageSizeSelect) {
    liveRecPageSizeSelect.addEventListener('change', () => {
      const sz = parseInt(liveRecPageSizeSelect.value, 10);
      liveRecPageSize = [50, 100, 200].includes(sz) ? sz : 50;
      fetchLiveRecords('PAGESIZE');
    });
  }

  if (livePageGoBtn) {
    livePageGoBtn.addEventListener('click', () => fetchLiveRecords('JUMP'));
  }

  if (livePageInput) {
    livePageInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') fetchLiveRecords('JUMP');
    });
  }

  function refreshDuplicatePage(targetPage) {
    const sObj = (liveObjectSelectedValue && liveObjectSelectedValue.value) || (liveObjectSearchInput && liveObjectSearchInput.value) || 'Account';
    const nextPage = Math.max(1, Math.min(dupTotalPages || 1, Number(targetPage) || 1));
    dupCurrentPage = nextPage;
    if (activeScanJobId && activeScanJobObject === sObj) {
      loadPaginatedScanResults(activeScanJobId, sObj, nextPage);
    } else {
      renderLiveDuplicates(sObj, liveLastScannedClusters);
    }
  }

  if (dupPrevPageBtn) {
    dupPrevPageBtn.addEventListener('click', () => refreshDuplicatePage(dupCurrentPage - 1));
  }

  if (dupNextPageBtn) {
    dupNextPageBtn.addEventListener('click', () => refreshDuplicatePage(dupCurrentPage + 1));
  }

  if (dupPageGoBtn) {
    dupPageGoBtn.addEventListener('click', () => {
      refreshDuplicatePage(dupPageInput ? parseInt(dupPageInput.value, 10) : 1);
    });
  }

  if (dupPageInput) {
    dupPageInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') refreshDuplicatePage(parseInt(dupPageInput.value, 10));
    });
  }

  if (dupPageSizeSelect) {
    dupPageSizeSelect.addEventListener('change', () => {
      const sz = parseInt(dupPageSizeSelect.value, 10);
      dupPageSize = [50, 100, 200].includes(sz) ? sz : 50;
      refreshDuplicatePage(1);
    });
  }

  if (dupClassFilter) {
    dupClassFilter.addEventListener('change', () => {
      dupClassFilterVal = dupClassFilter.value || 'ALL';
      refreshDuplicatePage(1);
    });
  }

  if (dupMinScoreFilter) {
    dupMinScoreFilter.addEventListener('change', () => {
      dupMinScoreVal = dupMinScoreFilter.value || null;
      refreshDuplicatePage(1);
    });
  }

  if (dupSortSelect) {
    dupSortSelect.addEventListener('change', () => {
      dupSortBy = dupSortSelect.value || 'score_desc';
      refreshDuplicatePage(1);
    });
  }

  if (cancelScanJobBtn) {
    cancelScanJobBtn.addEventListener('click', async () => {
      if (!activeScanJobId) return;
      cancelScanJobBtn.disabled = true;
      try {
        const res = await sendApiRequest(`/api/scan/jobs/${encodeURIComponent(activeScanJobId)}/cancel`, { method: 'POST' });
        renderScanJobStatus(res);
      } catch (err) {
        showLiveFeedback('Cancel scan error: ' + err.message, false);
        cancelScanJobBtn.disabled = false;
      }
    });
  }

  if (resumeScanJobBtn) {
    resumeScanJobBtn.addEventListener('click', async () => {
      if (!activeScanJobId) return;
      const sObj = activeScanJobObject || ((liveObjectSelectedValue && liveObjectSelectedValue.value) || 'Account');
      resumeScanJobBtn.disabled = true;
      try {
        const res = await sendApiRequest(`/api/scan/jobs/${encodeURIComponent(activeScanJobId)}/resume`, {
          method: 'POST',
          body: JSON.stringify({ forceCooldown: false })
        });
        renderScanJobStatus(res);
        scheduleScanJobPoll(activeScanJobId, sObj, ++scanPollSeq);
      } catch (err) {
        showLiveFeedback('Resume scan blocked/failed: ' + err.message, false);
        resumeScanJobBtn.disabled = false;
      }
    });
  }

  // Region and Country-Code Enforcement synchronization
  if (liveRegionSelect) {
    liveRegionSelect.addEventListener('change', () => {
      if (regionSelect) regionSelect.value = liveRegionSelect.value;
      if (currentMode === 'LIVE' && liveRecords && liveRecords.length > 0) {
        const sObj = liveObjectSelectedValue ? liveObjectSelectedValue.value : (liveObjectSearchInput ? liveObjectSearchInput.value : 'Account');
        fetchLiveAnalysis(sObj);
      }
    });
  }

  if (liveEnforceExplicitCheck) {
    liveEnforceExplicitCheck.addEventListener('change', () => {
      if (enforceExplicitCheck) enforceExplicitCheck.checked = liveEnforceExplicitCheck.checked;
      if (currentMode === 'LIVE' && liveRecords && liveRecords.length > 0) {
        const sObj = liveObjectSelectedValue ? liveObjectSelectedValue.value : (liveObjectSearchInput ? liveObjectSearchInput.value : 'Account');
        fetchLiveAnalysis(sObj);
      }
    });
  }

  if (regionSelect) {
    regionSelect.addEventListener('change', () => {
      if (liveRegionSelect) liveRegionSelect.value = regionSelect.value;
    });
  }

  if (enforceExplicitCheck) {
    enforceExplicitCheck.addEventListener('change', () => {
      if (liveEnforceExplicitCheck) liveEnforceExplicitCheck.checked = enforceExplicitCheck.checked;
    });
  }

  initLiveObjectSearch();

  // 1. Execute Scan
  scanBtn.addEventListener('click', async () => {
    const sObjectType = objectSelect.value;
    const defaultRegion = regionSelect.value;
    const enforceExplicit = enforceExplicitCheck.checked;

    scanBtn.disabled = true;
    scanBtnText.textContent = 'Scanning in RAM...';

    try {
      const summary = await sendApiRequest('/api/scan', {
        method: 'POST',
        body: JSON.stringify({
          sObjectType,
          defaultRegion,
          enforceExplicitCountryCode: enforceExplicit
        })
      });

      totalRecordsVal.textContent = summary.totalRecords || summary.totalRecordsScanned || 0;
      dupClustersVal.textContent = summary.clustersCount ?? summary.duplicateClusterCount ?? 0;
      qualityIssuesVal.textContent = summary.qualityIssuesCount ?? summary.qualityIssueCount ?? 0;
      dupTabCount.textContent = summary.clustersCount ?? summary.duplicateClusterCount ?? 0;
      qualityTabCount.textContent = summary.qualityIssuesCount ?? summary.qualityIssueCount ?? 0;

      // Load Details
      await loadDuplicates(sObjectType);
      await loadQualityPreviews(sObjectType, defaultRegion, enforceExplicit);
      await loadDashboardData();
    } catch (err) {
      alert('Scan error: ' + err.message);
    } finally {
      scanBtn.disabled = false;
      scanBtnText.textContent = 'Run In-Memory Scan';
    }
  });

  // 2. Load Duplicates
  async function loadDuplicates(sObjectType) {
    const duplicates = await sendApiRequest(`/api/duplicates/${sObjectType}`);
    duplicateList.innerHTML = '';

    if (!duplicates || duplicates.length === 0) {
      duplicateList.innerHTML = '<div class="empty-state">No duplicate clusters found.</div>';
      return;
    }

    duplicates.forEach(cluster => {
      const card = document.createElement('div');
      card.className = 'cluster-card';

      const highClass = cluster.confidenceScore >= 80 ? 'high' : '';
      card.innerHTML = `
        <div class="cluster-header">
          <strong>${cluster.clusterId} (${cluster.records.length} records)</strong>
          <span class="badge-confidence ${highClass}">${cluster.confidenceScore}% Match</span>
        </div>
        <div class="reasons-box">
          ${cluster.matchReasons.map(r => `<div>• ${escapeHtml(r)}</div>`).join('')}
        </div>
        <div style="font-size:11px; margin-bottom:8px; color:#475569;">
          <strong>Suggested Master:</strong> <code>${cluster.suggestedMasterId}</code><br>
          <em>${escapeHtml(cluster.masterSelectionReason)}</em>
        </div>
        <table class="diff-table">
          <thead>
            <tr><th>Record Name</th><th>Phone</th><th>City</th><th>ID</th></tr>
          </thead>
          <tbody>
            ${cluster.records.map(r => `
              <tr style="${r.id === cluster.suggestedMasterId ? 'background:#f0fdf4; font-weight:600;' : ''}">
                <td>${escapeHtml(r.name || '')} ${r.id === cluster.suggestedMasterId ? '<span class="tag tag-secure" style="margin-left:6px;">Master</span>' : ''}</td>
                <td>${escapeHtml(r.fields.Phone || '')}</td>
                <td>${escapeHtml(r.fields.BillingCity || '')}</td>
                <td><code>${r.id}</code></td>
              </tr>
            `).join('')}
          </tbody>
        </table>
        <div style="margin-top:10px; display:flex; justify-content:flex-end;">
          <button class="btn btn-secondary preview-merge-btn" data-cluster-id="${cluster.clusterId}" data-master-id="${cluster.suggestedMasterId}">
            Review & Merge
          </button>
        </div>
      `;

      card.querySelector('.preview-merge-btn').addEventListener('click', (e) => {
        openMergeProposal(sObjectType, cluster.suggestedMasterId, cluster.clusterId, cluster);
      });

      duplicateList.appendChild(card);
    });
  }

  // =========================================================================
  // 3. Controlled Merge Engine — 5-Stage Guided Merge Experience
  // =========================================================================
  let currentMergeStep = 1;
  let activeMergeProposal = null;
  let currentCluster = null;
  let selectedMasterId = null;
  let selectedSecondaryIds = [];
  let survivorshipRules = {};
  let userOverrides = {};
  let expectedOriginalValues = {};
  let lastExecutedResult = null;
  let wizardFieldFilter = 'all';

  async function openMergeProposal(sObjectType, masterRecordId, clusterId, cluster, initialOverrides = null) {
    try {
      currentCluster = cluster || null;
      selectedMasterId = masterRecordId;
      selectedSecondaryIds = [];
      survivorshipRules = {};
      userOverrides = initialOverrides && typeof initialOverrides === 'object' ? { ...initialOverrides } : {};
      expectedOriginalValues = {};
      lastExecutedResult = null;
      wizardFieldFilter = 'all';

      if (!clusterId || !String(clusterId).trim()) {
        throw new Error('Explicit duplicate cluster selection is required before opening the Merge Safety Wizard.');
      }

      const isLive = currentMode === 'LIVE';
      const sourceParam = isLive ? '&source=LIVE' : '';
      const scanIdParam = (typeof activeScanJobId === 'string' && activeScanJobId) ? `&scanId=${encodeURIComponent(activeScanJobId)}` : '';
      const proposalPayload = {
        sObjectType,
        clusterId: String(clusterId).trim(),
        masterRecordId,
        userOverrides,
        source: isLive ? 'LIVE' : 'MOCK'
      };
      if (typeof activeScanJobId === 'string' && activeScanJobId) {
        proposalPayload.scanId = activeScanJobId;
      }
      const proposal = await sendApiRequest(`/api/resolution/merge-proposal?sObjectType=${encodeURIComponent(sObjectType)}&masterRecordId=${encodeURIComponent(masterRecordId || '')}&clusterId=${encodeURIComponent(String(clusterId).trim())}${scanIdParam}${sourceParam}`, {
        method: 'POST',
        body: JSON.stringify(proposalPayload)
      });

      activeMergeProposal = proposal;
      if (!Array.isArray(activeMergeProposal.records) || activeMergeProposal.records.length === 0) {
        const fallbackRecs = (currentCluster && Array.isArray(currentCluster.records)) ? currentCluster.records : [];
        activeMergeProposal.records = fallbackRecs.map(r => ({
          id: r.Id || r.id,
          name: r.Name || `${r.FirstName || ''} ${r.LastName || ''}`.trim() || r.Company || r.Id || r.id,
          fields: r.fields || r
        })).filter(r => r.id);
      }
      selectedMasterId = proposal.masterRecordId || masterRecordId;
      selectedSecondaryIds = (proposal.secondaryRecordIds && proposal.secondaryRecordIds.length > 0)
        ? [...proposal.secondaryRecordIds]
        : (proposal.records ? proposal.records.filter(r => r.id !== selectedMasterId).map(r => r.id) : []);

      // Record expected values for stale check
      if (proposal.records && proposal.records.length > 0) {
        proposal.records.forEach(r => {
          expectedOriginalValues[r.id] = { ...(r.fields || {}) };
          if (r.name) expectedOriginalValues[r.id]['Name'] = r.name;
        });
      }

      // Apply any overrides provided from workspace as USER_SELECTED_VALUE
      Object.keys(userOverrides).forEach(k => {
        survivorshipRules[k] = 'USER_SELECTED_VALUE';
      });

      goToWizardStep(1);
      mergeModal.classList.remove('hidden');
    } catch (err) {
      alert('Error preparing guided merge: ' + err.message);
    }
  }

  function updateStepIndicator(step) {
    if (!wizardStepIndicator) return;
    const effectiveStep = step === 'result' ? 6 : Number(step);
    const dots = wizardStepIndicator.querySelectorAll('.step-dot');
    dots.forEach(dot => {
      const s = parseInt(dot.dataset.step, 10);
      dot.classList.remove('active', 'completed');
      if (s === effectiveStep) {
        dot.classList.add('active');
      } else if (s < effectiveStep) {
        dot.classList.add('completed');
      }
    });
  }

  function goToWizardStep(step) {
    currentMergeStep = step;
    updateStepIndicator(step);

    if (prevStepBtn) {
      prevStepBtn.classList.toggle('hidden', step === 1 || step === 'result');
    }

    if (step === 'result') {
      if (nextStepBtn) nextStepBtn.classList.add('hidden');
      if (executeMergeBtn) executeMergeBtn.classList.add('hidden');
      if (dismissModalBtn) dismissModalBtn.textContent = 'Done';
      renderMergeReceipt();
      return;
    }

    if (step === 5) {
      if (nextStepBtn) nextStepBtn.classList.add('hidden');
      if (executeMergeBtn) {
        executeMergeBtn.classList.remove('hidden');
        executeMergeBtn.disabled = true;
        const isLive = (activeMergeProposal && (activeMergeProposal.source === 'SALESFORCE_LIVE' || activeMergeProposal.source === 'LIVE')) || currentMode === 'LIVE';
        executeMergeBtn.textContent = mergeExecuteButtonLabel(isLive);
      }
      if (dismissModalBtn) dismissModalBtn.textContent = 'Cancel';
      renderStep5ConfirmMerge();
      return;
    }

    if (executeMergeBtn) executeMergeBtn.classList.add('hidden');
    if (nextStepBtn) {
      nextStepBtn.classList.remove('hidden');
      nextStepBtn.disabled = false;
      if (step === 1) nextStepBtn.textContent = 'Continue: Choose Master \u2192';
      else if (step === 2) nextStepBtn.textContent = 'Continue: Choose Field Values \u2192';
      else if (step === 3) nextStepBtn.textContent = 'Continue: Review Merge Impact \u2192';
      else if (step === 4) nextStepBtn.textContent = 'Continue: Confirm Merge \u2192';
    }
    if (dismissModalBtn) dismissModalBtn.textContent = 'Cancel';

    if (step === 1) renderStep1DuplicateReview();
    else if (step === 2) renderStep2ChooseMaster();
    else if (step === 3) renderStep3FieldValues();
    else if (step === 4) renderStep4MergeImpact();
  }

  function validateStep1Or2Selection() {
    const errorMsg = modalBody.querySelector('#step1ValidationMsg') || modalBody.querySelector('#step2ValidationMsg');
    if (!selectedMasterId) {
      if (errorMsg) {
        errorMsg.textContent = 'Please select which record to keep.';
        errorMsg.classList.remove('hidden');
      }
      if (nextStepBtn) nextStepBtn.disabled = true;
      return false;
    }
    if (!selectedSecondaryIds || selectedSecondaryIds.length === 0) {
      if (errorMsg) {
        errorMsg.textContent = 'Please select at least one duplicate record to merge.';
        errorMsg.classList.remove('hidden');
      }
      if (nextStepBtn) nextStepBtn.disabled = true;
      return false;
    }
    if (errorMsg) errorMsg.classList.add('hidden');
    if (nextStepBtn) nextStepBtn.disabled = false;
    return true;
  }

  // --- Stage 1: Review Duplicates ---
  function renderStep1DuplicateReview() {
    if (!activeMergeProposal || !activeMergeProposal.records) return;
    const records = activeMergeProposal.records;
    const showAdv = isAdvancedDetailsEnabled();
    const objLabel = activeMergeProposal.objectLabel || humanizeApiName(activeMergeProposal.sObjectType || 'Record');
    const matchScore = currentCluster && currentCluster.confidenceScore != null ? currentCluster.confidenceScore : null;
    const matchReasons = (currentCluster && Array.isArray(currentCluster.matchReasons) && currentCluster.matchReasons.length > 0)
      ? currentCluster.matchReasons
      : ['Matching core business fields detected between records'];

    modalBody.innerHTML = `
      <div style="margin-bottom:12px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; background:#f8fafc; padding:10px 12px; border-radius:6px; border:1px solid #e2e8f0;">
        <div style="font-size:12px;">
          <strong>Object:</strong> ${escapeHtml(objLabel)}
          ${showAdv && activeMergeProposal.sObjectType ? `<code style="font-size:10px; margin-left:4px;">(${escapeHtml(activeMergeProposal.sObjectType)})</code>` : ''}
          &nbsp;|&nbsp; <strong>Records Compared:</strong> ${records.length}
          ${showAdv && activeMergeProposal.clusterId ? `&nbsp;|&nbsp; <code>${escapeHtml(activeMergeProposal.clusterId)}</code>` : ''}
        </div>
        ${matchScore != null ? `<span class="classification-badge ${getClusterClassification(matchScore, currentCluster?.matchClassification).badgeClass}">Match Score: ${matchScore}/100</span>` : ''}
      </div>

      <div class="master-reason-card" style="background:#eff6ff; border-color:#bfdbfe; color:#1e3a8a;">
        <strong>Why These Records Match</strong>
        <ul class="master-reason-list">
          ${matchReasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}
        </ul>
      </div>

      <div class="merge-step-card">
        <div class="merge-step-title">
          <span>Stage 1 &mdash; Review Duplicate Records</span>
        </div>
        <div style="font-size:11px; color:#64748b; margin-bottom:8px;">
          Confirm which duplicate records should be included in this merge. Uncheck any record that does not belong to this group.
        </div>

        <div class="table-container" style="max-height:260px; overflow-y:auto;">
          <table class="diff-table">
            <thead>
              <tr>
                <th style="width:52px; text-align:center;">Include</th>
                <th>Record Name</th>
                <th>Phone</th>
                <th>Email</th>
                <th>City</th>
                <th>Salesforce</th>
                ${showAdv ? '<th>Record ID</th>' : ''}
              </tr>
            </thead>
            <tbody>
              ${records.map(r => {
                const isMaster = r.id === selectedMasterId;
                const isIncluded = isMaster || selectedSecondaryIds.includes(r.id);
                const fields = r.fields || {};
                const cityVal = fields.BillingCity || fields.ShippingCity || fields.MailingCity || fields.City || '—';
                return `
                  <tr style="${isMaster ? 'background:#f0fdf4;' : ''}">
                    <td style="text-align:center;">
                      <input type="checkbox" class="wizard-sec-check" value="${escapeHtml(r.id)}" ${isIncluded ? 'checked' : ''} ${isMaster ? 'disabled' : ''}>
                    </td>
                    <td>
                      <strong>${escapeHtml(r.name || 'Record')}</strong>
                      ${isMaster ? '<span class="tag tag-secure" style="margin-left:6px; font-size:9px;">Default Keep</span>' : '<span class="tag tag-neutral" style="margin-left:6px; font-size:9px;">Duplicate</span>'}
                    </td>
                    <td>${escapeHtml(fields.Phone || fields.MobilePhone || '—')}</td>
                    <td>${escapeHtml(fields.Email || fields.Website || '—')}</td>
                    <td>${escapeHtml(cityVal)}</td>
                    <td>${renderViewInSalesforceLink(r.id, 'View in Salesforce')}</td>
                    ${showAdv ? `<td><code>${escapeHtml(r.id)}</code></td>` : ''}
                  </tr>
                `;
              }).join('')}
            </tbody>
          </table>
        </div>
        <div id="step1ValidationMsg" class="pairing-feedback error hidden" style="margin-top:8px;"></div>
      </div>
    `;

    modalBody.querySelectorAll('.wizard-sec-check').forEach(chk => {
      chk.addEventListener('change', (e) => {
        const id = e.target.value;
        if (e.target.checked) {
          if (id !== selectedMasterId && !selectedSecondaryIds.includes(id)) {
            selectedSecondaryIds.push(id);
          }
        } else {
          selectedSecondaryIds = selectedSecondaryIds.filter(item => item !== id);
        }
        validateStep1Or2Selection();
      });
    });
    validateStep1Or2Selection();
  }

  // --- Stage 2: Choose Master Record ---
  function renderStep2ChooseMaster() {
    if (!activeMergeProposal || !activeMergeProposal.records) return;
    const records = activeMergeProposal.records.filter(r => r.id === selectedMasterId || selectedSecondaryIds.includes(r.id));
    const showAdv = isAdvancedDetailsEnabled();
    const recMasterId = activeMergeProposal.recommendedMasterId || (currentCluster && currentCluster.suggestedMasterId) || activeMergeProposal.masterRecordId;
    const reasons = (Array.isArray(activeMergeProposal.masterSelectionReasons) && activeMergeProposal.masterSelectionReasons.length > 0)
      ? activeMergeProposal.masterSelectionReasons
      : (currentCluster && Array.isArray(currentCluster.masterSelectionReasons) && currentCluster.masterSelectionReasons.length > 0
        ? currentCluster.masterSelectionReasons
        : ['Most complete verified business profile']);
    const candidateScores = activeMergeProposal.candidateMasterScores || (currentCluster && currentCluster.candidateMasterScores) || {};

    modalBody.innerHTML = `
      <div class="master-reason-card">
        <strong>Why We Recommend Keeping This Record</strong>
        <ul class="master-reason-list">
          ${reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}
        </ul>
        <div style="font-size:10px; color:#166534;">
          Note: Higher field count alone does not guarantee the best record &mdash; verified email, phone, active relationships, and key business fields are weighted together.
        </div>
      </div>

      <div class="merge-step-card">
        <div class="merge-step-title">
          <span>Stage 2 &mdash; Choose Master Record (Record to Keep)</span>
        </div>
        <div style="font-size:11px; color:#64748b; margin-bottom:10px;">
          Select the surviving <strong>Record to Keep</strong>. All other included records become <strong>Records to Merge</strong> and will be consolidated into this record.
        </div>

        <div class="wizard-summary-grid">
          ${records.map(r => {
            const isMaster = r.id === selectedMasterId;
            const isRec = r.id === recMasterId;
            const cs = candidateScores[r.id] || {};
            const populatedCount = cs.populatedBusinessFields != null
              ? cs.populatedBusinessFields
              : Object.values(r.fields || {}).filter(v => v !== null && v !== undefined && String(v).trim() !== '').length;
            const summaryReason = cs.summaryReason || '';
            return `
              <label class="wizard-compare-box ${isRec ? 'is-recommended' : ''}" style="cursor:pointer; display:block; border-width:${isMaster ? '2px' : '1px'}; border-color:${isMaster ? '#0284c7' : '#cbd5e1'};">
                <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px; margin-bottom:6px;">
                  <div style="display:flex; align-items:center; gap:6px;">
                    <input type="radio" name="wizardMasterRadio" value="${escapeHtml(r.id)}" ${isMaster ? 'checked' : ''}>
                    <strong style="font-size:13px; color:#0f172a;">${escapeHtml(r.name || 'Record')}</strong>
                  </div>
                  ${isRec ? '<span class="tag tag-secure" style="font-size:9px;">Recommended</span>' : ''}
                </div>
                <div style="font-size:11px; color:#475569; margin-bottom:6px;">
                  Populated Business Fields: <strong>${populatedCount}</strong>
                  ${summaryReason ? `<div style="font-size:10px; color:#15803d; margin-top:2px;">${escapeHtml(summaryReason)}</div>` : ''}
                </div>
                <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px;">
                  ${renderViewInSalesforceLink(r.id, 'View in Salesforce')}
                  <span style="font-size:10px; font-weight:700; color:${isMaster ? '#0284c7' : '#64748b'};">
                    ${isMaster ? 'Selected: Record to Keep' : 'Will be Merged'}
                  </span>
                </div>
                ${showAdv ? `<span class="api-hint-sub" style="margin-top:4px;">${escapeHtml(r.id)}</span>` : ''}
              </label>
            `;
          }).join('')}
        </div>
        <div id="step2ValidationMsg" class="pairing-feedback error hidden" style="margin-top:8px;"></div>
      </div>
    `;

    modalBody.querySelectorAll('input[name="wizardMasterRadio"]').forEach(radio => {
      radio.addEventListener('change', (e) => {
        const newMaster = e.target.value;
        const oldMaster = selectedMasterId;
        selectedMasterId = newMaster;
        selectedSecondaryIds = selectedSecondaryIds.filter(id => id !== newMaster);
        if (oldMaster && oldMaster !== newMaster && !selectedSecondaryIds.includes(oldMaster)) {
          selectedSecondaryIds.push(oldMaster);
        }
        renderStep2ChooseMaster();
      });
    });
    validateStep1Or2Selection();
  }

  // --- Stage 3: Choose Field Values ---
  function renderStep3FieldValues() {
    if (!activeMergeProposal || !activeMergeProposal.fieldDiffs) return;
    const diffs = activeMergeProposal.fieldDiffs;
    const records = activeMergeProposal.records || [];
    const sObjectType = activeMergeProposal.sObjectType || 'Account';
    const describe = cachedObjectDescribes[sObjectType];
    const fieldLabelsMap = activeMergeProposal.fieldLabels || {};
    const showAdv = isAdvancedDetailsEnabled();
    const masterRec = records.find(r => r.id === selectedMasterId) || records[0] || {};
    const dupRecs = records.filter(r => r.id !== selectedMasterId && selectedSecondaryIds.includes(r.id));
    const dupLabel = dupRecs.length === 1 ? (dupRecs[0].name || 'Record B') : 'Duplicate Records';

    const descMetaMap = new Map();
    if (describe && Array.isArray(describe.fields)) {
      describe.fields.forEach(f => {
        if (f && f.name) descMetaMap.set(f.name.toLowerCase(), f);
      });
    }

    let sameCount = 0;
    let diffCount = 0;
    let missingDataCount = 0;

    const groupedDiffs = new Map(WORKSPACE_FIELD_GROUPS.map(g => [g, []]));
    diffs.forEach(fd => {
      const fName = fd.fieldName;
      const meta = descMetaMap.get(String(fName).toLowerCase()) || null;
      const mVal = fd.masterValue != null ? String(fd.masterValue).trim() : '';
      const candEntries = Object.entries(fd.candidateValues || {}).filter(([id]) => id !== selectedMasterId && selectedSecondaryIds.includes(id));
      const primaryDupVal = candEntries.length > 0 && candEntries[0][1] != null ? String(candEntries[0][1]).trim() : '';
      const anyDupVal = candEntries.some(([, v]) => v != null && String(v).trim() !== '');

      let compStatus = 'same';
      let filterCategory = 'same';
      if (!mVal && !anyDupVal) {
        compStatus = 'Missing in Both';
        filterCategory = 'missing';
        missingDataCount++;
      } else if (!mVal && anyDupVal) {
        compStatus = 'Missing in Record A';
        filterCategory = 'missing-diff';
        diffCount++;
        missingDataCount++;
      } else if (mVal && !anyDupVal) {
        compStatus = 'Missing in Record B';
        filterCategory = 'missing';
        missingDataCount++;
      } else if (fd.hasConflict || (primaryDupVal && mVal !== primaryDupVal)) {
        compStatus = 'Different';
        filterCategory = 'diff';
        diffCount++;
      } else {
        compStatus = 'Same';
        filterCategory = 'same';
        sameCount++;
      }

      const grp = classifyComparisonFieldGroup(fName, meta, sObjectType);
      groupedDiffs.get(grp).push({ fd, meta, compStatus, filterCategory, mVal, candEntries, primaryDupVal });
    });

    const rowVisibleForFilter = (filterCategory) => {
      if (wizardFieldFilter === 'differences') return filterCategory === 'diff' || filterCategory === 'missing-diff';
      if (wizardFieldFilter === 'missing') return filterCategory === 'missing' || filterCategory === 'missing-diff';
      return true;
    };

    const statusBadgeHtml = (statusLabel) => {
      if (statusLabel === 'Same') return '<span class="comp-status-chip chip-matching">Same</span>';
      if (statusLabel === 'Different') return '<span class="comp-status-chip chip-conflict">Different</span>';
      if (statusLabel === 'Missing in Both') return '<span class="comp-status-chip chip-empty-both">Missing in Both</span>';
      return `<span class="comp-status-chip chip-missing-one">${escapeHtml(statusLabel)}</span>`;
    };

    modalBody.innerHTML = `
      <div class="merge-step-card">
        <div class="merge-step-title">
          <span>Stage 3 &mdash; Choose Field Values</span>
        </div>
        <div style="font-size:11px; color:#64748b; margin-bottom:10px;">
          Choose which value to keep for each business field on <strong>${escapeHtml(masterRec.name || 'Record A')}</strong>. System and read-only fields are protected automatically.
        </div>

        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:10px; background:#f8fafc; padding:8px 10px; border-radius:6px; border:1px solid #e2e8f0;">
          <div class="comp-filter-bar" role="group" aria-label="Filter stage 3 fields">
            <button type="button" class="comp-filter-pill wizard-field-filter-btn ${wizardFieldFilter === 'all' ? 'active' : ''}" data-filter="all">All Fields (${diffs.length})</button>
            <button type="button" class="comp-filter-pill wizard-field-filter-btn ${wizardFieldFilter === 'differences' ? 'active' : ''}" data-filter="differences">Differences Only (${diffCount})</button>
            <button type="button" class="comp-filter-pill wizard-field-filter-btn ${wizardFieldFilter === 'missing' ? 'active' : ''}" data-filter="missing">Missing Data (${missingDataCount})</button>
          </div>
          <div style="display:flex; align-items:center; gap:6px;">
            <select id="globalStratSelect" style="font-size:11px; padding:4px 8px; border-radius:4px; border:1px solid #cbd5e1;">
              <option value="USE_NON_EMPTY_VALUE">Fill Missing from Duplicate</option>
              <option value="KEEP_MASTER_VALUE">Keep Record A Values</option>
              <option value="MOST_COMPLETE_VALUE">Keep Longest / Most Complete</option>
            </select>
            <button id="applyGlobalStratBtn" class="btn btn-secondary btn-xs" type="button">Apply Rule</button>
          </div>
        </div>

        <div class="table-container" style="max-height:310px; overflow-y:auto;">
          <table class="field-diff-table">
            <thead>
              <tr>
                <th style="width:20%;">Field</th>
                <th style="width:24%;">Record A (Keep)</th>
                <th style="width:24%;">Record B (${escapeHtml(dupLabel)})</th>
                <th style="width:32%;">Comparison &amp; Value to Keep</th>
              </tr>
            </thead>
            <tbody>
              ${WORKSPACE_FIELD_GROUPS.map(groupName => {
                const groupItems = (groupedDiffs.get(groupName) || []).filter(item => rowVisibleForFilter(item.filterCategory));
                if (groupItems.length === 0) return '';
                return `
                  <tr class="comp-group-header">
                    <td colspan="4">
                      <div class="comp-group-header-inner">
                        <span>${escapeHtml(groupName)}</span>
                        <span class="comp-group-count">${groupItems.length} field${groupItems.length === 1 ? '' : 's'}</span>
                      </div>
                    </td>
                  </tr>
                  ${groupItems.map(({ fd, meta, compStatus, mVal, candEntries, primaryDupVal }) => {
                    const label = fieldLabelsMap[fd.fieldName] || getFriendlyFieldLabel(fd.fieldName, meta);
                    const isReadOnly = !!fd.isReadOnly;
                    const strat = survivorshipRules[fd.fieldName] || fd.strategyApplied || 'USE_NON_EMPTY_VALUE';
                    const finalVal = userOverrides[fd.fieldName] !== undefined ? userOverrides[fd.fieldName] : (fd.survivingValue || '');
                    const hasConflict = compStatus === 'Different';
                    const recBText = candEntries.length > 0
                      ? candEntries.map(([id, v]) => v ? escapeHtml(String(v)) : '<span class="val-blank">Blank</span>').join('<br>')
                      : '<span class="val-blank">Blank</span>';
                    return `
                      <tr style="${hasConflict ? 'background:#fffbeb;' : ''}">
                        <td>
                          <strong>${escapeHtml(label)}</strong>
                          ${showAdv ? `<span class="api-hint-sub">${escapeHtml(fd.fieldName)}</span>` : ''}
                          ${isReadOnly ? '<br><span class="badge-system-ro">Protected / Read-Only</span>' : ''}
                        </td>
                        <td><span class="${isReadOnly ? 'val-read-only' : 'val-surviving'}">${mVal ? escapeHtml(mVal) : '<span class="val-blank">Blank</span>'}</span></td>
                        <td>${recBText}</td>
                        <td>
                          <div style="margin-bottom:4px;">${statusBadgeHtml(compStatus)}</div>
                          ${isReadOnly ? `
                            <span style="font-size:10px; color:#64748b;">Auto-preserved from kept record</span>
                          ` : `
                            ${hasConflict && primaryDupVal ? `
                              <div style="display:flex; gap:6px; margin-bottom:4px; font-size:10px;">
                                <button type="button" class="btn btn-xs ${finalVal === mVal ? 'btn-primary' : 'btn-outline-secondary'} wizard-pick-val-btn" data-field="${escapeHtml(fd.fieldName)}" data-val="${escapeHtml(mVal)}">Keep A</button>
                                <button type="button" class="btn btn-xs ${finalVal === primaryDupVal ? 'btn-primary' : 'btn-outline-secondary'} wizard-pick-val-btn" data-field="${escapeHtml(fd.fieldName)}" data-val="${escapeHtml(primaryDupVal)}">Use B</button>
                              </div>
                            ` : ''}
                            <input type="text" class="field-custom-input" data-field="${escapeHtml(fd.fieldName)}" value="${escapeHtml(finalVal)}" placeholder="Value to keep" style="font-size:11px; width:100%; padding:3px 6px; border:1px solid #cbd5e1; border-radius:4px;">
                          `}
                        </td>
                      </tr>
                    `;
                  }).join('')}
                `;
              }).join('')}
            </tbody>
          </table>
        </div>
      </div>
    `;

    modalBody.querySelectorAll('.wizard-field-filter-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        wizardFieldFilter = btn.getAttribute('data-filter') || 'all';
        renderStep3FieldValues();
      });
    });

    modalBody.querySelectorAll('.wizard-pick-val-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const field = btn.getAttribute('data-field');
        const val = btn.getAttribute('data-val');
        userOverrides[field] = val;
        survivorshipRules[field] = 'USER_SELECTED_VALUE';
        renderStep3FieldValues();
      });
    });

    modalBody.querySelectorAll('.field-custom-input').forEach(input => {
      input.addEventListener('input', (e) => {
        const field = e.target.dataset.field;
        userOverrides[field] = e.target.value;
        survivorshipRules[field] = 'USER_SELECTED_VALUE';
      });
    });

    const applyGlobalBtn = modalBody.querySelector('#applyGlobalStratBtn');
    if (applyGlobalBtn) {
      applyGlobalBtn.addEventListener('click', () => {
        const globalStrat = modalBody.querySelector('#globalStratSelect').value;
        diffs.forEach(fd => {
          if (!fd.isReadOnly) {
            survivorshipRules[fd.fieldName] = globalStrat;
            delete userOverrides[fd.fieldName];
          }
        });
        renderStep3FieldValues();
      });
    }
  }

  // --- Stage 4: Review Merge Impact ---
  function renderStep4MergeImpact() {
    if (!activeMergeProposal) return;
    const summaries = activeMergeProposal.relatedObjectsSummary || [];
    const impacts = activeMergeProposal.relatedRecordImpacts || [];
    const diffs = activeMergeProposal.fieldDiffs || [];
    const records = activeMergeProposal.records || [];
    const masterRec = records.find(r => r.id === selectedMasterId) || {};
    const masterName = activeMergeProposal.masterRecordName || masterRec.name || 'Record to Keep';
    const dupRecs = records.filter(r => selectedSecondaryIds.includes(r.id));
    const showAdv = isAdvancedDetailsEnabled();

    const updatedFieldsCount = diffs.filter(fd => {
      if (fd.isReadOnly) return false;
      const finalVal = userOverrides[fd.fieldName] !== undefined ? userOverrides[fd.fieldName] : (fd.survivingValue || '');
      return String(finalVal || '') !== String(fd.masterValue || '');
    }).length;

    modalBody.innerHTML = `
      <div class="merge-step-card">
        <div class="merge-step-title">
          <span>Stage 4 &mdash; Review Merge Impact</span>
        </div>

        <div class="wizard-summary-grid">
          <div class="wizard-compare-box is-recommended">
            <div style="font-size:10px; font-weight:700; text-transform:uppercase; color:#15803d;">Record to Keep</div>
            <strong style="font-size:13px; color:#0f172a;">${escapeHtml(masterName)}</strong>
            <div style="margin-top:4px; display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              ${renderViewInSalesforceLink(selectedMasterId, 'View in Salesforce')}
              ${showAdv ? `<span class="api-hint-sub">${escapeHtml(selectedMasterId)}</span>` : ''}
            </div>
            <div style="margin-top:6px; font-size:11px; color:#166534;">
              Field Updates Applied: <strong>${updatedFieldsCount}</strong>
            </div>
          </div>
          <div class="wizard-compare-box">
            <div style="font-size:10px; font-weight:700; text-transform:uppercase; color:#b91c1c;">Records to Merge (${selectedSecondaryIds.length})</div>
            <ul style="margin:4px 0 0 16px; padding:0; font-size:11px;">
              ${selectedSecondaryIds.map(id => {
                const r = dupRecs.find(x => x.id === id);
                return `<li style="margin-bottom:3px;"><strong>${escapeHtml((r && r.name) || 'Duplicate Record')}</strong> ${renderViewInSalesforceLink(id, 'View in Salesforce')} ${showAdv ? `<span class="api-hint-sub">${escapeHtml(id)}</span>` : ''}</li>`;
              }).join('')}
            </ul>
          </div>
        </div>

        <div style="background:#eff6ff; border:1px solid #bfdbfe; border-radius:6px; padding:10px; margin-bottom:12px; font-size:11px; color:#1e40af; line-height:1.45;">
          <strong>Related Records Handling:</strong>
          <p style="margin:4px 0 0 0;">
            ${escapeHtml(activeMergeProposal.safetyNotice || 'Eligible child records will move to the kept record automatically. Any non-reparentable relationships are highlighted clearly below.')}
          </p>
        </div>

        <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap:8px; margin-bottom:12px;">
          ${summaries.length > 0 ? summaries.map(s => {
            const isSupported = s.supported !== false;
            return `
              <div style="background:${isSupported ? '#f8fafc' : '#fffbeb'}; border:1px solid ${isSupported ? '#e2e8f0' : '#fde68a'}; border-radius:6px; padding:8px; text-align:center;">
                <span style="font-size:18px; font-weight:700; color:${isSupported ? '#0284c7' : '#b45309'};">${s.impactedCount}</span>
                <div style="font-size:11px; font-weight:600; color:#334155;">${escapeHtml(s.childObjectLabel || humanizeApiName(s.childSObjectType || s.relationshipName || 'Related'))}</div>
                <span class="${isSupported ? 'impact-badge-reparented' : 'impact-badge-warn'}" style="margin-top:4px; display:inline-block;">
                  ${isSupported ? 'Moved to Kept Record' : 'Attention Required'}
                </span>
                ${s.warning ? `<div style="font-size:10px; color:#92400e; margin-top:4px;">${escapeHtml(s.warning)}</div>` : ''}
              </div>
            `;
          }).join('') : '<div class="empty-state" style="grid-column:1 / -1; padding:10px;">No related child objects found on duplicate records.</div>'}
        </div>

        <div class="table-container" style="max-height:200px; overflow-y:auto;">
          <table class="impact-table">
            <thead>
              <tr>
                <th>Related Record</th>
                <th>Type</th>
                <th>Action</th>
                <th>Salesforce</th>
                ${showAdv ? '<th>Child Record ID</th>' : ''}
              </tr>
            </thead>
            <tbody>
              ${impacts.length > 0 ? impacts.map(imp => {
                const isSup = imp.supported !== false;
                return `
                  <tr>
                    <td><strong>${escapeHtml(imp.recordName || 'Related Record')}</strong></td>
                    <td>${escapeHtml(humanizeApiName(imp.childSObjectType || 'Record'))}</td>
                    <td>
                      <span class="${isSup ? 'impact-badge-reparented' : 'impact-badge-warn'}">
                        ${isSup ? 'Will Move to Kept Record' : escapeHtml(imp.actionTaken || 'Cannot Auto-Preserve')}
                      </span>
                    </td>
                    <td>${imp.recordId ? renderViewInSalesforceLink(imp.recordId, 'View in Salesforce') : '—'}</td>
                    ${showAdv ? `<td><code>${escapeHtml(imp.recordId || '')}</code></td>` : ''}
                  </tr>
                `;
              }).join('') : `
                <tr>
                  <td colspan="${showAdv ? 5 : 4}" style="text-align:center; color:#94a3b8;">No individual child records impacted.</td>
                </tr>
              `}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  // --- Stage 5: Confirm Merge ---
  function renderStep5ConfirmMerge() {
    if (!activeMergeProposal) return;
    const diffs = activeMergeProposal.fieldDiffs || [];
    const impacts = activeMergeProposal.relatedRecordImpacts || [];
    const summaries = activeMergeProposal.relatedObjectsSummary || [];
    const records = activeMergeProposal.records || [];
    const masterRec = records.find(r => r.id === selectedMasterId) || {};
    const masterName = activeMergeProposal.masterRecordName || masterRec.name || 'Record to Keep';
    const fieldLabelsMap = activeMergeProposal.fieldLabels || {};
    const showAdv = isAdvancedDetailsEnabled();
    const isLive = (activeMergeProposal && (activeMergeProposal.source === 'SALESFORCE_LIVE' || activeMergeProposal.source === 'LIVE')) || currentMode === 'LIVE';

    const updatedFields = diffs.filter(fd => {
      if (fd.isReadOnly) return false;
      const finalVal = userOverrides[fd.fieldName] !== undefined ? userOverrides[fd.fieldName] : (fd.survivingValue || '');
      return String(finalVal || '') !== String(fd.masterValue || '');
    });

    const totalImpactedRelated = summaries.reduce((acc, s) => acc + (Number(s.impactedCount) || 0), 0) || impacts.length;
    const unsupportedCount = summaries.filter(s => s.supported === false && (Number(s.impactedCount) || 0) > 0).length;

    modalBody.innerHTML = `
      <div class="merge-step-card">
        <div class="merge-step-title">
          <span>Stage 5 &mdash; Final Confirmation &amp; Safety Check</span>
          <span class="tag tag-token">READY TO CONFIRM</span>
        </div>
        <div style="font-size:11px; color:#64748b; margin-bottom:10px;">
          Review everything below one last time before applying the merge.
        </div>

        <div class="wizard-compare-box" style="margin-bottom:10px;">
          <div style="display:grid; grid-template-columns: 1fr 1fr; gap:8px; font-size:12px;">
            <div>
              <strong>Record to Keep:</strong><br>
              ${escapeHtml(masterName)}
              <div style="margin-top:3px;">${renderViewInSalesforceLink(selectedMasterId, 'View in Salesforce')}</div>
              ${showAdv ? `<span class="api-hint-sub">${escapeHtml(selectedMasterId)}</span>` : ''}
            </div>
            <div>
              <strong>Records to Merge (${selectedSecondaryIds.length}):</strong><br>
              ${selectedSecondaryIds.map(id => {
                const r = records.find(x => x.id === id);
                return `<div>${escapeHtml((r && r.name) || 'Duplicate Record')} ${renderViewInSalesforceLink(id, 'View')} ${showAdv ? `<code>${escapeHtml(id)}</code>` : ''}</div>`;
              }).join('')}
            </div>
          </div>
          <div style="margin-top:8px; padding-top:6px; border-top:1px solid #e2e8f0; font-size:11px;">
            <strong>What Will Change:</strong> ${updatedFields.length} field update(s) on kept record &middot; ${totalImpactedRelated} related record(s) reviewed
            ${unsupportedCount > 0 ? `<span class="impact-badge-warn" style="margin-left:6px;">${unsupportedCount} relationship warning(s)</span>` : ''}
          </div>
        </div>

        <div style="margin-bottom:12px;">
          <strong style="font-size:11px; color:#334155;">Field Updates Summary (${updatedFields.length} change(s)):</strong>
          <div class="table-container" style="max-height:150px; overflow-y:auto; margin-top:4px;">
            <table class="field-diff-table">
              <thead>
                <tr>
                  <th style="width:30%;">Field</th>
                  <th style="width:35%;">Current Value (Kept Record)</th>
                  <th style="width:35%;">New Value After Merge</th>
                </tr>
              </thead>
              <tbody>
                ${updatedFields.length > 0 ? updatedFields.map(fd => {
                  const finalVal = userOverrides[fd.fieldName] !== undefined ? userOverrides[fd.fieldName] : (fd.survivingValue || '');
                  const lbl = fieldLabelsMap[fd.fieldName] || humanizeApiName(fd.fieldName);
                  return `
                    <tr>
                      <td><strong>${escapeHtml(lbl)}</strong>${showAdv ? `<span class="api-hint-sub">${escapeHtml(fd.fieldName)}</span>` : ''}</td>
                      <td><span class="val-old">${escapeHtml(fd.masterValue || 'Blank')}</span></td>
                      <td><span class="val-new">${escapeHtml(finalVal)}</span></td>
                    </tr>
                  `;
                }).join('') : `
                  <tr>
                    <td colspan="3" style="text-align:center; color:#94a3b8; font-size:11px;">No field changes needed; the kept record already has the chosen values.</td>
                  </tr>
                `}
              </tbody>
            </table>
          </div>
        </div>

        <div style="${isLive ? 'background:#fef2f2; border:1px solid #fecaca; color:#991b1b;' : 'background:#fffbeb; border:1px solid #fef3c7; color:#78350f;'} border-radius:6px; padding:8px 12px; margin-bottom:12px; font-size:11px; line-height:1.4;">
          <strong>${isLive ? 'Live Salesforce Merge Warning:' : 'Sandbox / Local Simulation Notice:'}</strong>
          ${isLive
            ? 'This action merges the duplicate records into the kept record in Salesforce, moves duplicates to the Salesforce Recycle Bin, and writes a permanent audit log.'
            : 'Runs against local test data without modifying live Salesforce records, while saving a permanent audit record.'}
        </div>

        <div style="background:#f0fdf4; border:1px solid #bbf7d0; border-radius:6px; padding:10px;">
          <label class="checkbox-label" style="font-weight:600; color:#166534; cursor:pointer; font-size:11px; align-items:flex-start;">
            <input type="checkbox" id="confirmMergeCheckbox" style="margin-top:2px;">
            <span>I have reviewed the chosen record to keep (<strong>${escapeHtml(masterName)}</strong>), selected field values, and related record impact, and confirm this merge.</span>
          </label>
        </div>

        ${isLive ? `
        <div style="margin-top:10px; padding:8px 10px; border-radius:6px; font-size:11px; background:${isProductionEnvironment() ? '#fef2f2' : '#eff6ff'}; border:1px solid ${isProductionEnvironment() ? '#fecaca' : '#bfdbfe'}; color:${isProductionEnvironment() ? '#991b1b' : '#1e3a8a'};">
          <strong>Connected org:</strong> ${escapeHtml(activeOrgName || '(unnamed)')}
          &middot; <strong>Org ID:</strong> <code>${escapeHtml(activeOrgId || 'unknown')}</code>
          &middot; <strong>Environment:</strong> <strong>${escapeHtml(orgEnvironmentLabel())}</strong>
        </div>
        ${isProductionEnvironment() ? `
        <div style="margin-top:8px;">
          <label for="mergeProductionConfirmInput" style="font-size:11px; font-weight:600; color:#991b1b;">
            PRODUCTION ORG: type CONFIRM to enable the live merge
          </label>
          <input type="text" id="mergeProductionConfirmInput" autocomplete="off" placeholder="CONFIRM"
                 style="width:100%; margin-top:4px; padding:6px 8px; border:1px solid #fca5a5; border-radius:4px;">
        </div>` : ''}` : ''}

        <div id="mergeErrorBanner" class="pairing-feedback error hidden" style="margin-top:10px;"></div>
      </div>
    `;

    const confirmCheck = modalBody.querySelector('#confirmMergeCheckbox');
    const prodConfirmInput = modalBody.querySelector('#mergeProductionConfirmInput');
    const syncMergeExecuteState = () => {
      if (!executeMergeBtn) return;
      const typedOk = !prodConfirmInput || prodConfirmInput.value.trim() === 'CONFIRM';
      executeMergeBtn.disabled = !(confirmCheck && confirmCheck.checked) || !typedOk;
    };
    if (confirmCheck) {
      confirmCheck.addEventListener('change', syncMergeExecuteState);
    }
    if (prodConfirmInput) {
      prodConfirmInput.addEventListener('input', syncMergeExecuteState);
    }
    syncMergeExecuteState();
  }

  // --- Post-Merge Receipt ---
  function renderMergeReceipt() {
    if (!lastExecutedResult) return;
    const res = lastExecutedResult;
    const showAdv = isAdvancedDetailsEnabled();
    const objLabel = humanizeApiName(res.sObjectType || 'Record');

    modalBody.innerHTML = `
      <div class="merge-success-box">
        <h4>Duplicate Merge Completed</h4>
        <p><strong>Status:</strong> <span class="tag tag-secure">${escapeHtml(res.status || 'SUCCESS')}</span></p>
        <p><strong>Object:</strong> ${escapeHtml(objLabel)}</p>
        ${isLive ? `<p><strong>Org:</strong> ${escapeHtml(activeOrgName || '(unnamed)')} <code>${escapeHtml(res.orgId || activeOrgId || '')}</code> &middot; <strong>Environment:</strong> ${escapeHtml(res.orgEnvironment || orgEnvironmentLabel())}</p>` : ''}
        ${res.preMergeSnapshotId ? `<p><strong>Pre-merge snapshot:</strong> <code>${escapeHtml(res.preMergeSnapshotId)}</code></p>` : ''}
        <p><strong>Kept Record:</strong> ${renderViewInSalesforceLink(res.masterRecordId, 'View Kept Record in Salesforce')} ${showAdv ? `<code>${escapeHtml(res.masterRecordId)}</code>` : ''}</p>
        <p><strong>Fields Updated:</strong> ${res.consolidatedFieldsCount || 0}${(res.consolidatedFields && res.consolidatedFields.length > 0) ? ` (${res.consolidatedFields.join(', ')})` : ''}</p>
        <p><strong>Related Records Preserved:</strong> ${res.childRecordsReparentedCount || 0}</p>
        <p><strong>Remaining Duplicate Groups:</strong> ${res.duplicateClustersRemaining || 0}</p>
        ${showAdv ? `<p><strong>Transaction ID:</strong> <code class="tx-badge">${escapeHtml(res.transactionId || res.operationId)}</code></p>` : ''}

        <div style="margin-top:12px; padding-top:8px; border-top:1px solid #bbf7d0; font-size:11px; color:#15803d; line-height:1.4;">
          ${escapeHtml(res.simulationNotice || (res.source === 'LIVE' || res.source === 'SALESFORCE_LIVE' ? 'Merge completed in Salesforce. Merged duplicates were moved to the Recycle Bin.' : 'Merge completed in test sandbox. Audit trail recorded.'))}
        </div>

        <div style="margin-top:14px; display:flex; gap:8px;">
          <button id="viewTxDetailsBtn" class="btn btn-secondary btn-sm" type="button">
            View Audit Record
          </button>
        </div>
      </div>
    `;

    const viewTxBtn = modalBody.querySelector('#viewTxDetailsBtn');
    if (viewTxBtn) {
      viewTxBtn.addEventListener('click', () => {
        openTransactionDetails(res.transactionId || res.operationId);
      });
    }
  }

  // --- Wizard Navigation Buttons Event Listeners ---
  if (prevStepBtn) {
    prevStepBtn.addEventListener('click', () => {
      if (typeof currentMergeStep === 'number' && currentMergeStep > 1) {
        goToWizardStep(currentMergeStep - 1);
      }
    });
  }

  if (nextStepBtn) {
    nextStepBtn.addEventListener('click', async () => {
      const sObjectType = (currentMode === 'LIVE' && liveObjectSelectedValue && (liveObjectSelectedValue.value || liveObjectSelectedValue.textContent))
        ? (liveObjectSelectedValue.value || liveObjectSelectedValue.textContent)
        : (objectSelect ? objectSelect.value : 'Account');
      const isLive = (activeMergeProposal && (activeMergeProposal.source === 'SALESFORCE_LIVE' || activeMergeProposal.source === 'LIVE')) || currentMode === 'LIVE';
      const sourceParam = isLive ? '&source=LIVE' : '';

      if (currentMergeStep === 1) {
        if (!validateStep1Or2Selection()) return;
        goToWizardStep(2);
      } else if (currentMergeStep === 2) {
        if (!validateStep1Or2Selection()) return;
        try {
          nextStepBtn.disabled = true;
          nextStepBtn.textContent = 'Loading Field Comparison...';
          const step2ClusterId = (activeMergeProposal && activeMergeProposal.clusterId) ? String(activeMergeProposal.clusterId).trim() : '';
          if (!step2ClusterId) {
            throw new Error('Missing clusterId on active merge proposal. Please re-select the duplicate cluster.');
          }
          const step2Payload = {
            sObjectType,
            clusterId: step2ClusterId,
            masterRecordId: selectedMasterId,
            secondaryRecordIds: selectedSecondaryIds,
            survivorshipRules,
            userOverrides,
            source: isLive ? 'LIVE' : 'MOCK'
          };
          if (typeof activeScanJobId === 'string' && activeScanJobId) {
            step2Payload.scanId = activeScanJobId;
          }
          const updatedProposal = await sendApiRequest(`/api/resolution/merge-proposal?sObjectType=${encodeURIComponent(sObjectType)}&masterRecordId=${encodeURIComponent(selectedMasterId)}&clusterId=${encodeURIComponent(step2ClusterId)}${sourceParam}`, {
            method: 'POST',
            body: JSON.stringify(step2Payload)
          });
          const preservedRecords = activeMergeProposal.records || [];
          activeMergeProposal = updatedProposal;
          if (!Array.isArray(activeMergeProposal.records) || activeMergeProposal.records.length === 0) {
            activeMergeProposal.records = preservedRecords;
          }
          goToWizardStep(3);
        } catch (err) {
          alert('Error loading field values: ' + err.message);
        } finally {
          nextStepBtn.disabled = false;
        }
      } else if (currentMergeStep === 3) {
        try {
          nextStepBtn.disabled = true;
          nextStepBtn.textContent = 'Checking Related Records...';
          const step3ClusterId = (activeMergeProposal && activeMergeProposal.clusterId) ? String(activeMergeProposal.clusterId).trim() : '';
          if (!step3ClusterId) {
            throw new Error('Missing clusterId on active merge proposal. Please re-select the duplicate cluster.');
          }
          const step3Payload = {
            sObjectType,
            clusterId: step3ClusterId,
            masterRecordId: selectedMasterId,
            secondaryRecordIds: selectedSecondaryIds,
            survivorshipRules,
            userOverrides,
            source: isLive ? 'LIVE' : 'MOCK'
          };
          if (typeof activeScanJobId === 'string' && activeScanJobId) {
            step3Payload.scanId = activeScanJobId;
          }
          const updatedProposal = await sendApiRequest(`/api/resolution/merge-proposal?sObjectType=${encodeURIComponent(sObjectType)}&masterRecordId=${encodeURIComponent(selectedMasterId)}&clusterId=${encodeURIComponent(step3ClusterId)}${sourceParam}`, {
            method: 'POST',
            body: JSON.stringify(step3Payload)
          });
          const preservedRecords = activeMergeProposal.records || [];
          activeMergeProposal = updatedProposal;
          if (!Array.isArray(activeMergeProposal.records) || activeMergeProposal.records.length === 0) {
            activeMergeProposal.records = preservedRecords;
          }
          goToWizardStep(4);
        } catch (err) {
          alert('Error checking merge impact: ' + err.message);
        } finally {
          nextStepBtn.disabled = false;
        }
      } else if (currentMergeStep === 4) {
        try {
          nextStepBtn.disabled = true;
          nextStepBtn.textContent = 'Running Safety Check...';
          const valRes = await sendApiRequest(`/api/resolution/validate-proposal`, {
            method: 'POST',
            body: JSON.stringify({
              sObjectType,
              proposalId: activeMergeProposal.proposalId || activeMergeProposal.transactionId,
              transactionId: activeMergeProposal.transactionId,
              clusterId: activeMergeProposal.clusterId,
              masterRecordId: selectedMasterId,
              secondaryRecordIds: selectedSecondaryIds,
              expectedOriginalValues: expectedOriginalValues
            })
          });

          if (!valRes.valid) {
            alert('Safety Check Failed: ' + (valRes.error || valRes.status));
            return;
          }
          goToWizardStep(5);
        } catch (err) {
          alert('Safety Check Error: ' + err.message);
        } finally {
          nextStepBtn.disabled = false;
        }
      }
    });
  }

  // --- Execute Merge Event Listener ---
  if (executeMergeBtn) {
    executeMergeBtn.addEventListener('click', async () => {
      if (!activeMergeProposal || !selectedMasterId) return;

      const sObjectType = (currentMode === 'LIVE' && liveObjectSelectedValue && (liveObjectSelectedValue.value || liveObjectSelectedValue.textContent))
        ? (liveObjectSelectedValue.value || liveObjectSelectedValue.textContent)
        : (objectSelect ? objectSelect.value : 'Account');
      const isLive = (activeMergeProposal && (activeMergeProposal.source === 'SALESFORCE_LIVE' || activeMergeProposal.source === 'LIVE')) || currentMode === 'LIVE';
      const errorBanner = modalBody.querySelector('#mergeErrorBanner');
      if (errorBanner) errorBanner.classList.add('hidden');

      executeMergeBtn.disabled = true;
      executeMergeBtn.textContent = isLive ? 'Merging in Salesforce...' : 'Applying Merge...';

      const propId = activeMergeProposal.proposalId || activeMergeProposal.transactionId;
      if (propId && !isDevTestingMode) {
        try {
          await sendApiRequest(`/api/proposals/${encodeURIComponent(propId)}/approve`, {
            method: 'POST',
            body: JSON.stringify({
              approvedBy: 'CurrentExtensionUser',
              approvalNotes: 'Approved via Guided Merge Stage 5 Confirmation',
              userNotes: 'Approved via Guided Merge Stage 5 Confirmation'
            })
          });
        } catch (apprErr) {
          const msg = 'Merge Approval Failed: ' + (apprErr && apprErr.message ? apprErr.message : String(apprErr));
          if (errorBanner) {
            errorBanner.textContent = msg;
            errorBanner.classList.remove('hidden');
          } else {
            alert(msg);
          }
          executeMergeBtn.disabled = false;
          executeMergeBtn.textContent = isLive ? 'Confirm & Merge in Salesforce' : 'Confirm & Merge';
          return;
        }
      }

      // Q-2: Production live merges require the operator to type CONFIRM.
      let typedProductionConfirmation = null;
      if (isLive && isProductionEnvironment()) {
        const typedInput = modalBody.querySelector('#mergeProductionConfirmInput');
        const typedValue = typedInput ? typedInput.value.trim() : '';
        if (typedValue !== 'CONFIRM') {
          const accepted = await productionConfirmationModal({
            title: 'Confirm PRODUCTION Merge',
            message: `About to merge ${selectedSecondaryIds.length} duplicate record(s) into ${selectedMasterId} in PRODUCTION.`,
            confirmLabel: 'Execute Live Merge',
            requiresTypedConfirmation: true,
          });
          if (!accepted || accepted !== 'CONFIRM') {
            executeMergeBtn.disabled = false;
            return;
          }
          typedProductionConfirmation = 'CONFIRM';
        } else {
          typedProductionConfirmation = typedValue;
        }
      }

      try {
        const queryParams = `?sObjectType=${encodeURIComponent(sObjectType)}${isLive ? '&source=LIVE' : ''}`;
        const res = await sendApiRequest(`/api/resolution/execute-merge${queryParams}`, {
          method: 'POST',
          body: JSON.stringify({
            proposalId: propId,
            transactionId: activeMergeProposal.transactionId || propId,
            sObjectType: sObjectType,
            clusterId: activeMergeProposal.clusterId,
            scanId: activeMergeProposal.scanId || (typeof activeScanJobId === 'string' && activeScanJobId ? activeScanJobId : undefined),
            masterRecordId: selectedMasterId,
            secondaryRecordIds: selectedSecondaryIds,
            survivorshipRules: survivorshipRules,
            userOverrides: userOverrides,
            expectedOriginalValues: expectedOriginalValues,
            previewValues: activeMergeProposal.previewValues || null,
            records: activeMergeProposal.records || null,
            confirmProduction: typedProductionConfirmation,
            userConfirmed: true,
            source: isLive ? 'LIVE' : 'MOCK'
          })
        });

        lastExecutedResult = res;
        goToWizardStep('result');

        if (dupClustersVal) dupClustersVal.textContent = res.duplicateClustersRemaining || 0;
        if (dupTabCount) dupTabCount.textContent = res.duplicateClustersRemaining || 0;
        if (duplicateComparisonWorkspace) duplicateComparisonWorkspace.classList.add('hidden');
        if (isLive && typeof fetchLiveRecords === 'function') {
          fetchLiveRecords('CURRENT');
        } else {
          await loadDuplicates(sObjectType);
        }
        loadMergeTransactions();
        loadAuditLogs();
        loadDashboardData();
        if (typeof loadProposalsSummary === 'function') loadProposalsSummary();

      } catch (err) {
        // Background errors carry the backend JSON payload when present (status/code/partial info).
        const detail = (err && (err.payload || err.data)) || null;
        let msg = 'Merge Failed: ' + err.message;
        if (detail && detail.status === 'PARTIAL') {
          msg = `PARTIAL MERGE: ${(detail.mergedRecordIds || []).length} record(s) were already merged; `
              + `${(detail.remainingRecordIds || []).length} remain`
              + `${detail.roundsCompleted ? ` (${detail.roundsCompleted} round(s) committed)` : ''}. `
              + `Transaction ${detail.transactionId || ''}. `
              + `Unmerged: ${(detail.remainingRecordIds || []).join(', ') || 'none'}. `
              + (detail.error || '');
        } else if (detail && detail.code === 'STALE_RECORD') {
          msg = 'STALE RECORD: ' + (detail.error || 'Records changed since the scan. Re-scan and re-approve.')
              + ` Stale record(s): ${(detail.staleRecordIds || []).join(', ') || 'n/a'}.`;
        } else if (detail && detail.code === 'CASCADE_DELETE_BLOCKED') {
          const impacts = (detail.childImpacts || [])
            .map(c => `${c.childSObjectType} (${c.impactedCount})`).join(', ');
          msg = `MERGE BLOCKED: deleting the duplicates would cascade-delete related records: ${impacts || 'unknown'}.`;
        }
        if (errorBanner) {
          errorBanner.textContent = msg;
          errorBanner.classList.remove('hidden');
        } else {
          alert(msg);
        }
        executeMergeBtn.disabled = false;
        executeMergeBtn.textContent = mergeExecuteButtonLabel(isLive);
      }
    });
  }

  // =========================================================================
  // Phase 2E: Merge History Dashboard, Analytics & Audit Reporting
  // =========================================================================
  let currentAuditPage = 1;
  let currentAuditPageSize = 10;
  let totalAuditPages = 1;
  let totalAuditCount = 0;
  let activeAuditDetailTx = null;
  let auditSearchDebounceTimer = null;

  async function downloadCsvExport(type, transactionId = null) {
    try {
      let endpoint = `/api/audit/export?type=${encodeURIComponent(type)}`;
      if (transactionId) {
        endpoint += `&transactionId=${encodeURIComponent(transactionId)}`;
      } else {
        const search = txSearchInput ? txSearchInput.value.trim() : '';
        const sObjectType = txObjectFilter ? txObjectFilter.value : '';
        const status = txStatusFilter ? txStatusFilter.value : '';
        const startDate = txStartDate ? txStartDate.value : '';
        const endDate = txEndDate ? txEndDate.value : '';
        const sortVal = txSortSelect ? txSortSelect.value : 'date_desc';

        if (search) endpoint += `&search=${encodeURIComponent(search)}`;
        if (sObjectType) endpoint += `&sObjectType=${encodeURIComponent(sObjectType)}`;
        if (status) endpoint += `&status=${encodeURIComponent(status)}`;
        if (startDate) endpoint += `&startDate=${encodeURIComponent(startDate)}`;
        if (endDate) endpoint += `&endDate=${encodeURIComponent(endDate)}`;
        if (sortVal) {
          if (sortVal === 'date_asc') {
            endpoint += `&sortBy=date&sortDirection=asc`;
          } else if (sortVal === 'duration_desc') {
            endpoint += `&sortBy=duration&sortDirection=desc`;
          } else if (sortVal === 'status') {
            endpoint += `&sortBy=status&sortDirection=asc`;
          } else {
            endpoint += `&sortBy=date&sortDirection=desc`;
          }
        }
      }

      const res = await sendApiRequest(endpoint);
      let csvContent = '';
      if (res && res.isText) {
        csvContent = res.data;
      } else if (typeof res === 'string') {
        csvContent = res;
      } else if (res && res.csvData) {
        csvContent = res.csvData;
      } else if (res && res.error) {
        alert('CSV Export failed: ' + res.error);
        return;
      } else {
        csvContent = String(res);
      }

      const timestamp = new Date().toISOString().slice(0, 10);
      const filename = `${type}-audit-export-${timestamp}.csv`;
      const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.setAttribute('href', url);
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
    } catch (err) {
      alert('Failed to export CSV: ' + err.message);
    }
  }

  function renderDailyVolumeChart(byDate) {
    if (!dailyVolumeChartContainer) return;
    const entries = Object.entries(byDate || {});
    if (entries.length === 0) {
      dailyVolumeChartContainer.innerHTML = '<div class="chart-empty-state">No transaction volume</div>';
      return;
    }
    entries.sort((a, b) => a[0].localeCompare(b[0]));
    const maxVal = Math.max(...entries.map(e => e[1]), 1);
    const chartHeight = 44;
    const chartWidth = 240;
    const barWidth = Math.min(22, Math.max(10, Math.floor((chartWidth - (entries.length * 4)) / entries.length)));
    const gap = 8;
    const totalBarsWidth = entries.length * (barWidth + gap);
    const startX = Math.max(10, (chartWidth - totalBarsWidth) / 2);

    const bars = entries.map(([dateStr, count], idx) => {
      const barHeight = Math.max(4, Math.round((count / maxVal) * (chartHeight - 12)));
      const x = startX + idx * (barWidth + gap);
      const y = chartHeight - barHeight;
      const shortDate = dateStr.length >= 10 ? dateStr.slice(5) : dateStr;
      return `
        <g class="chart-bar-group">
          <title>${escapeHtml(dateStr)}: ${count} transactions</title>
          <rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}" rx="2" fill="#0284c7" opacity="0.85" />
          <text x="${x + barWidth / 2}" y="${Math.max(8, y - 2)}" text-anchor="middle" font-size="8" fill="#475569" font-weight="bold">${count}</text>
          <text x="${x + barWidth / 2}" y="${chartHeight + 11}" text-anchor="middle" font-size="7" fill="#94a3b8">${escapeHtml(shortDate)}</text>
        </g>
      `;
    }).join('');

    dailyVolumeChartContainer.innerHTML = `
      <svg width="100%" height="100%" viewBox="0 0 ${chartWidth} ${chartHeight + 14}" preserveAspectRatio="xMidYMid meet">
        ${bars}
      </svg>
    `;
  }

  function renderObjectDistribution(byObject) {
    if (!objectDistributionContainer) return;
    const entries = Object.entries(byObject || {});
    if (entries.length === 0) {
      objectDistributionContainer.innerHTML = '<span class="chart-empty-state">No object data</span>';
      return;
    }
    objectDistributionContainer.innerHTML = entries.map(([objName, count]) => `
      <span class="object-badge" title="${escapeHtml(objName)}: ${count} transactions">
        <strong>${escapeHtml(objName)}</strong>
        <span class="object-badge-count">${count}</span>
      </span>
    `).join('');
  }

  function updateDashboardKPIsAndAnalytics(summary) {
    if (!summary) return;
    if (kpiTotalTx) kpiTotalTx.textContent = summary.totalTransactions || 0;
    if (kpiSuccessTx) kpiSuccessTx.textContent = summary.successfulMerges || 0;
    if (kpiFailedTx) kpiFailedTx.textContent = summary.failedTransactions || 0;
    if (kpiPartialTx) kpiPartialTx.textContent = summary.partiallyCompleted || 0;
    if (kpiRecordsProcessed) kpiRecordsProcessed.textContent = summary.totalRecordsProcessed || 0;
    if (kpiSuccessRate) kpiSuccessRate.textContent = `${(summary.successRate || 0.0).toFixed(1)}%`;
    if (mergeTxTotalBadge) mergeTxTotalBadge.textContent = summary.totalTransactions || 0;

    const totalCompleted = (summary.successfulMerges || 0) + (summary.partiallyCompleted || 0) + (summary.failedTransactions || 0);
    const successPct = totalCompleted > 0 ? ((summary.successfulMerges || 0) / totalCompleted) * 100 : 0;
    const partialPct = totalCompleted > 0 ? ((summary.partiallyCompleted || 0) / totalCompleted) * 100 : 0;
    const failedPct = totalCompleted > 0 ? ((summary.failedTransactions || 0) / totalCompleted) * 100 : 0;

    if (meterSegSuccess) meterSegSuccess.style.width = `${successPct}%`;
    if (meterSegPartial) meterSegPartial.style.width = `${partialPct}%`;
    if (meterSegFailed) meterSegFailed.style.width = `${failedPct}%`;

    if (meterLegendSuccess) meterLegendSuccess.textContent = summary.successfulMerges || 0;
    if (meterLegendPartial) meterLegendPartial.textContent = summary.partiallyCompleted || 0;
    if (meterLegendFailed) meterLegendFailed.textContent = summary.failedTransactions || 0;

    renderDailyVolumeChart(summary.byDate);
    renderObjectDistribution(summary.byObject);
  }

  async function loadMergeTransactions(page = 1) {
    if (!mergeTransactionsContainer) return;
    try {
      currentAuditPage = page;
      const pageSize = txPageSizeSelect ? parseInt(txPageSizeSelect.value, 10) : currentAuditPageSize;
      currentAuditPageSize = pageSize;

      const search = txSearchInput ? txSearchInput.value.trim() : '';
      const sObjectType = txObjectFilter ? txObjectFilter.value : '';
      const status = txStatusFilter ? txStatusFilter.value : '';
      const syncStatus = txSyncFilter ? txSyncFilter.value : '';
      const startDate = txStartDate ? txStartDate.value : '';
      const endDate = txEndDate ? txEndDate.value : '';
      const sortVal = txSortSelect ? txSortSelect.value : 'date_desc';

      let query = `/api/audit/transactions?page=${page}&pageSize=${pageSize}`;
      if (search) query += `&search=${encodeURIComponent(search)}`;
      if (sObjectType) query += `&sObjectType=${encodeURIComponent(sObjectType)}`;
      if (status) query += `&status=${encodeURIComponent(status)}`;
      if (syncStatus) query += `&syncStatus=${encodeURIComponent(syncStatus)}`;
      if (startDate) query += `&startDate=${encodeURIComponent(startDate)}`;
      if (endDate) query += `&endDate=${encodeURIComponent(endDate)}`;

      if (sortVal === 'date_asc') {
        query += `&sortBy=date&sortDirection=asc`;
      } else if (sortVal === 'duration_desc') {
        query += `&sortBy=duration&sortDirection=desc`;
      } else if (sortVal === 'status') {
        query += `&sortBy=status&sortDirection=asc`;
      } else {
        query += `&sortBy=date&sortDirection=desc`;
      }

      const data = await sendApiRequest(query);
      if (data && !Array.isArray(data) && data.summary) {
        updateDashboardKPIsAndAnalytics(data.summary);
      }

      const txs = Array.isArray(data) ? data : ((data && Array.isArray(data.transactions)) ? data.transactions : []);
      totalAuditPages = (data && !Array.isArray(data) && data.totalPages) ? data.totalPages : 1;
      totalAuditCount = Array.isArray(data) ? data.length : (data ? (data.totalElements ?? data.totalCount ?? txs.length) : 0);

      // Update Pagination Bar
      if (txPaginationBar) {
        if (totalAuditCount > 0) {
          txPaginationBar.classList.remove('hidden');
          if (txPageIndicator) {
            txPageIndicator.textContent = `Page ${data.page || page} of ${totalAuditPages} (${totalAuditCount} total)`;
          }
          if (txPrevPageBtn) txPrevPageBtn.disabled = (data.page || page) <= 1;
          if (txNextPageBtn) txNextPageBtn.disabled = (data.page || page) >= totalAuditPages;
        } else {
          txPaginationBar.classList.add('hidden');
        }
      }

      if (txs.length === 0) {
        mergeTransactionsContainer.innerHTML = '<div class="empty-state">No merge transactions match your filter criteria.</div>';
        return;
      }

      mergeTransactionsContainer.innerHTML = `
        <table class="tx-table">
          <thead>
            <tr>
              <th>Transaction ID</th>
              <th>Status</th>
              <th>SF Sync</th>
              <th>Object</th>
              <th>Master Record</th>
              <th>Duplicates</th>
              <th>User</th>
              <th>Timestamp</th>
              <th>Duration</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            ${txs.map(tx => {
              const statusClass = tx.status === 'SUCCESS' ? 'tag-secure' : (tx.status === 'FAILED' ? 'tag-env' : (tx.status === 'PARTIAL' ? 'tag-token' : 'tag-neutral'));
              const syncSt = tx.salesforceSyncStatus || 'PENDING';
              let syncTagClass = 'tag-neutral';
              if (syncSt === 'SYNCED') syncTagClass = 'tag-secure';
              else if (syncSt === 'FAILED') syncTagClass = 'tag-env';
              else if (syncSt === 'PENDING_RETRY') syncTagClass = 'tag-token';

              const sObj = tx.sObjectType || tx.sobjectType || 'Unknown';
              const masterName = tx.masterRecordName || tx.masterRecordId || 'N/A';
              const dupCount = (tx.duplicateRecordIds || tx.secondaryRecordIds || []).length;
              const duration = (tx.durationMs !== undefined && tx.durationMs !== null) ? `${tx.durationMs} ms` : '—';
              const timeDisplay = tx.completedAt || tx.startedAt || tx.createdAt;
              const formattedTime = timeDisplay ? new Date(timeDisplay).toLocaleString() : 'N/A';
              const sfRecordAttr = tx.salesforceRecordId ? `title="Salesforce ID: ${escapeHtml(tx.salesforceRecordId)}"` : '';

              return `
                <tr>
                  <td><code class="tx-badge">${escapeHtml(tx.transactionId)}</code></td>
                  <td><span class="tag ${statusClass}">${escapeHtml(tx.status)}</span></td>
                  <td><span class="tag ${syncTagClass}" ${sfRecordAttr}>${escapeHtml(syncSt)}</span></td>
                  <td><strong>${escapeHtml(sObj)}</strong></td>
                  <td title="${escapeHtml(masterName)}">
                    <div>${escapeHtml(masterName)}</div>
                    ${tx.masterRecordId ? renderViewInSalesforceLink(tx.masterRecordId, 'View in Salesforce') : ''}
                  </td>
                  <td>${dupCount} record(s)</td>
                  <td>${escapeHtml(tx.executedBy || 'SYSTEM')}</td>
                  <td style="font-size:10px; color:#64748b;">${formattedTime}</td>
                  <td>${duration}</td>
                  <td>
                    <button class="btn btn-secondary btn-sm view-tx-detail-btn" data-tx-id="${escapeHtml(tx.transactionId)}">
                      View Details
                    </button>
                  </td>
                </tr>
              `;
            }).join('')}
          </tbody>
        </table>
      `;

      mergeTransactionsContainer.querySelectorAll('.view-tx-detail-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          openTransactionDetails(btn.dataset.txId);
        });
      });

    } catch (err) {
      mergeTransactionsContainer.innerHTML = `<div class="pairing-feedback error">Failed to load merge transactions: ${escapeHtml(err.message)}</div>`;
    }
  }

  async function openTransactionDetails(txId) {
    if (!txDetailModal || !txDetailBody) return;
    try {
      const tx = await sendApiRequest(`/api/audit/transactions/${encodeURIComponent(txId)}`);
      activeAuditDetailTx = tx;
      if (txDetailTitle) txDetailTitle.textContent = `Transaction Inspector: ${tx.transactionId}`;

      const statusClass = tx.status === 'SUCCESS' ? 'tag-secure' : (tx.status === 'FAILED' ? 'tag-env' : (tx.status === 'PARTIAL' ? 'tag-token' : 'tag-neutral'));
      const syncStatus = tx.salesforceSyncStatus || 'PENDING';
      let syncTagClass = 'tag-neutral';
      if (syncStatus === 'SYNCED') syncTagClass = 'tag-secure';
      else if (syncStatus === 'FAILED') syncTagClass = 'tag-env';
      else if (syncStatus === 'PENDING_RETRY') syncTagClass = 'tag-token';

      const sObj = tx.sObjectType || tx.sobjectType || 'Unknown';
      const dups = tx.duplicateRecordNames && tx.duplicateRecordNames.length > 0
        ? tx.duplicateRecordNames.join(', ')
        : (tx.duplicateRecordIds || tx.secondaryRecordIds || []).join(', ');

      txDetailBody.innerHTML = `
        <!-- Modal Subnav Tabs -->
        <div class="modal-nav-tabs">
          <button class="modal-tab-btn active" data-modal-tab="tabOverview">1. Overview</button>
          <button class="modal-tab-btn" data-modal-tab="tabFields">2. Field Survivorship (${(tx.fieldChanges || []).length})</button>
          <button class="modal-tab-btn" data-modal-tab="tabRelated">3. Related Impact (${(tx.relatedRecordImpacts || []).length})</button>
          <button class="modal-tab-btn" data-modal-tab="tabErrors">4. Diagnostics ${tx.errorDetails ? '(!)' : ''}</button>
        </div>

        <!-- Tab 1: Overview -->
        <div id="tabOverview" class="modal-tab-pane">
          <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:10px; font-size:11px;">
            <div style="display:grid; grid-template-columns: 1fr 1fr; gap:10px;">
              <div>
                <strong>Transaction ID:</strong> <code class="tx-badge">${escapeHtml(tx.transactionId)}</code><br>
                <strong>Status:</strong> <span class="tag ${statusClass}">${escapeHtml(tx.status)}</span><br>
                <strong>Target Object:</strong> ${escapeHtml(sObj)}<br>
                <strong>Master Record ID:</strong> <code>${escapeHtml(tx.masterRecordId || 'N/A')}</code><br>
                <strong>Master Record Name:</strong> <strong>${escapeHtml(tx.masterRecordName || 'N/A')}</strong><br>
                <strong>Duplicate Records:</strong> ${escapeHtml(dups || 'None')}
              </div>
              <div>
                <strong>Initiated By:</strong> ${escapeHtml(tx.executedBy || 'SYSTEM')}<br>
                <strong>Source Mode:</strong> <span class="tag tag-token">${escapeHtml(tx.source || 'MOCK')}</span><br>
                <strong>Created At:</strong> ${tx.createdAt ? new Date(tx.createdAt).toLocaleString() : 'N/A'}<br>
                <strong>Started At:</strong> ${tx.startedAt ? new Date(tx.startedAt).toLocaleString() : 'N/A'}<br>
                <strong>Completed At:</strong> ${tx.completedAt ? new Date(tx.completedAt).toLocaleString() : 'N/A'}<br>
                <strong>Execution Duration:</strong> ${tx.durationMs !== undefined ? tx.durationMs + ' ms' : 'N/A'}<br>
                <strong>Operations:</strong> ${tx.successfulOperations || 0} succeeded, ${tx.failedOperations || 0} failed
              </div>
            </div>
            <div style="margin-top:10px; padding-top:8px; border-top:1px solid #e2e8f0;">
              <strong>Summary:</strong> ${escapeHtml(tx.summary || 'No execution summary available.')}
            </div>

            <!-- Phase 2F: Salesforce Audit Cloud Persistence -->
            <div style="margin-top:10px; padding:10px; background:#eff6ff; border:1px solid #bfdbfe; border-radius:6px;">
              <div style="font-weight:600; color:#1e40af; margin-bottom:6px; display:flex; justify-content:space-between; align-items:center;">
                <span>Salesforce Audit Cloud Persistence (Apex REST)</span>
                <span class="tag ${syncTagClass}">${escapeHtml(syncStatus)}</span>
              </div>
              <div style="display:grid; grid-template-columns: 1fr 1fr; gap:6px; font-size:11px;">
                <div>
                  <strong>Local Primary Store:</strong> <span style="color:#047857; font-weight:600;">LOCALLY PERSISTED</span><br>
                  <strong>Salesforce Record ID:</strong> <code>${escapeHtml(tx.salesforceRecordId || 'Not yet synchronized')}</code><br>
                  <strong>Retry Attempts:</strong> ${tx.syncRetryCount || 0} / 5
                </div>
                <div>
                  <strong>Last Sync Attempt:</strong> ${tx.lastSyncAttemptAt ? new Date(tx.lastSyncAttemptAt).toLocaleString() : 'No sync attempted yet'}<br>
                  <strong>Apex Service:</strong> <code>/services/apexrest/dqm/v1/audit</code><br>
                  <strong>Sync Error:</strong> <span style="color:#b91c1c;">${escapeHtml(tx.syncErrorMessage || 'None')}</span>
                </div>
              </div>
              <div style="font-size:10px; color:#64748b; margin-top:6px;">
                <em>Audit sync resubmits audit metadata only. Live Salesforce merge and cleanup remain disabled.</em>
              </div>
            </div>
          </div>
        </div>

        <!-- Tab 2: Field-Level Audit -->
        <div id="tabFields" class="modal-tab-pane hidden">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
            <strong style="font-size:11px; color:#334155;">Field Survivorship Strategy & Value Audits:</strong>
            <button class="btn btn-outline-primary btn-sm" id="inlineExportFieldsBtn">Export Fields (CSV)</button>
          </div>
          <div class="table-container" style="max-height:260px; overflow-y:auto;">
            <table class="field-diff-table">
              <thead>
                <tr>
                  <th>Field API Name</th>
                  <th>Original Value</th>
                  <th>Surviving Value</th>
                  <th>Survivorship Strategy</th>
                  <th>Applied Source</th>
                </tr>
              </thead>
              <tbody>
                ${(tx.fieldChanges && tx.fieldChanges.length > 0) ? tx.fieldChanges.map(fc => `
                  <tr>
                    <td><strong>${escapeHtml(fc.fieldName)}</strong></td>
                    <td><span class="val-old">${escapeHtml(fc.originalValue || fc.oldValue || '— (empty)')}</span></td>
                    <td><span class="val-new">${escapeHtml(fc.newValue || '—')}</span></td>
                    <td><span class="tag tag-token">${escapeHtml(fc.strategy || fc.survivorshipStrategy || 'N/A')}</span></td>
                    <td>${escapeHtml(fc.sourceRecordId || fc.appliedBy || 'MASTER')}</td>
                  </tr>
                `).join('') : `
                  <tr><td colspan="5" style="text-align:center; color:#94a3b8; font-size:11px; padding:12px;">No field modifications recorded for this transaction.</td></tr>
                `}
              </tbody>
            </table>
          </div>
        </div>

        <!-- Tab 3: Related Records Reparenting Impact -->
        <div id="tabRelated" class="modal-tab-pane hidden">
          <div class="simulated-callout">
            <strong>In-Memory Preview:</strong> Child record reparenting details reflect analyzed related relationships.
          </div>
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
            <strong style="font-size:11px; color:#334155;">Related Child Records (${(tx.relatedRecordImpacts || []).length}):</strong>
            <button class="btn btn-outline-primary btn-sm" id="inlineExportRelatedBtn">Export Related (CSV)</button>
          </div>
          <div class="table-container" style="max-height:240px; overflow-y:auto;">
            <table class="impact-table">
              <thead>
                <tr>
                  <th>Child Record ID</th>
                  <th>Child Name</th>
                  <th>Object API Name</th>
                  <th>Original Parent ID</th>
                  <th>New Parent ID</th>
                  <th>Reparenting Status</th>
                </tr>
              </thead>
              <tbody>
                ${(tx.relatedRecordImpacts && tx.relatedRecordImpacts.length > 0) ? tx.relatedRecordImpacts.map(imp => `
                  <tr>
                    <td><code>${escapeHtml(imp.childRecordId || imp.recordId || 'N/A')}</code></td>
                    <td>${escapeHtml(imp.childRecordName || '—')}</td>
                    <td><strong>${escapeHtml(imp.relatedObjectApiName || imp.childSObjectType || 'Related')}</strong></td>
                    <td><code>${escapeHtml(imp.originalParentId || 'N/A')}</code></td>
                    <td><code>${escapeHtml(imp.newParentId || 'N/A')}</code></td>
                    <td><span class="impact-badge-reparented">${escapeHtml(imp.status || imp.actionTaken || 'REPARENTED')}</span></td>
                  </tr>
                `).join('') : `
                  <tr><td colspan="6" style="text-align:center; color:#94a3b8; font-size:11px; padding:12px;">No related child records reparented.</td></tr>
                `}
              </tbody>
            </table>
          </div>
        </div>

        <!-- Tab 4: Error Diagnostics -->
        <div id="tabErrors" class="modal-tab-pane hidden">
          ${tx.errorDetails ? `
            <div style="padding:10px; background:#fef2f2; border:1px solid #fecaca; border-radius:6px; color:#b91c1c; font-size:12px; margin-bottom:8px;">
              <strong>Error Details:</strong>
              <div style="margin-top:4px; font-family:monospace; font-size:11px; white-space:pre-wrap;">${escapeHtml(tx.errorDetails)}</div>
            </div>
            <div style="font-size:11px; color:#64748b;">
              <strong>Remediation Steps:</strong>
              <ul style="margin:4px 0 0 16px; padding:0;">
                <li>Verify database / backend file write permissions.</li>
                <li>Check master and duplicate record IDs exist in target environment.</li>
                <li>Ensure fields are accessible and writable under current user permissions.</li>
              </ul>
            </div>
          ` : `
            <div style="text-align:center; padding:20px; color:#10b981; font-size:12px;">
              &#10004; <strong>No errors detected.</strong> Transaction completed successfully.
            </div>
          `}
        </div>
      `;

      txDetailBody.querySelectorAll('.modal-tab-btn').forEach(tabBtn => {
        tabBtn.addEventListener('click', () => {
          txDetailBody.querySelectorAll('.modal-tab-btn').forEach(b => b.classList.remove('active'));
          txDetailBody.querySelectorAll('.modal-tab-pane').forEach(p => p.classList.add('hidden'));
          tabBtn.classList.add('active');
          const targetPane = txDetailBody.querySelector(`#${tabBtn.dataset.modalTab}`);
          if (targetPane) targetPane.classList.remove('hidden');
        });
      });

      const inlineFieldsBtn = txDetailBody.querySelector('#inlineExportFieldsBtn');
      if (inlineFieldsBtn) {
        inlineFieldsBtn.addEventListener('click', () => downloadCsvExport('fields', tx.transactionId));
      }
      const inlineRelatedBtn = txDetailBody.querySelector('#inlineExportRelatedBtn');
      if (inlineRelatedBtn) {
        inlineRelatedBtn.addEventListener('click', () => downloadCsvExport('related', tx.transactionId));
      }

      // Phase 2F: Manual Retry Salesforce Sync Handler
      if (modalRetrySyncBtn) {
        if (syncStatus !== 'SYNCED') {
          modalRetrySyncBtn.classList.remove('hidden');
          modalRetrySyncBtn.disabled = false;
          modalRetrySyncBtn.innerHTML = '&#8635; Retry Salesforce Sync';
          modalRetrySyncBtn.onclick = async () => {
            try {
              modalRetrySyncBtn.disabled = true;
              modalRetrySyncBtn.innerHTML = 'Submitting to Salesforce...';
              const syncRes = await sendApiRequest(`/api/audit/sync/${encodeURIComponent(tx.transactionId)}`, { method: 'POST' });
              if (syncRes.success) {
                alert(`Audit successfully synchronized with Salesforce!\nSalesforce Record ID: ${syncRes.salesforceRecordId || 'Created'}`);
              } else {
                alert(`Salesforce Sync: ${syncRes.message || syncRes.errorMessage || 'Failed'}`);
              }
              await openTransactionDetails(tx.transactionId);
              await loadMergeTransactions(currentAuditPage);
            } catch (syncErr) {
              alert('Sync attempt failed: ' + syncErr.message);
              modalRetrySyncBtn.disabled = false;
              modalRetrySyncBtn.innerHTML = '&#8635; Retry Salesforce Sync';
            }
          };
        } else {
          modalRetrySyncBtn.classList.add('hidden');
        }
      }

      txDetailModal.classList.remove('hidden');
    } catch (err) {
      alert('Error loading transaction details: ' + err.message);
    }
  }

  // Phase 2E Event Listeners Setup
  if (analyticsToggleBtn && analyticsBody && analyticsToggleIcon) {
    analyticsToggleBtn.addEventListener('click', () => {
      const isCollapsed = analyticsBody.classList.toggle('collapsed');
      analyticsToggleIcon.innerHTML = isCollapsed ? '&#9656;' : '&#9662;';
    });
  }

  if (txSearchInput) {
    txSearchInput.addEventListener('input', () => {
      if (auditSearchDebounceTimer) clearTimeout(auditSearchDebounceTimer);
      auditSearchDebounceTimer = setTimeout(() => {
        loadMergeTransactions(1);
      }, 300);
    });
  }

  [txObjectFilter, txStatusFilter, txSyncFilter, txStartDate, txEndDate, txSortSelect, txPageSizeSelect].forEach(el => {
    if (el) {
      el.addEventListener('change', () => loadMergeTransactions(1));
    }
  });

  if (txRefreshBtn) {
    txRefreshBtn.addEventListener('click', () => loadMergeTransactions(currentAuditPage));
  }

  if (txClearFiltersBtn) {
    txClearFiltersBtn.addEventListener('click', () => {
      if (txSearchInput) txSearchInput.value = '';
      if (txObjectFilter) txObjectFilter.value = '';
      if (txStatusFilter) txStatusFilter.value = '';
      if (txSyncFilter) txSyncFilter.value = '';
      if (txStartDate) txStartDate.value = '';
      if (txEndDate) txEndDate.value = '';
      if (txSortSelect) txSortSelect.value = 'date_desc';
      if (txPageSizeSelect) txPageSizeSelect.value = '10';
      loadMergeTransactions(1);
    });
  }

  if (txPrevPageBtn) {
    txPrevPageBtn.addEventListener('click', () => {
      if (currentAuditPage > 1) {
        loadMergeTransactions(currentAuditPage - 1);
      }
    });
  }

  if (txNextPageBtn) {
    txNextPageBtn.addEventListener('click', () => {
      if (currentAuditPage < totalAuditPages) {
        loadMergeTransactions(currentAuditPage + 1);
      }
    });
  }

  if (exportHistoryCsvBtn) {
    exportHistoryCsvBtn.addEventListener('click', () => downloadCsvExport('transactions'));
  }

  if (exportFieldAuditCsvBtn) {
    exportFieldAuditCsvBtn.addEventListener('click', () => downloadCsvExport('fields'));
  }

  if (exportRelatedRecordsCsvBtn) {
    exportRelatedRecordsCsvBtn.addEventListener('click', () => downloadCsvExport('related'));
  }

  if (modalExportFieldAuditBtn) {
    modalExportFieldAuditBtn.addEventListener('click', () => {
      if (activeAuditDetailTx) {
        downloadCsvExport('fields', activeAuditDetailTx.transactionId);
      } else {
        downloadCsvExport('fields');
      }
    });
  }

  if (modalExportRelatedBtn) {
    modalExportRelatedBtn.addEventListener('click', () => {
      if (activeAuditDetailTx) {
        downloadCsvExport('related', activeAuditDetailTx.transactionId);
      } else {
        downloadCsvExport('related');
      }
    });
  }

  // 4. Load Quality Issues & Before/After Diffs
  async function loadQualityPreviews(sObjectType, defaultRegion, enforceExplicit) {
    const previews = await sendApiRequest(`/api/quality-issues/${sObjectType}/previews?defaultRegion=${defaultRegion}&enforceExplicitCountryCode=${enforceExplicit}`);
    diffTableContainer.innerHTML = '';

    // Q-1/Q-2: advisory findings (ambiguous region, extension, multi-number, invalid email, missing
    // mandatory field) carry reviewOnly / cleanupEligible=false and a null proposal. They are shown
    // for information but can NEVER be selected, approved or written to Salesforce.
    const isCleanupEligible = (p) => !!p && p.cleanupEligible !== false && !p.reviewOnly
      && p.proposedValue !== null && p.proposedValue !== undefined && String(p.proposedValue) !== '';
    currentPreviews = (Array.isArray(previews) ? previews : [])
      .filter(isCleanupEligible)
      .map(p => ({ ...p, approved: false }));

    if (!currentPreviews || currentPreviews.length === 0) {
      diffTableContainer.innerHTML = '<div class="empty-state">No quality cleanups proposed.</div>';
      applyCleanupsBtn.disabled = true;
      return;
    }

    const table = document.createElement('table');
    table.className = 'diff-table';
    table.innerHTML = `
      <thead>
        <tr>
          <th width="30">Approve</th>
          <th>Record Name</th>
          <th>Field</th>
          <th>Current Value</th>
          <th>Proposed Value</th>
          <th>Rule / Suggestion</th>
        </tr>
      </thead>
      <tbody>
        ${currentPreviews.map((p, idx) => `
          <tr>
            <td style="text-align:center;">
              <input type="checkbox" class="diff-check" data-idx="${idx}">
            </td>
            <td><strong>${escapeHtml(p.recordName || '')}</strong></td>
            <td><code>${escapeHtml(p.fieldName)}</code></td>
            <td><span class="val-old">${escapeHtml(p.currentValue || 'EMPTY')}</span></td>
            <td><span class="val-new">${escapeHtml(p.proposedValue)}</span></td>
            <td><span class="tag ${p.severity === 'WARNING' ? 'tag-env' : 'tag-token'}">${p.ruleApplied}</span></td>
          </tr>
        `).join('')}
      </tbody>
    `;

    diffTableContainer.appendChild(table);

    // Checkbox synchronization
    const checks = diffTableContainer.querySelectorAll('.diff-check');
    checks.forEach(chk => {
      chk.addEventListener('change', (e) => {
        const idx = parseInt(e.target.dataset.idx, 10);
        currentPreviews[idx].approved = e.target.checked;
        updateApplyButtonState();
      });
    });

    selectAllDiffs.checked = false;
    updateApplyButtonState();
  }

  selectAllDiffs.addEventListener('change', (e) => {
    const isChecked = e.target.checked;
    const checks = diffTableContainer.querySelectorAll('.diff-check');
    checks.forEach(chk => {
      chk.checked = isChecked;
      const idx = parseInt(chk.dataset.idx, 10);
      currentPreviews[idx].approved = isChecked;
    });
    updateApplyButtonState();
  });

  // ---------------------------------------------------------------------
  // Wave 1 (Q-2): LIVE action environment labelling + Production confirmation
  // ---------------------------------------------------------------------
  function setActiveOrgContext(environment, orgId, orgName) {
    if (environment) activeOrgEnvironment = String(environment).toUpperCase();
    if (orgId) activeOrgId = String(orgId);
    if (orgName) activeOrgName = String(orgName);
  }

  function isProductionEnvironment() {
    const env = String(activeOrgEnvironment || '').toUpperCase();
    if (env === 'SANDBOX' || env === 'DEVELOPER') return false;
    // Fail closed: unknown environment is treated as Production.
    return true;
  }

  function orgEnvironmentLabel() {
    const env = String(activeOrgEnvironment || '').toUpperCase();
    if (env === 'SANDBOX') return 'Sandbox';
    if (env === 'DEVELOPER') return 'Developer Edition';
    return 'Production';
  }

  function liveOrgBadgeText() {
    const id = activeOrgId ? ` ${String(activeOrgId).slice(0, 15)}` : '';
    return `${orgEnvironmentLabel()}${id}`;
  }

  function mergeExecuteButtonLabel(isLive) {
    if (!isLive) return 'Confirm & Merge (Local Test Data)';
    const action = isDevTestingMode ? 'Confirm & Execute Live Merge' : 'Execute Live Merge';
    return `${action} [${liveOrgBadgeText()}]`;
  }

  function applyCleanupButtonLabel(approvedCount) {
    if (!isSalesforceConnected) {
      return approvedCount > 0 ? `Apply ${approvedCount} Cleanups (Local Test Data)` : 'Apply Approved Cleanups (Local Test Data)';
    }
    const prefix = approvedCount > 0 ? `Apply ${approvedCount} Cleanups to Salesforce` : 'Apply Approved Cleanups to Salesforce';
    return `${prefix} [${liveOrgBadgeText()}]`;
  }

  function updateApplyButtonState() {
    const approvedCount = currentPreviews.filter(p => p.approved).length;
    applyCleanupsBtn.disabled = approvedCount === 0;
    applyCleanupsBtn.textContent = applyCleanupButtonLabel(approvedCount);
    applyCleanupsBtn.title = isSalesforceConnected
      ? `Writes ${approvedCount} approved value(s) to Salesforce org ${activeOrgId || '(unknown)'} (${orgEnvironmentLabel()}).`
      : 'Local test data only.';
  }

  function productionConfirmationModal(options) {
    // Resolves true only when the operator types CONFIRM (Production) or accepts (non-Production).
    return new Promise((resolve) => {
      const overlay = document.createElement('div');
      overlay.className = 'modal-overlay';
      overlay.style.zIndex = '12000';
      const requiresTyped = !!options.requiresTypedConfirmation;
      overlay.innerHTML = `
        <div class="modal-content" style="max-width:520px; width:92%;">
          <div class="modal-header" style="display:flex; justify-content:space-between; align-items:center;">
            <h3 style="margin:0; font-size:15px;">${escapeHtml(options.title || 'Confirm Live Salesforce Write')}</h3>
            <button type="button" class="close-btn" id="prodConfirmClose">&times;</button>
          </div>
          <div class="modal-body" style="font-size:12px; line-height:1.5;">
            <div style="margin-bottom:10px; padding:8px 10px; border-radius:6px; background:${requiresTyped ? '#fef2f2' : '#eff6ff'}; border:1px solid ${requiresTyped ? '#fecaca' : '#bfdbfe'}; color:${requiresTyped ? '#991b1b' : '#1e3a8a'};">
              <strong>Connected org:</strong> ${escapeHtml(activeOrgName || '(unnamed)')}
              &middot; <strong>Org ID:</strong> <code>${escapeHtml(activeOrgId || 'unknown')}</code>
              &middot; <strong>Environment:</strong> ${escapeHtml(orgEnvironmentLabel())}
            </div>
            <p style="margin:0 0 10px 0;">${escapeHtml(options.message || 'This action writes to the connected Salesforce org.')}</p>
            ${requiresTyped
              ? `<p style="margin:0 0 6px 0; font-weight:600;">This is a PRODUCTION org. Type <code>CONFIRM</code> to enable the live action.</p>
                 <input type="text" id="prodConfirmInput" autocomplete="off" placeholder="CONFIRM" style="width:100%; padding:6px 8px; border:1px solid #cbd5e1; border-radius:4px;">`
              : ''}
            <div id="prodConfirmError" class="pairing-feedback error hidden" style="margin-top:8px;"></div>
          </div>
          <div class="modal-footer" style="display:flex; justify-content:flex-end; gap:8px;">
            <button type="button" class="btn btn-secondary btn-sm" id="prodConfirmCancel">Cancel</button>
            <button type="button" class="btn btn-danger btn-sm" id="prodConfirmOk" ${requiresTyped ? 'disabled' : ''}>
              ${escapeHtml(options.confirmLabel || 'Execute in Salesforce')}
            </button>
          </div>
        </div>`;
      document.body.appendChild(overlay);
      const input = overlay.querySelector('#prodConfirmInput');
      const okBtn = overlay.querySelector('#prodConfirmOk');
      const close = (value) => { overlay.remove(); resolve(value); };
      overlay.querySelector('#prodConfirmClose').addEventListener('click', () => close(false));
      overlay.querySelector('#prodConfirmCancel').addEventListener('click', () => close(false));
      if (input) {
        input.addEventListener('input', () => {
          okBtn.disabled = input.value.trim() !== 'CONFIRM';
        });
        input.focus();
      }
      okBtn.addEventListener('click', () => {
        if (requiresTyped && (!input || input.value.trim() !== 'CONFIRM')) return;
        close(input ? input.value.trim() : true);
      });
    });
  }

  function renderSalesforceFailureDetail(data) {
    // Q-2: never hide failed counts, Salesforce error text or stale rejections.
    const parts = [];
    if (!data) return '';
    if (typeof data.failedCount === 'number' && data.failedCount > 0) {
      parts.push(`<div><strong>${data.failedCount} item(s) FAILED.</strong></div>`);
      (data.salesforceErrors || []).slice(0, 5).forEach(msg => {
        parts.push(`<div style="font-size:11px; color:#991b1b;">Salesforce: ${escapeHtml(msg)}</div>`);
      });
      (data.failedItems || []).slice(0, 5).forEach(item => {
        parts.push(`<div style="font-size:11px; color:#991b1b;">${escapeHtml(item.recordId || '')} ${escapeHtml(item.fieldName || '')}: ${escapeHtml(item.error || '')}</div>`);
      });
    }
    if (typeof data.staleRejectedCount === 'number' && data.staleRejectedCount > 0) {
      parts.push(`<div><strong>${data.staleRejectedCount} record(s) REJECTED AS STALE</strong> (changed since the scan).</div>`);
      (data.staleRejectedItems || []).slice(0, 5).forEach(item => {
        parts.push(`<div style="font-size:11px; color:#92400e;">${escapeHtml(item.recordId || '')} ${escapeHtml(item.fieldName || '')}: expected ${escapeHtml(String(item.expectedValue))}, live ${escapeHtml(String(item.actualValue))}</div>`);
      });
    }
    if (!parts.length) return '';
    return `<div style="margin-top:8px; padding:8px 10px; border-radius:6px; background:#fffbeb; border:1px solid #fcd34d;">${parts.join('')}</div>`;
  }

  // 5. Apply Approved Cleanups
  applyCleanupsBtn.addEventListener('click', async () => {
    const sObjectType = objectSelect.value;
    const approved = currentPreviews.filter(p => p.approved);
    if (approved.length === 0) return;

    // Remove any previous result banner
    const priorBanner = document.getElementById('cleanupResultBanner');
    if (priorBanner) priorBanner.remove();

    const isLive = !!isSalesforceConnected;
    // Q-2: live writes name the target Salesforce org instead of implying a local, in-memory action.
    // Production additionally requires the operator to type CONFIRM.
    let typedConfirmation = null;
    if (isLive) {
      const confirmed = await productionConfirmationModal({
        title: 'Apply Approved Cleanups to Salesforce',
        message: `About to write ${approved.length} approved field value(s) to live Salesforce records.`,
        confirmLabel: 'Apply to Salesforce',
        requiresTypedConfirmation: isProductionEnvironment(),
      });
      if (!confirmed) return;
      typedConfirmation = typeof confirmed === 'string' ? confirmed : null;
    }

    try {
      applyCleanupsBtn.disabled = true;
      const res = await sendApiRequest(`/api/resolution/apply-cleanup?sObjectType=${encodeURIComponent(sObjectType)}${isLive ? '&defaultRegion=' + encodeURIComponent(getEffectiveRegion()) : ''}`, {
        method: 'POST',
        body: JSON.stringify(isLive
          ? {
              sObjectType,
              // B-2: every item carries the exact value it was approved against.
              items: approved.map(p => ({
                recordId: p.recordId,
                fieldName: p.fieldName,
                currentValue: p.currentValue,
                proposedValue: p.proposedValue,
                issueType: p.issueType,
                ruleApplied: p.ruleApplied,
                approved: true
              })),
              defaultRegion: getEffectiveRegion(),
              confirmProduction: typedConfirmation
            }
          : approved.map(p => ({
              recordId: p.recordId,
              fieldName: p.fieldName,
              currentValue: p.currentValue,
              proposedValue: p.proposedValue,
              approved: true
            })))
      });

      const summary = isLive
        ? `${res.recordsModifiedCount} record(s) updated in Salesforce (${res.status || 'UNKNOWN'}).`
        : `${res.recordsModifiedCount} record(s) updated in local test data.`;
      const banner = document.createElement('div');
      banner.id = 'cleanupResultBanner';
      banner.style.cssText = 'margin:10px 0; padding:10px 12px; border-radius:6px; font-size:12px; background:#f0fdf4; border:1px solid #bbf7d0; color:#166534;';
      if (res.failedCount > 0 || res.staleRejectedCount > 0 || res.status === 'FAILED' || res.status === 'PARTIALLY_COMPLETED' || res.status === 'STALE_REJECTED') {
        banner.style.background = '#fffbeb';
        banner.style.border = '1px solid #fcd34d';
        banner.style.color = '#92400e';
      }
      banner.innerHTML = `
        <div><strong>${escapeHtml(isLive ? 'Salesforce cleanup result' : 'Local cleanup result')}:</strong> ${escapeHtml(res.status || '')}</div>
        <div>${escapeHtml(summary)}</div>
        <div style="font-size:11px;">Audit Log Operation ID: <code>${escapeHtml(res.operationId || '')}</code></div>
        ${renderSalesforceFailureDetail(res)}
      `;
      diffTableContainer.parentElement.insertBefore(banner, diffTableContainer);
      // Re-scan
      scanBtn.click();
    } catch (err) {
      const banner = document.createElement('div');
      banner.id = 'cleanupResultBanner';
      banner.style.cssText = 'margin:10px 0; padding:10px 12px; border-radius:6px; font-size:12px; background:#fef2f2; border:1px solid #fecaca; color:#991b1b;';
      // Q-2: never swallow the Salesforce-side detail (failed counts, error text, stale rejections).
      const failureDetail = renderSalesforceFailureDetail((err && err.payload) || null);
      banner.innerHTML = `<strong>Cleanup failed:</strong> ${escapeHtml(err.message)}${failureDetail}`;
      diffTableContainer.parentElement.insertBefore(banner, diffTableContainer);
      applyCleanupsBtn.disabled = false;
    }
  });

  // 6. Load Audit Logs (Condition 1: Configurable ID formatting & EXT-08 Reversal Preflight)
  async function loadAuditLogs() {
    const logs = await sendApiRequest('/api/audit/logs');
    auditLogContainer.innerHTML = '';

    if (!logs || logs.length === 0) {
      auditLogContainer.innerHTML = '<div class="empty-state">No operational audit logs recorded yet.</div>';
      return;
    }

    const table = document.createElement('table');
    table.className = 'diff-table';
    table.innerHTML = `
      <thead>
        <tr>
          <th>Operation ID</th>
          <th>Timestamp</th>
          <th>SObject</th>
          <th>Type</th>
          <th>Record IDs Format</th>
          <th>Fields</th>
          <th>Status</th>
          <th>Compensating Action</th>
        </tr>
      </thead>
      <tbody>
        ${logs.map(log => `
          <tr>
            <td><code>${log.operationId.substring(0, 8)}...</code></td>
            <td>${new Date(log.timestamp).toLocaleTimeString()}</td>
            <td><strong>${log.sobjectType}</strong></td>
            <td><span class="tag tag-token">${log.operationType}</span></td>
            <td>
              <span class="tag tag-secure">${log.storageMode}</span>
              <span style="font-size:10px; color:#64748b;">${escapeHtml(log.recordIdsRepresentation)}</span>
            </td>
            <td>${escapeHtml(log.fieldsModified || 'N/A')}</td>
            <td><span class="tag ${log.status === 'SUCCESS' ? 'tag-secure' : 'tag-env'}">${log.status}</span></td>
            <td>
              ${log.operationType === 'BULK_CLEANUP' ? `
                <button class="btn btn-outline-danger btn-sm revert-preflight-btn"
                        data-op-id="${escapeHtml(log.operationId)}"
                        data-sobject="${escapeHtml(log.sobjectType)}"
                        data-time="${escapeHtml(log.timestamp)}">
                  Revert (Safety Check)
                </button>
              ` : `<span style="color:#94a3b8; font-size:11px;">Non-Reversible</span>`}
            </td>
          </tr>
        `).join('')}
      </tbody>
    `;

    // EXT-08: Attach preflight event handlers
    table.querySelectorAll('.revert-preflight-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const opId = btn.dataset.opId;
        const sObjectType = btn.dataset.sobject;
        const opTime = btn.dataset.time;
        await openReversalPreflight(opId, sObjectType, opTime);
      });
    });

    auditLogContainer.appendChild(table);
  }

  // EXT-08: Reversal Preflight Handler — honors backend canReverse=false honestly without fake rollback
  async function openReversalPreflight(opId, sObjectType, opTime) {
    try {
      const res = await sendApiRequest('/api/audit/reversal-preflight', {
        method: 'POST',
        body: JSON.stringify({
          transactionId: opId,
          sObjectType: sObjectType,
          operationTimestampIso: opTime
        })
      });

      const canReverse = Boolean(res && res.canReverse === true);
      if (res && res.concurrentModificationDetected) {
        confirmReversalBtn.classList.add('hidden');
        reversalModalBody.innerHTML = `
          <div class="safety-alert alert-danger" style="margin-bottom:12px; padding:10px; border-left:4px solid #ef4444; background:#fef2f2;">
            <strong style="color:#b91c1c;">REVERSAL BLOCKED: Concurrent Modification Detected</strong>
            <p style="margin-top:6px; font-size:12px; color:#7f1d1d;">${escapeHtml(res.reason || 'Target records changed after this operation.')}</p>
          </div>
          <div style="font-size:12px; color:#64748b; line-height:1.4;">
            <p><strong>Safety Rule:</strong> No guaranteed or instant rollback is permitted when target records have been altered in Salesforce after the original operation.</p>
          </div>
        `;
      } else if (!canReverse) {
        confirmReversalBtn.classList.add('hidden');
        reversalModalBody.innerHTML = `
          <div class="safety-alert alert-warning" style="margin-bottom:12px; padding:10px; border-left:4px solid #f59e0b; background:#fffbeb;">
            <strong style="color:#b45309;">Direct API Reversal Unavailable</strong>
            <p style="margin-top:6px; font-size:12px; color:#92400e;">${escapeHtml((res && res.reason) || 'Salesforce native merges cannot be directly reversed via API.')}</p>
          </div>
          <div style="font-size:12px; color:#334155; margin-bottom:10px; line-height:1.5;">
            <p><strong>Operation ID:</strong> <code>${escapeHtml(opId || 'N/A')}</code></p>
            <p><strong>Target Object:</strong> ${escapeHtml(sObjectType || 'Unknown')}</p>
            <p><strong>Recommended Action:</strong> ${escapeHtml((res && res.recommendedAction) || 'Use the Data Recovery & Undo Center to compare and restore field values from pre-merge snapshots.')}</p>
          </div>
          <button type="button" id="openRecoveryFromReversalBtn" class="btn btn-primary btn-sm">Open Data Recovery Center</button>
        `;
        const openRecBtn = document.getElementById('openRecoveryFromReversalBtn');
        if (openRecBtn) {
          openRecBtn.addEventListener('click', () => {
            hideReversalModal();
            if (navRecovery) navRecovery.click();
          });
        }
      } else {
        confirmReversalBtn.classList.add('hidden');
        reversalModalBody.innerHTML = `
          <div style="font-size:12px; color:#334155; line-height:1.5;">
            <p>${escapeHtml((res && res.reason) || 'Use Data Recovery Center to restore approved snapshot field values.')}</p>
          </div>
        `;
      }
      reversalModal.classList.remove('hidden');
    } catch (err) {
      alert('Preflight verification error: ' + err.message);
    }
  }

  // 7. Purge Expired Logs
  purgeAuditBtn.addEventListener('click', async () => {
    if (!confirm('Purge audit log records older than the configured 30-day retention window?')) return;
    try {
      const res = await sendApiRequest('/api/audit/purge', { method: 'POST' });
      alert(`Purge completed: ${res.deletedCount} expired records removed.`);
      loadAuditLogs();
    } catch (err) {
      alert('Purge error: ' + err.message);
    }
  });

  // =========================================================================
  // Phase 2O: Proposal Management Center Controller
  // =========================================================================
  let currentProposals = [];
  let activeModalProposal = null;

  async function loadProposalsSummary() {
    try {
      const isLive = currentMode === 'LIVE';
      const sourceParam = isLive ? '?source=LIVE' : '';
      const summary = await sendApiRequest('/api/proposals/summary' + sourceParam);
      if (!summary) return;

      const total = summary.totalProposals ?? summary.total ?? 0;
      const pending = summary.pendingReview ?? summary.pending ?? 0;
      const approved = summary.approved || 0;
      const executed = summary.executed || 0;
      const closed = (summary.rejected || 0) + (summary.expired || 0);

      if (kpiTotalProposals) kpiTotalProposals.textContent = total;
      if (kpiPendingProposals) kpiPendingProposals.textContent = pending;
      if (kpiApprovedProposals) kpiApprovedProposals.textContent = approved;
      if (kpiExecutedProposals) kpiExecutedProposals.textContent = executed;
      if (kpiClosedProposals) kpiClosedProposals.textContent = closed;

      if (navProposalBadge) {
        if (pending > 0) {
          navProposalBadge.textContent = pending;
          navProposalBadge.classList.remove('hidden');
        } else {
          navProposalBadge.classList.add('hidden');
        }
      }
    } catch (err) {
      console.warn('[Proposal Center] Failed to load summary:', err.message);
    }
  }

  async function loadProposals() {
    try {
      const isLive = currentMode === 'LIVE';
      let q = isLive ? '?source=LIVE' : '?';

      const sObj = proposalObjectFilter ? proposalObjectFilter.value : 'ALL';
      const type = proposalTypeFilter ? proposalTypeFilter.value : 'ALL';
      const status = proposalStatusFilter ? proposalStatusFilter.value : 'ALL';
      const priority = proposalPriorityFilter ? proposalPriorityFilter.value : 'ALL';

      if (sObj && sObj !== 'ALL') q += '&sObjectType=' + encodeURIComponent(sObj);
      if (type && type !== 'ALL') q += '&type=' + encodeURIComponent(type);
      if (status && status !== 'ALL') q += '&status=' + encodeURIComponent(status);
      if (priority && priority !== 'ALL') q += '&priority=' + encodeURIComponent(priority);

      const proposals = await sendApiRequest('/api/proposals' + q);
      currentProposals = Array.isArray(proposals) ? proposals : [];
      renderProposalCards(currentProposals);
    } catch (err) {
      console.warn('[Proposal Center] Failed to load proposals:', err.message);
      if (proposalsListContainer) {
        proposalsListContainer.innerHTML = `<div class="empty-state error">Failed to load proposals: ${escapeHtml(err.message)}</div>`;
      }
    }
  }

  function renderProposalCards(proposals) {
    if (!proposalsListContainer) return;

    if (!proposals || proposals.length === 0) {
      proposalsListContainer.innerHTML = '';
      if (proposalsEmptyState) proposalsEmptyState.classList.remove('hidden');
      return;
    }

    if (proposalsEmptyState) proposalsEmptyState.classList.add('hidden');

    proposalsListContainer.innerHTML = proposals.map(p => {
      const isMerge = p.type === 'DUPLICATE_MERGE';
      const typeBadgeClass = isMerge ? 'badge-primary' : 'badge-warning';
      const typeLabel = isMerge ? 'DUPLICATE MERGE' : 'DATA CLEANUP';

      let statusBadgeStyle = 'background:#fef3c7; color:#92400e;'; // PENDING / PROPOSED
      if (p.status === 'APPROVED') statusBadgeStyle = 'background:#dbeafe; color:#1e40af;';
      else if (p.status === 'EXECUTED') statusBadgeStyle = 'background:#dcfce7; color:#166534;';
      else if (p.status === 'REJECTED' || p.status === 'FAILED') statusBadgeStyle = 'background:#fee2e2; color:#991b1b;';
      else if (p.status === 'EXPIRED') statusBadgeStyle = 'background:#f1f5f9; color:#64748b;';

      const prio = (p.priority || 'MEDIUM').toUpperCase();
      let prioBadgeStyle = 'background:#f1f5f9; color:#475569;';
      if (prio === 'HIGH') prioBadgeStyle = 'background:#fee2e2; color:#991b1b; font-weight:700;';
      else if (prio === 'MEDIUM') prioBadgeStyle = 'background:#ffedd5; color:#9a3412;';

      let impactText = '';
      if (isMerge) {
        const secCount = (p.secondaryRecordIds && p.secondaryRecordIds.length) || 1;
        impactText = `Master: <code>${escapeHtml(p.masterRecordId || 'N/A')}</code> &bull; Merging ${secCount} duplicate record(s)`;
      } else {
        const itemCount = (p.cleanupItems && p.cleanupItems.length) || 1;
        impactText = `Field corrections on ${itemCount} record(s)`;
      }

      const createdTime = p.createdAt ? new Date(p.createdAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';

      return `
        <div class="proposal-card" data-prop-id="${escapeHtml(p.proposalId)}" style="background:#fff; border:1px solid #e2e8f0; border-radius:8px; padding:14px; box-shadow:0 1px 3px rgba(0,0,0,0.05); transition:border-color 0.2s;">
          <div style="display:flex; justify-content:space-between; align-items:flex-start; margin-bottom:8px; gap:8px; flex-wrap:wrap;">
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <span class="badge ${typeBadgeClass}" style="font-size:10px; padding:2px 8px; border-radius:10px;">${typeLabel}</span>
              <span class="badge" style="${statusBadgeStyle} font-size:10px; padding:2px 8px; border-radius:10px;">${escapeHtml(p.status)}</span>
              <span class="badge" style="${prioBadgeStyle} font-size:10px; padding:2px 8px; border-radius:10px;">${escapeHtml(prio)} PRIORITY</span>
              <span style="font-size:11px; font-weight:600; color:#475569;">${escapeHtml(p.sObjectType || 'Lead')}</span>
            </div>
            <div style="font-size:11px; color:#94a3b8;">
              <code>${escapeHtml(p.proposalId)}</code> &bull; ${escapeHtml(createdTime)}
            </div>
          </div>

          <h4 style="margin:0 0 6px 0; font-size:13px; color:#1e293b; font-weight:600;">${escapeHtml(p.title || p.type)}</h4>
          <p style="margin:0 0 10px 0; font-size:12px; color:#64748b; line-height:1.4;">${escapeHtml(p.description || '')}</p>

          <div style="display:flex; justify-content:space-between; align-items:center; border-top:1px solid #f1f5f9; padding-top:10px; flex-wrap:wrap; gap:8px;">
            <div style="font-size:11px; color:#475569;">
              ${impactText}
            </div>
            <div style="display:flex; gap:6px;">
              <button class="btn btn-secondary btn-sm btn-inspect-prop" data-prop-id="${escapeHtml(p.proposalId)}" type="button" style="font-size:11px; padding:4px 10px;">
                Inspect &amp; Review &rarr;
              </button>
              ${p.status === 'PROPOSED' || p.status === 'PENDING' ? `
                <button class="btn btn-primary btn-sm btn-quick-approve" data-prop-id="${escapeHtml(p.proposalId)}" type="button" style="font-size:11px; padding:4px 10px;">
                  Approve
                </button>
              ` : ''}
              ${p.status === 'APPROVED' ? `
                <button class="btn btn-success btn-sm btn-quick-execute" data-prop-id="${escapeHtml(p.proposalId)}" type="button" style="font-size:11px; padding:4px 10px; background:#16a34a;">
                  Execute Live
                </button>
              ` : ''}
            </div>
          </div>
        </div>
      `;
    }).join('');

    // Attach card event listeners
    proposalsListContainer.querySelectorAll('.btn-inspect-prop').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const id = e.currentTarget.dataset.propId;
        if (id) openProposalDetailModal(id);
      });
    });

    proposalsListContainer.querySelectorAll('.btn-quick-approve').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const id = e.currentTarget.dataset.propId;
        if (id) approveProposal(id);
      });
    });

    proposalsListContainer.querySelectorAll('.btn-quick-execute').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const id = e.currentTarget.dataset.propId;
        if (id) openProposalDetailModal(id);
      });
    });
  }

  async function openProposalDetailModal(proposalId) {
    try {
      const p = await sendApiRequest('/api/proposals/' + encodeURIComponent(proposalId));
      if (!p) {
        alert('Could not load proposal details.');
        return;
      }
      activeModalProposal = p;

      if (propModalTitle) propModalTitle.textContent = p.title || 'Proposal Details';
      if (propModalSubtitle) {
        propModalSubtitle.innerHTML = `ID: <code>${escapeHtml(p.proposalId)}</code> &bull; Object: <strong>${escapeHtml(p.sObjectType)}</strong> &bull; Type: ${escapeHtml(p.type)}`;
      }

      if (propModalStatusBadge) {
        propModalStatusBadge.textContent = p.status;
        let badgeStyle = 'background:#fef3c7; color:#92400e;';
        if (p.status === 'APPROVED') badgeStyle = 'background:#dbeafe; color:#1e40af;';
        else if (p.status === 'EXECUTED') badgeStyle = 'background:#dcfce7; color:#166534;';
        else if (p.status === 'REJECTED' || p.status === 'FAILED') badgeStyle = 'background:#fee2e2; color:#991b1b;';
        propModalStatusBadge.style.cssText = badgeStyle + ' padding:2px 8px; border-radius:12px; font-size:11px;';
      }

      if (propModalPriorityBadge) {
        const prio = (p.priority || 'MEDIUM').toUpperCase();
        propModalPriorityBadge.textContent = prio + ' PRIORITY';
        propModalPriorityBadge.style.cssText = (prio === 'HIGH' ? 'background:#fee2e2; color:#991b1b;' : 'background:#ffedd5; color:#9a3412;') + ' padding:2px 8px; border-radius:12px; font-size:11px;';
      }

      const isMerge = p.type === 'DUPLICATE_MERGE';

      let bodyHtml = `
        <div style="margin-bottom:12px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:10px; font-size:12px; color:#475569;">
          <strong>Description:</strong> ${escapeHtml(p.description || 'No description provided.')}
        </div>
      `;

      if (isMerge) {
        const retained = p.retainedFields || {};
        const secIds = p.secondaryRecordIds || [];
        const secNames = p.secondaryRecordNames || {};
        const showAdvProp = isAdvancedDetailsEnabled();

        bodyHtml += `
          <div style="margin-bottom:14px; background:#fff; border:1px solid #e2e8f0; border-radius:6px; padding:12px;">
            <h5 style="margin:0 0 8px 0; font-size:12px; color:#1e293b;">Record to Keep &amp; Records to Merge</h5>
            <div style="font-size:12px; margin-bottom:6px; display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
              <strong>Record to Keep:</strong> ${escapeHtml(p.masterRecordName || 'Kept Record')}
              ${renderViewInSalesforceLink(p.masterRecordId, 'View in Salesforce')}
              ${showAdvProp ? `<code class="live-record-id">${escapeHtml(p.masterRecordId)}</code>` : ''}
            </div>
            <div style="font-size:12px; margin-bottom:8px;">
              <strong>Records to Merge (${secIds.length}):</strong>
              <ul style="margin:4px 0 0 16px; padding:0;">
                ${secIds.map(id => `<li style="margin-bottom:3px;">${escapeHtml(secNames[id] || 'Merged Record')} ${renderViewInSalesforceLink(id, 'View in Salesforce')} ${showAdvProp ? `<code>${escapeHtml(id)}</code>` : ''} <span class="tag tag-env" style="font-size:9px;">TO BE MERGED</span></li>`).join('')}
              </ul>
            </div>
          </div>

          <div style="margin-bottom:14px; background:#fff; border:1px solid #e2e8f0; border-radius:6px; padding:12px;">
            <h5 style="margin:0 0 8px 0; font-size:12px; color:#1e293b;">Chosen Field Values</h5>
            <div class="table-container" style="max-height:180px; overflow-y:auto;">
              <table class="diff-table" style="font-size:11px;">
                <thead>
                  <tr>
                    <th>Field Name</th>
                    <th>Surviving Master Value</th>
                  </tr>
                </thead>
                <tbody>
                  ${Object.entries(retained).length > 0 ? Object.entries(retained).map(([f, val]) => `
                    <tr>
                      <td><strong>${escapeHtml(f)}</strong></td>
                      <td><span class="val-new">${escapeHtml(val)}</span></td>
                    </tr>
                  `).join('') : `
                    <tr><td colspan="2" style="text-align:center; color:#94a3b8;">Default master survivorship retains existing field values.</td></tr>
                  `}
                </tbody>
              </table>
            </div>
          </div>

          <div style="margin-bottom:12px; background:#eff6ff; border:1px solid #bfdbfe; border-radius:6px; padding:10px; font-size:11px; color:#1e40af;">
            <strong>Related Records Impact:</strong> Eligible related child items (Contacts, Opportunities, Cases, and supported custom children) will be preserved on the kept record.
          </div>
        `;
      } else {
        const items = p.cleanupItems || [];
        const showAdvClean = isAdvancedDetailsEnabled();
        bodyHtml += `
          <div style="margin-bottom:14px; background:#fff; border:1px solid #e2e8f0; border-radius:6px; padding:12px;">
            <h5 style="margin:0 0 8px 0; font-size:12px; color:#1e293b;">Proposed Field Corrections (${items.length})</h5>
            <div class="table-container" style="max-height:220px; overflow-y:auto;">
              <table class="diff-table" style="font-size:11px;">
                <thead>
                  <tr>
                    <th>Record</th>
                    <th>Field</th>
                    <th>Current Value</th>
                    <th>Proposed Correction</th>
                    <th>Quality Rule</th>
                  </tr>
                </thead>
                <tbody>
                  ${items.map(item => {
                    const rid = item.recordId || item.id || '';
                    return `
                    <tr>
                      <td>
                        ${escapeHtml(item.recordName || 'Salesforce Record')}
                        <div>${renderViewInSalesforceLink(rid, 'View in Salesforce')}</div>
                        ${showAdvClean && rid ? `<code class="live-record-id">${escapeHtml(rid)}</code>` : ''}
                      </td>
                      <td><strong>${escapeHtml(item.fieldLabel || item.fieldName || item.field || '')}</strong>${showAdvClean && (item.fieldName || item.field) ? `<span class="api-hint-sub">${escapeHtml(item.fieldName || item.field)}</span>` : ''}</td>
                      <td><span class="val-old">${escapeHtml(item.currentValue || item.originalValue || '—')}</span></td>
                      <td><span class="val-new">${escapeHtml(item.proposedValue || item.cleanedValue || '')}</span></td>
                      <td><span class="tag tag-token" style="font-size:9px;">${escapeHtml(item.ruleName || item.issueType || 'Cleansing')}</span></td>
                    </tr>
                  `;
                  }).join('')}
                </tbody>
              </table>
            </div>
          </div>
        `;
      }

      // Live CRM execution warning & confirmation
      bodyHtml += `
        <div style="background:#fef2f2; border:1px solid #fecaca; border-radius:6px; padding:10px; margin-bottom:12px; font-size:11px; color:#991b1b; line-height:1.4;">
          <strong>LIVE Salesforce Mutation Notice:</strong>
          ${isMerge 
            ? 'Executing this merge permanently moves duplicate records to the Salesforce Recycle Bin. Child records are permanently reparented. This action alters real Salesforce CRM data.' 
            : 'Executing this cleanup applies REST API PATCH requests directly to live Salesforce records. This updates real CRM field values.'}
        </div>
      `;

      if (p.status === 'APPROVED') {
        bodyHtml += `
          <div style="background:#f0fdf4; border:1px solid #bbf7d0; border-radius:6px; padding:10px; margin-bottom:12px;">
            <label style="font-size:11px; font-weight:600; color:#166534; cursor:pointer; display:flex; align-items:flex-start; gap:8px;">
              <input type="checkbox" id="propModalIrreversibleCheck" style="margin-top:2px;">
              <span>I confirm that this proposal is approved for live execution. I understand that native merge and CRM updates modify real Salesforce records and cannot be automatically undone.</span>
            </label>
          </div>
        `;
      } else if (p.status === 'EXECUTED') {
        bodyHtml += `
          <div style="background:#ecfdf5; border:1px solid #a7f3d0; border-radius:6px; padding:10px; font-size:11px; color:#065f46;">
            <strong>Executed Successfully:</strong> This proposal has been executed against live Salesforce CRM.
          </div>
        `;
      }

      if (propModalBody) propModalBody.innerHTML = bodyHtml;

      // Button states
      if (p.status === 'PROPOSED' || p.status === 'PENDING') {
        if (isDevTestingMode) {
          // Developer Testing Mode: Bypass approval workflow requirement
          if (propModalRejectBtn) propModalRejectBtn.classList.remove('hidden');
          if (propModalApproveBtn) propModalApproveBtn.classList.add('hidden');
          if (propModalExecuteBtn) {
            propModalExecuteBtn.classList.remove('hidden');
            propModalExecuteBtn.disabled = false;
            propModalExecuteBtn.textContent = 'Direct Execute (Testing Mode)';
          }
        } else {
          if (propModalRejectBtn) propModalRejectBtn.classList.remove('hidden');
          if (propModalApproveBtn) propModalApproveBtn.classList.remove('hidden');
          if (propModalExecuteBtn) propModalExecuteBtn.classList.add('hidden');
        }
      } else if (p.status === 'APPROVED') {
        if (propModalRejectBtn) propModalRejectBtn.classList.remove('hidden');
        if (propModalApproveBtn) propModalApproveBtn.classList.add('hidden');
        if (propModalExecuteBtn) {
          propModalExecuteBtn.classList.remove('hidden');
          propModalExecuteBtn.disabled = true;
          propModalExecuteBtn.textContent = 'Execute Live in Salesforce';
        }
        const irrCheck = propModalBody.querySelector('#propModalIrreversibleCheck');
        if (irrCheck && propModalExecuteBtn) {
          irrCheck.addEventListener('change', (e) => {
            propModalExecuteBtn.disabled = !e.target.checked;
          });
        }
      } else {
        if (propModalRejectBtn) propModalRejectBtn.classList.add('hidden');
        if (propModalApproveBtn) propModalApproveBtn.classList.add('hidden');
        if (propModalExecuteBtn) propModalExecuteBtn.classList.add('hidden');
      }

      if (proposalDetailModal) proposalDetailModal.classList.remove('hidden');
    } catch (err) {
      alert('Error viewing proposal: ' + err.message);
    }
  }

  async function approveProposal(proposalId) {
    try {
      const res = await sendApiRequest(`/api/proposals/${encodeURIComponent(proposalId)}/approve`, {
        method: 'POST',
        body: JSON.stringify({
          approvedBy: 'CurrentExtensionUser',
          approvalNotes: 'Approved via Proposal Management Center'
        })
      });
      loadProposalsSummary();
      loadProposals();
      if (activeModalProposal && activeModalProposal.proposalId === proposalId) {
        openProposalDetailModal(proposalId);
      }
    } catch (err) {
      alert('Failed to approve proposal: ' + err.message);
    }
  }

  async function rejectProposal(proposalId) {
    const reason = prompt('Please enter rejection reason:', 'Rejected after manual review');
    if (reason === null) return;

    try {
      await sendApiRequest(`/api/proposals/${encodeURIComponent(proposalId)}/reject`, {
        method: 'POST',
        body: JSON.stringify({
          rejectedBy: 'CurrentExtensionUser',
          rejectionReason: reason || 'User rejected'
        })
      });
      loadProposalsSummary();
      loadProposals();
      if (proposalDetailModal) proposalDetailModal.classList.add('hidden');
    } catch (err) {
      alert('Failed to reject proposal: ' + err.message);
    }
  }

  async function executeProposalLive(proposalId) {
    if (!propModalExecuteBtn) return;
    propModalExecuteBtn.disabled = true;
    propModalExecuteBtn.textContent = 'Executing Live in Salesforce...';

    try {
      const res = await sendApiRequest(`/api/proposals/${encodeURIComponent(proposalId)}/execute`, {
        method: 'POST',
        body: JSON.stringify({
          userConfirmed: true,
          executionReason: 'Executed live via Proposal Management Center'
        })
      });

      alert(`Live execution completed successfully.\nTransaction ID: ${res.transactionId || res.operationId || 'TX-SUCCESS'}\nStatus: ${res.status || 'EXECUTED'}`);

      if (proposalDetailModal) proposalDetailModal.classList.add('hidden');
      loadProposalsSummary();
      loadProposals();
      loadMergeTransactions();
      loadDashboardData();
      if (typeof fetchLiveRecords === 'function') {
        fetchLiveRecords('CURRENT');
      }
    } catch (err) {
      alert('Live execution failed: ' + err.message);
      propModalExecuteBtn.disabled = false;
      propModalExecuteBtn.textContent = 'Execute Live in Salesforce';
    }
  }

  async function generateLiveProposals() {
    const btn = generateLiveProposalsBtn || emptyGenerateProposalsBtn;
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Generating...';
    }

    try {
      const sObj = (proposalObjectFilter && proposalObjectFilter.value !== 'ALL') 
          ? proposalObjectFilter.value 
          : ((liveObjectSelectedValue && liveObjectSelectedValue.value) || 'Account');

      const res = await sendApiRequest(`/api/proposals/generate?source=LIVE&sObjectType=${encodeURIComponent(sObj)}`, {
        method: 'POST'
      });

      alert(`Proposal Generation Complete.\nGenerated ${res.generatedCount || 0} proposal(s) for ${sObj}.`);
      await loadProposalsSummary();
      await loadProposals();
    } catch (err) {
      alert('Failed to generate proposals: ' + err.message);
    } finally {
      if (generateLiveProposalsBtn) {
        generateLiveProposalsBtn.disabled = false;
        generateLiveProposalsBtn.textContent = 'Generate Proposals';
      }
      if (emptyGenerateProposalsBtn) {
        emptyGenerateProposalsBtn.disabled = false;
        emptyGenerateProposalsBtn.textContent = 'Generate Proposals from Active Org';
      }
    }
  }

  // Hook Proposal Center Event Listeners
  if (refreshProposalsBtn) {
    refreshProposalsBtn.addEventListener('click', () => {
      loadProposalsSummary();
      loadProposals();
    });
  }

  if (generateLiveProposalsBtn) {
    generateLiveProposalsBtn.addEventListener('click', generateLiveProposals);
  }

  if (emptyGenerateProposalsBtn) {
    emptyGenerateProposalsBtn.addEventListener('click', generateLiveProposals);
  }

  if (proposalObjectFilter) proposalObjectFilter.addEventListener('change', loadProposals);
  if (proposalTypeFilter) proposalTypeFilter.addEventListener('change', loadProposals);
  if (proposalStatusFilter) proposalStatusFilter.addEventListener('change', loadProposals);
  if (proposalPriorityFilter) proposalPriorityFilter.addEventListener('change', loadProposals);

  const hidePropModal = () => {
    if (proposalDetailModal) proposalDetailModal.classList.add('hidden');
  };
  if (closePropModalBtn) closePropModalBtn.addEventListener('click', hidePropModal);
  if (dismissPropModalBtn) dismissPropModalBtn.addEventListener('click', hidePropModal);

  if (propModalApproveBtn) {
    propModalApproveBtn.addEventListener('click', () => {
      if (activeModalProposal) approveProposal(activeModalProposal.proposalId);
    });
  }

  if (propModalRejectBtn) {
    propModalRejectBtn.addEventListener('click', () => {
      if (activeModalProposal) rejectProposal(activeModalProposal.proposalId);
    });
  }

  if (propModalExecuteBtn) {
    propModalExecuteBtn.addEventListener('click', () => {
      if (activeModalProposal) executeProposalLive(activeModalProposal.proposalId);
    });
  }

  // Expose proposal functions for verification and external commands
  window.loadProposalsSummary = loadProposalsSummary;
  window.loadProposals = loadProposals;
  window.openProposalDetailModal = openProposalDetailModal;
  window.approveProposal = approveProposal;
  window.rejectProposal = rejectProposal;
  window.executeProposalLive = executeProposalLive;

  // =========================================================================
  // Phase 2R: Developer Testing Mode Controller
  // =========================================================================
  let isDevTestingMode = false;
  let devTestingOrgId = null;

  async function checkDevTestingStatus() {
    try {
      const res = await sendApiRequest('/api/dev-testing/status');
      if (res) {
        isDevTestingMode = !!res.enabled;
        devTestingOrgId = res.testingModeOrgId;
        
        if (devTestingModeToggle) {
          devTestingModeToggle.checked = isDevTestingMode;
          devTestingModeToggle.disabled = !res.canEnable;
          if (!res.canEnable) {
            devTestingModeToggle.title = res.restrictionReason || 'Developer Testing Mode is restricted strictly to Developer Edition orgs.';
          } else {
            devTestingModeToggle.title = 'Toggle Developer Testing Mode';
          }
        }
        if (devTestingModeLabel) {
          devTestingModeLabel.textContent = isDevTestingMode ? 'ON' : 'OFF';
          devTestingModeLabel.style.color = isDevTestingMode ? '#d97706' : '#64748b';
        }
        if (devTestingBanner) {
          if (isDevTestingMode) {
            devTestingBanner.classList.remove('hidden');
            if (dtmOrgName) dtmOrgName.textContent = res.orgName || 'Developer Edition OrgA';
            if (dtmOrgId) dtmOrgId.textContent = res.activeOrgId || devTestingOrgId || '';
          } else {
            devTestingBanner.classList.add('hidden');
          }
        }
      }
    } catch (e) {
      console.warn('Failed to fetch dev testing status:', e);
    }
  }

  if (devTestingModeToggle) {
    devTestingModeToggle.addEventListener('change', async () => {
      const targetState = devTestingModeToggle.checked;
      try {
        const res = await sendApiRequest('/api/dev-testing/toggle', {
          method: 'POST',
          body: JSON.stringify({ enabled: targetState })
        });
        if (res && res.enabled !== undefined) {
          isDevTestingMode = res.enabled;
          devTestingOrgId = res.orgId;
          devTestingModeToggle.checked = isDevTestingMode;
          if (devTestingModeLabel) {
            devTestingModeLabel.textContent = isDevTestingMode ? 'ON' : 'OFF';
            devTestingModeLabel.style.color = isDevTestingMode ? '#d97706' : '#64748b';
          }
          if (devTestingBanner) {
            if (isDevTestingMode) {
              devTestingBanner.classList.remove('hidden');
              if (dtmOrgName) dtmOrgName.textContent = res.orgName || 'Developer Edition OrgA';
              if (dtmOrgId) dtmOrgId.textContent = res.orgId || '';
            } else {
              devTestingBanner.classList.add('hidden');
            }
          }
        } else {
          devTestingModeToggle.checked = !targetState;
          alert('Could not update Developer Testing Mode: ' + (res ? (res.error || 'Restricted') : 'Unknown error'));
        }
      } catch (err) {
        devTestingModeToggle.checked = !targetState;
        alert('Error updating Developer Testing Mode: ' + err.message);
      }
    });
  }

  // =========================================================================
  // Phase 2R: Data Recovery & Undo Center Controller
  // =========================================================================
  let currentSnapshots = [];
  let activeComparingSnapshot = null;
  let activeComparisonResult = null;

  async function loadSnapshots() {
    try {
      const sObj = snapshotSObjectType ? snapshotSObjectType.value : 'Account';
      const snapshots = await sendApiRequest(`/api/recovery/snapshots?sObjectType=${encodeURIComponent(sObj)}`);
      currentSnapshots = Array.isArray(snapshots) ? snapshots.filter(s => typeof s === 'object' && s !== null) : [];
      renderSnapshotsTable(currentSnapshots);
    } catch (e) {
      console.warn('Failed to load snapshots:', e);
    }
  }

  function renderSnapshotsTable(snapshots) {
    if (snapshotCountBadge) snapshotCountBadge.textContent = snapshots.length;
    if (!snapshotsTableBody) return;

    if (!snapshots || snapshots.length === 0) {
      snapshotsTableBody.innerHTML = '<tr><td colspan="6" style="text-align:center; padding:16px; color:#94a3b8;">No snapshots found for this organization. Create a snapshot to begin.</td></tr>';
      return;
    }

    snapshotsTableBody.innerHTML = snapshots.map(s => {
      const dateStr = s.createdAt ? new Date(s.createdAt).toLocaleString() : '-';
      const snapIdSafe = escapeHtml(s.snapshotId || '');
      const sObjType = escapeHtml(s.sObjectType || '');
      const snapName = escapeHtml(s.name || s.snapshotId || 'Snapshot');
      const recCount = (s.recordCount != null) ? s.recordCount : (s.records ? Object.keys(s.records).length : 0);
      return `
        <tr style="border-bottom:1px solid #f1f5f9;">
          <td style="padding:8px 10px; font-weight:600; font-family:monospace; color:#3b82f6;">${snapIdSafe}</td>
          <td style="padding:8px 10px;"><span class="badge" style="background:#e0e7ff; color:#3730a3; font-size:10px; padding:2px 6px; border-radius:4px;">${sObjType}</span></td>
          <td style="padding:8px 10px; color:#1e293b; font-weight:500;">${snapName}</td>
          <td style="padding:8px 10px; color:#64748b;">${dateStr}</td>
          <td style="padding:8px 10px; text-align:center; font-weight:600;">${recCount}</td>
          <td style="padding:8px 10px; text-align:right;">
            <div style="display:flex; gap:4px; justify-content:flex-end;">
              <button class="btn btn-xs btn-primary btn-compare-snapshot" data-snap-id="${snapIdSafe}">Compare</button>
              <button class="btn btn-xs btn-outline-secondary btn-inspect-snapshot" data-snap-id="${snapIdSafe}">Inspect</button>
              <button class="btn btn-xs btn-outline-danger btn-delete-snapshot" data-snap-id="${snapIdSafe}">&times;</button>
            </div>
          </td>
        </tr>
      `;
    }).join('');

    snapshotsTableBody.querySelectorAll('.btn-compare-snapshot').forEach(btn => {
      btn.addEventListener('click', () => {
        const snapId = btn.getAttribute('data-snap-id');
        startSnapshotComparison(snapId);
      });
    });

    snapshotsTableBody.querySelectorAll('.btn-inspect-snapshot').forEach(btn => {
      btn.addEventListener('click', () => {
        const snapId = btn.getAttribute('data-snap-id');
        inspectSnapshotDetails(snapId);
      });
    });

    snapshotsTableBody.querySelectorAll('.btn-delete-snapshot').forEach(btn => {
      btn.addEventListener('click', async () => {
        const snapId = btn.getAttribute('data-snap-id');
        if (confirm(`Permanently delete snapshot ${snapId}?`)) {
          try {
            await sendApiRequest(`/api/recovery/snapshots/${encodeURIComponent(snapId)}`, { method: 'DELETE' });
            loadSnapshots();
          } catch (e) {
            alert('Failed to delete snapshot: ' + e.message);
          }
        }
      });
    });
  }

  if (refreshSnapshotsBtn) {
    refreshSnapshotsBtn.addEventListener('click', () => loadSnapshots());
  }

  if (snapshotSObjectType) {
    snapshotSObjectType.addEventListener('change', () => loadSnapshots());
  }

  if (createSnapshotBtn) {
    createSnapshotBtn.addEventListener('click', async () => {
      createSnapshotBtn.disabled = true;
      createSnapshotBtn.textContent = 'Creating...';
      if (createSnapshotFeedback) {
        createSnapshotFeedback.classList.remove('hidden');
        createSnapshotFeedback.textContent = 'Querying live records and saving local snapshot...';
        createSnapshotFeedback.className = 'oauth-feedback oauth-info';
      }

      try {
        const sObj = snapshotSObjectType ? snapshotSObjectType.value : 'Account';
        const name = snapshotNameInput ? snapshotNameInput.value.trim() : '';
        const res = await sendApiRequest('/api/recovery/snapshots', {
          method: 'POST',
          body: JSON.stringify({ sObjectType: sObj, name: name || undefined })
        });

        if (res && res.snapshotId) {
          if (createSnapshotFeedback) {
            createSnapshotFeedback.textContent = `Snapshot ${res.snapshotId} created successfully with ${res.recordCount} records.`;
            createSnapshotFeedback.className = 'oauth-feedback oauth-success';
          }
          if (snapshotNameInput) snapshotNameInput.value = '';
          await loadSnapshots();
        } else {
          throw new Error(res ? res.error : 'Unknown error');
        }
      } catch (e) {
        if (createSnapshotFeedback) {
          createSnapshotFeedback.textContent = 'Failed to create snapshot: ' + e.message;
          createSnapshotFeedback.className = 'oauth-feedback oauth-error';
        }
      } finally {
        createSnapshotBtn.disabled = false;
        createSnapshotBtn.textContent = 'Create Snapshot Now';
      }
    });
  }

  async function inspectSnapshotDetails(snapId) {
    try {
      const snap = await sendApiRequest(`/api/recovery/snapshots/${encodeURIComponent(snapId)}`);
      if (snap) {
        if (inspectModalTitle) inspectModalTitle.textContent = `Snapshot: ${snap.name || snapId} (${snap.sObjectType})`;
        if (inspectModalContent) inspectModalContent.textContent = JSON.stringify(snap, null, 2);
        if (snapshotInspectModal) snapshotInspectModal.classList.remove('hidden');
      }
    } catch (e) {
      alert('Failed to fetch snapshot details: ' + e.message);
    }
  }

  if (closeInspectModalBtn) closeInspectModalBtn.addEventListener('click', () => snapshotInspectModal.classList.add('hidden'));
  if (dismissInspectModalBtn) dismissInspectModalBtn.addEventListener('click', () => snapshotInspectModal.classList.add('hidden'));

  async function startSnapshotComparison(snapId) {
    activeComparingSnapshot = snapId;
    if (recoveryWizardCard) {
      recoveryWizardCard.classList.remove('hidden');
      recoveryWizardCard.scrollIntoView({ behavior: 'smooth' });
    }
    if (wizardSnapshotIdBadge) wizardSnapshotIdBadge.textContent = snapId;
    if (recoveryDiffTableBody) {
      recoveryDiffTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:20px; color:#64748b;">Comparing snapshot against live Salesforce state...</td></tr>';
    }

    try {
      const comp = await sendApiRequest('/api/recovery/compare', {
        method: 'POST',
        body: JSON.stringify({ snapshotId: snapId })
      });
      activeComparisonResult = comp;
      renderComparisonResult(comp);
    } catch (e) {
      if (recoveryDiffTableBody) {
        recoveryDiffTableBody.innerHTML = `<tr><td colspan="7" style="text-align:center; padding:16px; color:#ef4444;">Comparison failed: ${escapeHtml(e.message)}</td></tr>`;
      }
    }
  }

  if (closeWizardBtn) {
    closeWizardBtn.addEventListener('click', () => {
      if (recoveryWizardCard) recoveryWizardCard.classList.add('hidden');
      activeComparingSnapshot = null;
      activeComparisonResult = null;
    });
  }

  function renderComparisonResult(comp) {
    if (!comp) return;
    if (compTotalRecords) compTotalRecords.textContent = comp.totalSnapshotRecords || 0;
    if (compMatchingRecords) compMatchingRecords.textContent = comp.matchingRecords || 0;
    if (compDiffRecords) compDiffRecords.textContent = comp.recordsWithDifferences || 0;
    if (compClearedFields) compClearedFields.textContent = comp.clearedFieldsCount || 0;

    let readOnlyCount = 0;
    const diffs = comp.diffs || [];
    diffs.forEach(d => { if (!d.canRestore && d.diffType !== 'UNCHANGED') readOnlyCount++; });
    if (compReadOnlyFields) compReadOnlyFields.textContent = readOnlyCount;

    if (!recoveryDiffTableBody) return;

    if (diffs.length === 0) {
      recoveryDiffTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:16px; color:#15803d; font-weight:600;">All records and fields match live Salesforce state. No differences detected.</td></tr>';
      updateSelectedRestoreCount();
      return;
    }

    recoveryDiffTableBody.innerHTML = diffs.map(d => {
      const diffType = d.diffType || 'UNCHANGED';
      let badgeClass = 'badge-diff-unchanged';
      if (diffType === 'MODIFIED') badgeClass = 'badge-diff-modified';
      else if (diffType === 'CLEARED') badgeClass = 'badge-diff-cleared';
      else if (diffType === 'POPULATED_NEW') badgeClass = 'badge-diff-new';
      else if (diffType === 'MISSING_RECORD') badgeClass = 'badge-diff-missing';

      const canRestore = !!d.canRestore;
      const recIdSafe = escapeHtml(d.recordId || '');
      const fieldNameSafe = escapeHtml(d.fieldName || '');
      const snapValSafe = d.snapshotValue != null ? escapeHtml(String(d.snapshotValue)) : '<em style="color:#94a3b8;">null</em>';
      const liveValSafe = d.currentValue != null ? escapeHtml(String(d.currentValue)) : '<em style="color:#94a3b8;">null</em>';
      const notes = d.reason ? escapeHtml(d.reason) : (canRestore ? 'Ready to restore' : 'Non-restorable');
      const showAdvRec = isAdvancedDetailsEnabled();

      return `
        <tr style="border-bottom:1px solid #f1f5f9;">
          <td style="padding:6px 8px; text-align:center;">
            <input type="checkbox" class="restore-field-check" data-rec-id="${recIdSafe}" data-field-name="${fieldNameSafe}" ${canRestore ? 'checked' : 'disabled'}>
          </td>
          <td style="padding:6px 8px; font-weight:600; color:#1e293b;">
            ${escapeHtml(d.recordName || 'Salesforce Record')}
            <div style="margin-top:2px;">${renderViewInSalesforceLink(d.recordId || '', 'View in Salesforce')}</div>
            ${showAdvRec ? `<code style="font-size:10px; color:#64748b;">(${recIdSafe})</code>` : ''}
          </td>
          <td style="padding:6px 8px; font-weight:500;">
            ${escapeHtml(d.fieldLabel || fieldNameSafe)} ${showAdvRec ? `<code style="font-size:10px; color:#94a3b8;">${fieldNameSafe}</code>` : ''}
          </td>
          <td style="padding:6px 8px; background:#f0fdf4; color:#166534; font-family:monospace; font-size:11px;">
            ${snapValSafe}
          </td>
          <td style="padding:6px 8px; background:#fff7ed; color:#9a3412; font-family:monospace; font-size:11px;">
            ${liveValSafe}
          </td>
          <td style="padding:6px 8px; text-align:center;">
            <span class="${badgeClass}">${diffType}</span>
          </td>
          <td style="padding:6px 8px; font-size:10px; color:${canRestore ? '#16a34a' : '#dc2626'};">
            ${notes}
          </td>
        </tr>
      `;
    }).join('');

    recoveryDiffTableBody.querySelectorAll('.restore-field-check').forEach(chk => {
      chk.addEventListener('change', () => updateSelectedRestoreCount());
    });

    updateSelectedRestoreCount();
  }

  function getSelectedRestorations() {
    const list = [];
    if (!recoveryDiffTableBody) return list;
    recoveryDiffTableBody.querySelectorAll('.restore-field-check:checked').forEach(chk => {
      list.push({
        recordId: chk.getAttribute('data-rec-id'),
        fieldName: chk.getAttribute('data-field-name')
      });
    });
    return list;
  }

  function updateSelectedRestoreCount() {
    const selected = getSelectedRestorations();
    const count = selected.length;
    const txtEl = document.getElementById('selectedRestoreCountText');
    if (txtEl) {
      txtEl.textContent = `${count} field(s) selected for restoration`;
    }
    if (executeRecoveryBtn) {
      executeRecoveryBtn.disabled = (count === 0);
    }
  }

  if (selectAllEligibleBtn) {
    selectAllEligibleBtn.addEventListener('click', () => {
      if (!recoveryDiffTableBody) return;
      recoveryDiffTableBody.querySelectorAll('.restore-field-check:not(:disabled)').forEach(chk => {
        chk.checked = true;
      });
      updateSelectedRestoreCount();
    });
  }

  if (deselectAllBtn) {
    deselectAllBtn.addEventListener('click', () => {
      if (!recoveryDiffTableBody) return;
      recoveryDiffTableBody.querySelectorAll('.restore-field-check').forEach(chk => {
        chk.checked = false;
      });
      updateSelectedRestoreCount();
    });
  }

  if (previewRecoveryBtn) {
    previewRecoveryBtn.addEventListener('click', async () => {
      const selected = getSelectedRestorations();
      if (selected.length === 0) {
        alert('Please select at least one field to restore.');
        return;
      }
      try {
        const plan = await sendApiRequest('/api/recovery/preview', {
          method: 'POST',
          body: JSON.stringify({
            snapshotId: activeComparingSnapshot,
            selectedRestorations: selected
          })
        });
        const eligibleCount = plan.eligibleRestorations ? plan.eligibleRestorations.length : 0;
        const unCount = plan.unsupportedRestorations ? plan.unsupportedRestorations.length : 0;
        alert(`Recovery Plan Preview:\n\n• Snapshot: ${plan.snapshotId}\n• Object: ${plan.sObjectType}\n• Eligible Fields to Restore: ${eligibleCount}\n• Unsupported Fields: ${unCount}\n• Target Org: Active Developer Edition Org\n\nClick "Execute Recovery & Restore" to apply updates.`);
      } catch (e) {
        alert('Preview failed: ' + e.message);
      }
    });
  }

  if (executeRecoveryBtn) {
    executeRecoveryBtn.addEventListener('click', async () => {
      const selected = getSelectedRestorations();
      if (selected.length === 0) {
        alert('Please select at least one field to restore.');
        return;
      }

      if (!confirm(`Are you sure you want to restore ${selected.length} field(s) in Salesforce?\n\nThis will execute live PATCH updates against your Developer Edition org and log a permanent audit record.`)) {
        return;
      }

      executeRecoveryBtn.disabled = true;
      executeRecoveryBtn.textContent = 'Restoring in Salesforce...';
      if (recoveryFeedback) {
        recoveryFeedback.classList.remove('hidden');
        recoveryFeedback.textContent = 'Executing Salesforce REST PATCH updates...';
        recoveryFeedback.className = 'oauth-feedback oauth-info';
      }

      try {
        const res = await sendApiRequest('/api/recovery/execute', {
          method: 'POST',
          body: JSON.stringify({
            snapshotId: activeComparingSnapshot,
            selectedRestorations: selected,
            userConfirmed: true
          })
        });

        if (res && res.success) {
          if (recoveryFeedback) {
            recoveryFeedback.textContent = `Recovery Completed. Restored ${res.restoredFieldsCount} field(s) across ${res.recordsRestoredCount} record(s). Transaction: ${res.transactionId}`;
            recoveryFeedback.className = 'oauth-feedback oauth-success';
          }
          setTimeout(() => {
            if (activeComparingSnapshot) {
              startSnapshotComparison(activeComparingSnapshot);
            }
          }, 1500);
        } else {
          throw new Error(res ? (res.error || 'Recovery failed') : 'No response');
        }
      } catch (e) {
        if (recoveryFeedback) {
          recoveryFeedback.textContent = 'Recovery Execution Error: ' + e.message;
          recoveryFeedback.className = 'oauth-feedback oauth-error';
        }
      } finally {
        executeRecoveryBtn.disabled = false;
        executeRecoveryBtn.textContent = 'Execute Recovery & Restore';
      }
    });
  }

  // Expose Phase 2R & 2R.1/2R.2 functions on window for verification
  window.checkDevTestingStatus = checkDevTestingStatus;
  window.loadSnapshots = loadSnapshots;
  window.startSnapshotComparison = startSnapshotComparison;
  window.inspectSnapshotDetails = inspectSnapshotDetails;
  window.getSelectedRestorations = getSelectedRestorations;
  window.renderLiveDuplicates = renderLiveDuplicates;
  window.openDuplicateWorkspace = openDuplicateWorkspace;
  window.renderWorkspaceComparison = renderWorkspaceComparison;
  window.openMergeProposal = openMergeProposal;
  window.goToWizardStep = goToWizardStep;
  window.loadAuditLogs = loadAuditLogs;

  // Helper for Extension-to-Backend proxying via background.js
  function sendApiRequest(endpoint, options = {}) {
    if (typeof options === 'string') {
      options = { method: options };
    }
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage({
        type: 'API_REQUEST',
        endpoint,
        options
      }, (response) => {
        if (!response) {
          reject(new Error('No response from extension background service worker.'));
        } else if (response.error) {
          // Preserve the full backend payload (status/code/partial-merge details) on the error so
          // callers can surface real Salesforce outcomes instead of a bare message.
          const err = new Error(response.error);
          err.payload = response;
          err.code = response.code || null;
          reject(err);
        } else {
          resolve(response);
        }
      });
    });
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }
});
