import test from 'node:test';
import assert from 'node:assert/strict';
import { access, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import runner from '../scripts/browser_acceptance.cjs';

test('direct browser entry points remove implicit evidence on success and failure, but keep explicit paths', async () => {
  for (const fail of [false, true]) {
    let root;
    const run = runner.runAcceptance(async args => {
      assert.equal(args[0], 'http://127.0.0.1:8765'); root = args[1];
      await writeFile(join(root, 'evidence.json'), '{}');
      if (fail) throw new Error('acceptance failed');
    }, []);
    if (fail) await assert.rejects(run, /acceptance failed/); else await run;
    await assert.rejects(access(root));
  }
  const root = await mkdtemp(join(tmpdir(), 'photostudio-explicit-'));
  try {
    await runner.runAcceptance(async args => {
      assert.equal(args[2], 'input.png'); await writeFile(join(args[1], 'evidence.json'), '{}');
    }, ['http://127.0.0.1:8765', root, 'input.png']);
    await access(join(root, 'evidence.json'));
  } finally { await rm(root, { recursive: true, force: true }); }
});
