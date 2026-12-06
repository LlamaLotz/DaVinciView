#!/usr/bin/env node
// Cross-platform launcher for the Nexus master MCP server.
// Windows: Freecode runs on Windows but the MCP lives in WSL, so bridge via wsl.exe.
// Linux (incl. WSL OpenCode): run the server directly.
// stdio is inherited so the MCP transport pipes straight through to the child.
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';

const ENTRY = '/home/shiva/projects/Nexus/services/master-mcp/dist/index.js';

// Prefer an explicit override, then known nvm installs, then bare `node` on PATH.
const NODE_CANDIDATES = [
  process.env.NEXUS_NODE,
  '/home/shiva/.nvm/versions/node/v24.21.0/bin/node',
].filter(Boolean);
const NODE = NODE_CANDIDATES.find((p) => existsSync(p)) || 'node';

const env = {
  ...process.env,
  NEXUS_ORCHESTRATOR_URL: process.env.NEXUS_ORCHESTRATOR_URL || 'http://127.0.0.1:7400',
};

if (!existsSync(ENTRY) && process.platform !== 'win32') {
  process.stderr.write(`nexus-mcp launcher: server entry not found at ${ENTRY}\n`);
  process.exit(1);
}

const child =
  process.platform === 'win32'
    ? spawn('C:\\Windows\\System32\\wsl.exe', ['-d', 'Ubuntu-24.04', '--', NODE, ENTRY], {
        stdio: 'inherit',
        env,
      })
    : spawn(NODE, [ENTRY], { stdio: 'inherit', env });

child.on('error', (err) => {
  process.stderr.write(`nexus-mcp launcher error: ${err.message}\n`);
  process.exit(1);
});
child.on('exit', (code, signal) => process.exit(code ?? (signal ? 1 : 0)));

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => child.kill(sig));
}
