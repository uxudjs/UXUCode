#!/usr/bin/env node

const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, '..');
const failures = [];
const fail = (message) => failures.push(message);

function readJson(relativePath) {
  try {
    return JSON.parse(fs.readFileSync(path.join(root, relativePath), 'utf8').replace(/^\uFEFF/, ''));
  } catch (error) {
    fail(`${relativePath}: invalid JSON (${error.message})`);
    return null;
  }
}

function requirePath(relativePath, label = relativePath) {
  if (!fs.existsSync(path.join(root, relativePath))) fail(`${label}: missing (${relativePath})`);
}

requirePath('skills/stats/scripts/compare-usage.js');
requirePath('skills/stats/paired-costs.md');

const manifest = readJson('.claude-plugin/plugin.json');
const marketplace = readJson('.claude-plugin/marketplace.json');
const hooks = readJson('hooks/hooks.json');
const mcp = readJson('.mcp.json');

if (manifest) {
  if (manifest.name !== 'uxu-code') fail('manifest: unexpected plugin name');
  if (manifest.version !== '5.12.2') fail('manifest: expected version 5.12.2');
  if (manifest.skills !== './skills/') fail('manifest: skills must be ./skills/');
  if ('hooks' in manifest) fail('manifest: standard hooks/hooks.json is auto-loaded and must not be declared');
  if (manifest.mcpServers !== './.mcp.json') fail('manifest: mcpServers must be ./.mcp.json');
}
if (marketplace?.name !== 'uxu-code-claude') fail('marketplace: unexpected name');
if (marketplace?.plugins?.[0]?.source !== './') fail('marketplace: plugin source must be ./');
if (marketplace?.plugins?.[0]?.version !== manifest?.version) {
  fail('marketplace: plugin version must match the manifest');
}
if (JSON.stringify(hooks).includes('PLUGIN_ROOT') && !JSON.stringify(hooks).includes('CLAUDE_PLUGIN_ROOT')) {
  fail('hooks: Claude hooks must use CLAUDE_PLUGIN_ROOT');
}

if (JSON.stringify(Object.keys(mcp?.mcpServers || {})) !== '["GPUBackfill"]') fail('MCP: expected GPUBackfill only');
const gpuBackfill = mcp?.mcpServers?.GPUBackfill;
if (gpuBackfill?.type !== 'stdio' || gpuBackfill.command !== 'node' ||
    JSON.stringify(gpuBackfill.args) !== '["${CLAUDE_PLUGIN_ROOT}/mcp/GPUBackfill/server.js"]' ||
    gpuBackfill.cwd !== '${CLAUDE_PLUGIN_ROOT}') fail('MCP: GPUBackfill must start from the Claude plugin root');
for (const file of ['server.js', 'transport.js', 'bootstrap.py', 'worker.py', 'checkpoint.py', 'disk.py']) {
  const relativePath = path.join('mcp', 'GPUBackfill', file);
  requirePath(relativePath);
  if (fs.existsSync(path.join(root, relativePath))) {
    const stat = fs.lstatSync(path.join(root, relativePath));
    if (!stat.isFile() || stat.isSymbolicLink()) fail(`MCP: ${relativePath} must be a regular file`);
  }
}

for (const file of ['CLAUDE.md', 'hooks/hooks.json', 'hooks/hook-state.js', 'hooks/uxu-session-start.js', 'hooks/uxu-prompt-router.js', 'hooks/uxu-subagent-start.js', 'hooks/uxu-statusline.js']) requirePath(file);
for (const file of ['investigator.md', 'builder.md', 'reviewer.md', 'security-reviewer.md', 'test-reviewer.md']) requirePath(path.join('agents', file), 'agent');
for (const file of ['accessibility-checklist.md', 'definition-of-done.md', 'observability-checklist.md', 'orchestration-patterns.md', 'performance-checklist.md', 'security-checklist.md', 'testing-patterns.md']) {
  requirePath(path.join('references', file), 'reference');
}

requirePath('skills/using-uxucode/scripts/one-definition.js');
const skillDirs = fs.readdirSync(path.join(root, 'skills'), { withFileTypes: true })
  .filter((entry) => entry.isDirectory()).map((entry) => entry.name).sort();
const expectedSkills = ['audit', 'build', 'clean', 'commit', 'compress', 'debt', 'debug', 'help', 'implementation-policy', 'mode', 'output-policy', 'plan', 'reframe', 'review', 'ship', 'simplify', 'spec', 'stats', 'status', 'test', 'using-uxucode'].sort();
const names = new Set();
for (const directory of skillDirs) {
  const relativePath = path.join('skills', directory, 'SKILL.md');
  requirePath(relativePath);
  if (!fs.existsSync(path.join(root, relativePath))) continue;
  const content = fs.readFileSync(path.join(root, relativePath), 'utf8');
  const frontmatter = content.match(/^---\r?\n([\s\S]*?)\r?\n---/);
  const name = frontmatter?.[1].match(/^name:\s*(.+)$/m)?.[1]?.trim();
  if (!frontmatter) fail(`${relativePath}: missing YAML frontmatter`);
  if (name !== directory) fail(`${relativePath}: name must match directory`);
  if (names.has(name)) fail(`${relativePath}: duplicate skill name`);
  names.add(name);
}
if (JSON.stringify(skillDirs) !== JSON.stringify(expectedSkills)) fail(`skills: expected ${expectedSkills.join(', ')}, found ${skillDirs.join(', ')}`);

if (hooks) {
  const expected = {
    SessionStart: 'uxu-session-start.js',
    SubagentStart: 'uxu-subagent-start.js',
    UserPromptSubmit: 'uxu-prompt-router.js'
  };
  for (const [event, script] of Object.entries(expected)) {
    const entries = hooks.hooks?.[event] || [];
    const commands = entries.flatMap((entry) => entry.hooks || []);
    if (commands.length !== 1 || !JSON.stringify(commands[0]).includes(script)) fail(`hooks: ${event} must contain exactly ${script}`);
  }
}

if (failures.length) {
  console.error(`Claude validation failed (${failures.length}):`);
  failures.forEach((failure) => console.error(`- ${failure}`));
  process.exit(1);
}
console.log(`Claude validation passed: ${skillDirs.length} skills, native manifest, marketplace, hooks, and GPUBackfill MCP.`);
