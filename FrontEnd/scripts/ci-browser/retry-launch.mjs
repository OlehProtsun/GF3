import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const cli = fileURLToPath(import.meta.url);

// Only an OS refusal before the child exists is retryable. Neither the child
// nor anything it printed can request another run or a different test scope.
export function classify(result) {
  if (
    result?.error?.code === 'EAGAIN' &&
    result.pid === 0 &&
    result.status === null &&
    result.signal === null
  ) return 'os-refused-spawn-eagain';
  if (!result?.error && !result?.signal && result?.status === 0 && result.pid > 0) {
    return 'worker-exited-success';
  }
  return 'worker-failed-no-retry';
}

export function runBrowser({ entry, args, evidence, cwd, run = spawnSync }) {
  // A new exclusive evidence directory is a precondition. Do not overwrite
  // a previous attempt, and never reconstruct a success from an incomplete log.
  fs.mkdirSync(evidence);
  for (let attempt = 1; attempt <= 2; attempt++) {
    const result = run(process.execPath, [entry, 'test', ...args], {
      cwd,
      env: process.env,
      stdio: 'inherit',
      shell: false,
    });
    const classification = classify(result);
    const record = {
      version: 1,
      attempt,
      classification,
      processStarted: Number.isInteger(result?.pid) && result.pid > 0,
      exitCode: Number.isInteger(result?.status) ? result.status : null,
      signal: typeof result?.signal === 'string' ? result.signal : null,
    };
    fs.writeFileSync(
      path.join(evidence, 'attempt-' + attempt + '.json'),
      JSON.stringify(record) + '\n',
      { flag: 'wx' },
    );
    if (classification === 'worker-exited-success') return 0;
    if (classification !== 'os-refused-spawn-eagain' || attempt === 2) {
      return record.exitCode > 0 && record.exitCode <= 125 ? record.exitCode : 1;
    }
  }
  return 1;
}

if (process.argv[1] && path.resolve(process.argv[1]) === cli) {
  try {
    const [evidence, separator, ...args] = process.argv.slice(2);
    if (!evidence || separator !== '--' || !args.length) {
      throw new Error('usage: node retry-launch.mjs <new-evidence-dir> -- <playwright-test-args>');
    }
    const require = createRequire(import.meta.url);
    const entry = require.resolve('@playwright/test/cli');
    process.exitCode = runBrowser({
      entry, args, evidence: path.resolve(evidence), cwd: process.cwd(),
    });
  } catch (error) {
    console.error('Browser launch stopped:', error.message);
    process.exitCode = 1;
  }
}
