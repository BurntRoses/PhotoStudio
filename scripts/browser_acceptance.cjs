// Direct Node entry points share the Python wrapper's disposable-output default.
// A caller-specified output path remains caller-owned on success and failure.
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

async function runAcceptance(main, args = process.argv.slice(2)) {
  const [base = 'http://127.0.0.1:8765', output, ...rest] = args;
  const temporary = output ? null : await fs.mkdtemp(path.join(os.tmpdir(), 'photostudio-browser-'));
  try { return await main([base, output || temporary, ...rest]); }
  finally { if (temporary) await fs.rm(temporary, { recursive: true, force: true }); }
}

module.exports = { runAcceptance };
