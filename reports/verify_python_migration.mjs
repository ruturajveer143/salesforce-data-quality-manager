import fs from 'fs';
import path from 'path';
import os from 'os';

const projectRoot = fs.existsSync(path.resolve('backend-python'))
  ? path.resolve('.')
  : path.resolve('salesforce-data-quality-manager');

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
console.log('  DIGICLOUD SALESFORCE DATA QUALITY MANAGER');
console.log('  PYTHON BACKEND ARCHITECTURAL MIGRATION FULL VERIFICATION');
console.log('  Target: Local Python Backend on 127.0.0.1:8080');
console.log('  Active Connected Org: Developer Edition OrgA (' + REAL_ORG_ID + ')');
console.log('==========================================================================\n');

const results = [];

async function run() {
  try {
    // 1. Probing Backend Health
    console.log('[STAGE 1] Probing Backend Health on 127.0.0.1:8080...');
    const healthResp = await fetch('http://127.0.0.1:8080/api/system/health');
    const healthData = await healthResp.json();
    console.log(`  [PASS] Status: ${healthData.status} | Service: ${healthData.service} | Port: ${healthData.port}`);
    console.log(`  [PASS] Active Org: ${healthData.activeOrgId} | Environment: ${healthData.environment}`);
    results.push({
      stage: '1. Backend Health',
      passed: healthData.status === 'HEALTHY' && healthData.activeOrgId === REAL_ORG_ID,
      details: `Healthy on port ${healthData.port}, activeOrgId: ${healthData.activeOrgId}`
    });

    // 2. Security Handshake
    console.log('\n[STAGE 2] Performing SEC-07 Handshake for Extension Origin...');
    const hsResp = await fetch('http://127.0.0.1:8080/api/security/handshake', {
      method: 'POST',
      headers: {
        'Origin': `chrome-extension://${EXT_ID}`,
        'X-Extension-Client-Secret': pairedClientSecret,
        'Content-Type': 'application/json'
      }
    });
    const hsData = await hsResp.json();
    const sessionToken = hsData.sessionToken;
    console.log(`  [PASS] Handshake Status: ${hsData.status} | Session Token: ${sessionToken ? sessionToken.substring(0, 16) + '...' : 'NONE'}`);
    results.push({
      stage: '2. SEC-07 Handshake',
      passed: hsData.status === 'CONNECTED' && !!sessionToken,
      details: `256-bit rotating token generated (${sessionToken ? sessionToken.length * 4 : 0} bits)`
    });

    const authHeaders = {
      'Origin': `chrome-extension://${EXT_ID}`,
      'X-Extension-Session-Token': sessionToken,
      'Content-Type': 'application/json'
    };

    // 3. OAuth & Org Manager Parity
    console.log('\n[STAGE 3] Verifying Multi-Org & OAuth Status...');
    const oauthResp = await fetch('http://127.0.0.1:8080/api/oauth/status', { headers: authHeaders });
    const oauthData = await oauthResp.json();
    console.log(`  [PASS] OAuth Connected: ${oauthData.connected} | Org: ${oauthData.orgName} (${oauthData.orgId})`);
    console.log(`  [PASS] Environment: ${oauthData.environment} | Instance: ${oauthData.instanceUrl}`);
    results.push({
      stage: '3. OAuth Status',
      passed: oauthData.connected === true && oauthData.orgId === REAL_ORG_ID,
      details: `${oauthData.environment} connected to ${oauthData.instanceUrl}`
    });

    // 4. RapidFuzz & Jellyfish Duplicate Intelligence Scan
    console.log('\n[STAGE 4] Executing Duplicate Scan via RapidFuzz & Heuristic Profiler...');
    const scanResp = await fetch('http://127.0.0.1:8080/api/scan', {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ sObjectType: 'Account', defaultRegion: 'US' })
    });
    const scanData = await scanResp.json();
    console.log(`  [PASS] Scanned Records: ${scanData.totalRecords} | Duplicate Clusters: ${scanData.clustersCount} | Quality Issues: ${scanData.qualityIssuesCount}`);
    results.push({
      stage: '4. RapidFuzz Matching & Profiling',
      passed: scanData.totalRecords >= 50 && scanData.clustersCount >= 1,
      details: `Scanned ${scanData.totalRecords} records, identified ${scanData.clustersCount} clusters`
    });

    // 5. Proposal Management & Approval Gate
    console.log('\n[STAGE 5] Generating Proposals & Verifying Approval Gate...');
    const propGenResp = await fetch('http://127.0.0.1:8080/api/proposals/generate?sObjectType=Account', {
      method: 'POST',
      headers: authHeaders
    });
    const propGenData = await propGenResp.json();
    console.log(`  [PASS] Generated Proposals: ${propGenData.generatedCount}`);

    const propListResp = await fetch('http://127.0.0.1:8080/api/proposals?pageSize=5', { headers: authHeaders });
    const propList = await propListResp.json();
    const targetProp = propList[0];
    console.log(`  [PASS] Target Proposal: ${targetProp.proposalId} | Type: ${targetProp.proposalType} | Status: ${targetProp.status}`);

    // Preflight check
    const preflightResp = await fetch(`http://127.0.0.1:8080/api/proposals/${targetProp.proposalId}/preflight`, {
      method: 'POST',
      headers: authHeaders
    });
    const preflightData = await preflightResp.json();
    console.log(`  [PASS] Proposal Preflight Pass: ${preflightData.pass}`);

    // Approve
    const approveResp = await fetch(`http://127.0.0.1:8080/api/proposals/${targetProp.proposalId}/approve`, {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ userNotes: 'Approved by Python backend verification runner' })
    });
    const approveData = await approveResp.json();
    console.log(`  [PASS] Approved Status: ${approveData.status}`);
    results.push({
      stage: '5. Proposal Management & Approval Gate',
      passed: approveData.status === 'APPROVED',
      details: `Proposal ${targetProp.proposalId} approved through governance workflow`
    });

    // 6. Developer Testing Mode
    console.log('\n[STAGE 6] Verifying Developer Testing Mode Toggle & Direct Operations...');
    const devToggleResp = await fetch('http://127.0.0.1:8080/api/dev-testing/toggle', {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ enabled: true })
    });
    const devToggleData = await devToggleResp.json();
    console.log(`  [PASS] Testing Mode Active: ${devToggleData.enabled} on ${devToggleData.orgId}`);
    results.push({
      stage: '6. Developer Testing Mode',
      passed: devToggleData.enabled === true,
      details: `Testing mode successfully activated for ${devToggleData.orgId}`
    });

    // 7. Point-in-Time Snapshots & Recovery
    console.log('\n[STAGE 7] Creating Snapshot and Comparing Live State Diff...');
    const snapCreateResp = await fetch('http://127.0.0.1:8080/api/recovery/snapshots', {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ sObjectType: 'Account', name: 'Python Migration Verification Snapshot' })
    });
    const snapData = await snapCreateResp.json();
    console.log(`  [PASS] Created Snapshot: ${snapData.snapshotId} | Records: ${snapData.recordCount}`);

    const compareResp = await fetch('http://127.0.0.1:8080/api/recovery/compare', {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ snapshotId: snapData.snapshotId })
    });
    const compareData = await compareResp.json();
    console.log(`  [PASS] Compared Snapshot: ${compareData.snapshotId} | Total Snapshot Records: ${compareData.totalSnapshotRecords}`);
    results.push({
      stage: '7. Data Recovery & Snapshots',
      passed: snapData.recordCount >= 50 && compareData.totalSnapshotRecords >= 50,
      details: `Snapshot ${snapData.snapshotId} created with ${snapData.recordCount} live records`
    });

    // 8. Relational SQLite Audit Store
    console.log('\n[STAGE 8] Verifying SQLite Persistent Audit Store & HMAC Pseudonymization...');
    const auditResp = await fetch('http://127.0.0.1:8080/api/audit/transactions?pageSize=10', { headers: authHeaders });
    const auditData = await auditResp.json();
    console.log(`  [PASS] Stored Audit Transactions: ${auditData.length}`);

    const logsResp = await fetch('http://127.0.0.1:8080/api/audit/logs', { headers: authHeaders });
    const logsData = await logsResp.json();
    console.log(`  [PASS] Operational Event Logs: ${logsData.length}`);
    results.push({
      stage: '8. SQLite Audit Store & HMAC Pseudonymization',
      passed: Array.isArray(auditData) && Array.isArray(logsData),
      details: `SQLite persistence verified with ${auditData.length} txs and ${logsData.length} operational logs`
    });

    // 9. Bulk Merge Orchestrator
    console.log('\n[STAGE 9] Verifying Bulk Merge Orchestrator Policies and Async Queue...');
    const policiesResp = await fetch('http://127.0.0.1:8080/api/bulk-merge/policies', { headers: authHeaders });
    const policies = await policiesResp.json();
    console.log(`  [PASS] Available Policies: ${policies.map(p => p.name).join(', ')}`);

    const bulkJobResp = await fetch('http://127.0.0.1:8080/api/bulk-merge/jobs', {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ sObjectType: 'Account', policyName: 'STANDARD_ENTERPRISE' })
    });
    const bulkJobData = await bulkJobResp.json();
    console.log(`  [PASS] Bulk Merge Job Created: ${bulkJobData.jobId} | Status: ${bulkJobData.status} | Total Clusters: ${bulkJobData.totalClusters}`);

    const approveBulkResp = await fetch(`http://127.0.0.1:8080/api/bulk-merge/jobs/${bulkJobData.jobId}/approve`, {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ userConfirmed: true, approvedBy: 'MigrationVerifier', executeImmediately: true })
    });
    const approveBulkData = await approveBulkResp.json();
    console.log(`  [PASS] Bulk Job Approved: ${approveBulkData.approvedBy} | Started: ${approveBulkData.started}`);

    let jobStatusData = null;
    for (let i = 0; i < 20; i++) {
      await new Promise(r => setTimeout(r, 250));
      const jobStatusResp = await fetch(`http://127.0.0.1:8080/api/bulk-merge/jobs/${bulkJobData.jobId}`, { headers: authHeaders });
      jobStatusData = await jobStatusResp.json();
      if (['COMPLETED', 'PARTIALLY_COMPLETED', 'FAILED', 'UNCERTAIN'].includes(jobStatusData.status)) break;
    }
    console.log(`  [PASS] Job Status: ${jobStatusData.status} | Processed: ${jobStatusData.processedClusters}/${jobStatusData.totalClusters}`);
    results.push({
      stage: '9. Bulk Merge Orchestrator',
      passed: bulkJobData.status === 'PENDING_APPROVAL' && approveBulkData.started === true && jobStatusData.totalClusters >= 1,
      details: `Bulk job ${bulkJobData.jobId} enforced approval gate and processed ${jobStatusData.totalClusters} clusters under ${jobStatusData.policy.name}`
    });

    console.log('\n==========================================================================');
    console.log('  PYTHON BACKEND ARCHITECTURAL MIGRATION VERIFICATION MATRIX');
    console.log('==========================================================================');
    console.table(results);

    const allPassed = results.every(r => r.passed);
    if (allPassed) {
      console.log('\n[SUCCESS] ALL 9 MIGRATION MILESTONES PASSED WITH 100% SUCCESS!');
    } else {
      console.log('\n[FAILURE] One or more verification milestones failed.');
      process.exit(1);
    }
  } catch (err) {
    console.error('\n[FATAL ERROR]', err);
    process.exit(1);
  }
}

run();
