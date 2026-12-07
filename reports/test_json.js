const snap = {
  snapshotId: 'SNAP-20261127-044704-ACCOUNT',
  orgId: '00Dak000018GKPAEA4',
  sObjectType: 'Account',
  name: 'Pre-Merge Testing Mode Backup',
  createdAt: '2026-11-27T04:47:04.123Z',
  recordCount: 84,
  selectedFields: ['Id', 'Name'],
  records: {}
};
const json = JSON.stringify(snap);
console.log('JSON:', json);

function extractJsonField(json, field) {
    if (json == null) return null;
    let pattern = '"' + field + '":';
    let idx = json.indexOf(pattern);
    if (idx == -1) return null;
    let start = idx + pattern.length;
    while (start < json.length && /\s/.test(json.charAt(start))) start++;
    if (start >= json.length) return null;

    if (json.charAt(start) == '"') {
        let end = json.indexOf('"', start + 1);
        while (end != -1 && json.charAt(end - 1) == '\\') {
            end = json.indexOf('"', end + 1);
        }
        if (end != -1) return json.substring(start + 1, end);
    } else {
        let end = start;
        while (end < json.length && json.charAt(end) != ',' && json.charAt(end) != '}' && json.charAt(end) != ']') end++;
        return json.substring(start, end).trim();
    }
    return null;
}

console.log('snapshotId:', extractJsonField(json, 'snapshotId'));
console.log('orgId:', extractJsonField(json, 'orgId'));
console.log('sObjectType:', extractJsonField(json, 'sObjectType'));
console.log('name:', extractJsonField(json, 'name'));
console.log('createdAt:', extractJsonField(json, 'createdAt'));
console.log('recordCount:', extractJsonField(json, 'recordCount'));
