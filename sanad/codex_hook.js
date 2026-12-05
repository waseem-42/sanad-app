// Codex hook -> Sanad hub. Usage (in ~/.codex/hooks.json):
//   node "C:/Projects/Sanad/sanad/codex_hook.js" "/api/agent-event?src=codex"
// Codex on Windows runs hook commands through PowerShell, where the curl one-liner used for
// Claude Code (`--data-binary @-` ... `|| exit 0`) is a parse error, so every hook "failed".
// This forwards the hook JSON (stdin) to the hub, gives up after 2 s and always exits 0.
const http = require('http');

const path = process.argv[2] || '/api/agent-event?src=codex';
const done = () => process.exit(0);
setTimeout(done, 2500).unref();

const chunks = [];
process.stdin.on('data', (c) => chunks.push(c));
process.stdin.on('error', done);
process.stdin.on('end', () => {
  const body = Buffer.concat(chunks);
  try {
    const req = http.request({
      host: '127.0.0.1', port: 8765, method: 'POST', path,
      headers: { 'Content-Type': 'application/json', 'Content-Length': body.length },
      timeout: 2000,
    }, (res) => { res.resume(); res.on('end', done); });
    req.on('timeout', () => { req.destroy(); done(); });
    req.on('error', done);
    req.end(body);
  } catch { done(); }
});
