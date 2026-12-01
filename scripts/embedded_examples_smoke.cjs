// Compatibility entry: samples now use the shared library command workspace.
const { runAcceptance } = require('./browser_acceptance.cjs');
const { main } = require('./library_workspace_smoke.cjs');
if (require.main === module) runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
module.exports = { main };
