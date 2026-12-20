import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { classify, runBrowser } from './retry-launch.mjs';

const rejected = { error: { code: 'EAGAIN' }, pid: 0, status: null, signal: null };
const gone = { pid: 98, status: null, signal: 'SIGTERM' };
const passed = { pid: 99, status: 0, signal: null };
const failed = { pid: 100, status: 7, signal: null };
const ambiguous = { ...rejected, pid: undefined };

function scenario(t, results) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'gf3-retry-launch-test-'));
  t.after(() => fs.rmSync(root, { force: true, recursive: true }));
  const evidence = path.join(root, 'evidence');
  const launch = [];
  const args = ['--project', 'mobile-webkit-iphone-x', '--list'];
  const exit = runBrowser({
    evidence, entry: 'cli.js', args, cwd: root,
    run(executable, argv, options) {
      launch.push({ executable, argv, options });
      assert.ok(results.length, 'attempt budget exhausted');
      return results.shift();
    },
  });
  const receipts = fs.readdirSync(evidence).sort().map(
    (part) => JSON.parse(fs.readFileSync(path.join(evidence, part), 'utf8')),
  );
  for (const call of launch) {
    assert.equal(call.executable, process.execPath);
    assert.deepEqual(call.argv, ['cli.js', 'test', ...args]);
    assert.equal(call.options.cwd, root);
    assert.equal(call.options.shell, false);
  }
  return { exit, receipts, evidence };
}

test('retries an OS refusal exactly once, with identical Playwright arguments', (t) => {
  const trial = scenario(t, [rejected, passed]);
  assert.equal(trial.exit, 0);
  assert.deepEqual(trial.receipts.map((r) => [r.classification, r.processStarted]), [
    ['os-refused-spawn-eagain', false], ['worker-exited-success', true],
  ]);
});
test('a second OS refusal does not lead to a third attempt', (t) => {
  const trial = scenario(t, [rejected, rejected]);
  assert.equal(trial.exit, 1);
  assert.equal(trial.receipts.length, 2);
});
test('normal worker failure, including a lost response after a write, is never replayed', (t) => {
  const trial = scenario(t, [failed]);
  assert.equal(trial.exit, 7);
  assert.equal(trial.receipts.length, 1);
  assert.equal(trial.receipts[0].processStarted, true);
});
test('a failure on the second attempt is retained and cannot greenwash', (t) => {
  const trial = scenario(t, [rejected, failed]);
  assert.equal(trial.exit, 7);
  assert.equal(trial.receipts.length, 2);
});
test('unknown start state or killed subprocess never qualifies', (t) => {
  assert.equal(scenario(t, [ambiguous]).exit, 1);
  assert.equal(scenario(t, [gone]).exit, 1);
  assert.equal(classify({ ...rejected, pid: 1 }), 'worker-failed-no-retry');
});
test('unrelated spawn errors never qualify', (t) => {
  assert.equal(scenario(t, [{ ...rejected, error: { code: 'ENOENT' } }]).exit, 1);
  assert.equal(scenario(t, [{ ...rejected, error: { code: 'EACCES' } }]).exit, 1);
});
test('receipts from a previous invocation cannot be overwritten', (t) => {
  const trial = scenario(t, [passed]);
  assert.throws(() => runBrowser({
    evidence: trial.evidence,
    run: () => assert.fail('workers cannot start with a reused directory'),
  }), { code: 'EEXIST' });
});
