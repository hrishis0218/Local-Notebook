const test = require('node:test');
const assert = require('node:assert/strict');
const html = require('node:fs').readFileSync('index.html', 'utf8');
const classify = require('node:vm').runInNewContext(
  html.match(/function classifyImport\(file\) \{[\s\S]*?\n\}/)[0] + '\nclassifyImport'
);
test('skip repository internals and unsupported files before upload', () => {
  for (const path of ['project/.git/objects/ff/123', '.git/config.txt', 'x\\.git\\a.md', 'a.jpg']) {
    assert.equal(classify({name:path.split('/').pop(), webkitRelativePath:path}).state, 'Skipped');
  }
  for (const name of ['report.PDF', 'notes.md', 'data.xlsx', 'test.html']) {
    assert.equal(classify({name}).state, 'Queued');
  }
});
