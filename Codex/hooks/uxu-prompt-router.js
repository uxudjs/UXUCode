#!/usr/bin/env node

const commands = new Set(['help', 'reframe', 'spec', 'plan', 'build', 'debug', 'test', 'review', 'simplify', 'ship', 'mode', 'audit', 'debt', 'commit', 'compress', 'stats', 'status', 'clean']);
function emit(text) {
  if (!text) return;
  process.stdout.write(JSON.stringify({
    hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: text }
  }));
}
function reject(reason) {
  process.stdout.write(JSON.stringify({ decision: 'block', reason }));
}

// A selector is user text. Only status needs a read-only snapshot from the hook.
function isNativeStatus(prompt) {
  const name = '$uxu-code:status';
  if (prompt === name) return true;
  const prefix = `[${name}](`;
  if (!prompt.startsWith(prefix) || !prompt.endsWith(')')) return false;
  const path = require('node:path');
  const file = path.resolve(__dirname, '../skills/status/SKILL.md');
  const target = prompt.slice(prefix.length, -1);
  return target === file || target === file.replace(/[\\()]/g, '\\$&') ||
    target === file.split(path.sep).join('/');
}

let input = '';
process.stdin.on('data', chunk => { input += chunk; });
process.stdin.on('error', () => process.exit(0));
process.stdin.on('end', () => {
  let prompt = '';
  try { prompt = String(JSON.parse(input.replace(/^\uFEFF/, '')).prompt || '').replace(/^\uFEFF/, '').trim(); }
  catch { return; }

  if (!prompt.startsWith('@')) {
    if (!isNativeStatus(prompt)) return;
    prompt = '@status';
  }

  const [firstLine, ...bodyLines] = prompt.split(/\r?\n/);
  const match = firstLine.match(/^@([a-z-]+)(?:[ \t]+(.*))?$/);
  if (!match) {
    reject('UXUCode rejected invalid command format. Use @<command> or @help.');
    return;
  }

  const command = match[1];
  const args = [(match[2] || '').trim(), bodyLines.join('\n').trim()].filter(Boolean).join('\n');
  if (!commands.has(command)) {
    reject(`UXUCode rejected unknown command "${command}". Use @help.`);
    return;
  }
  if (command === 'clean' && (bodyLines.length > 0 || (args !== '' && args !== 'apply'))) {
    reject('UXUCode clean accepts no argument for preview or exactly apply.');
    return;
  }

  const { readConfig, writeConfig } = require('./hook-state');
  const { policyFor, resolveMode, supportedModes, workflowPolicy } = require('./mode-policy');
  if (command === 'mode') {
    if (bodyLines.length > 0 || !supportedModes.includes(args)) {
      reject(`UXUCode mode requires exactly one of: ${supportedModes.join(', ')}.`);
      return;
    }
    const config = {
      language: 'auto',
      compactReview: true,
      contextCompression: false,
      mcpDescriptionCompression: false,
      ...readConfig(),
      mode: args
    };
    writeConfig(config);
    emit(`UXUCode mode changed to ${args}. ${policyFor(args)}`);
    return;
  }

  const mode = resolveMode(readConfig().mode);
  if (command === 'status') {
    const { statusSnapshot } = require('./uxu-statusline');
    const snapshot = statusSnapshot();
    emit(`Answer this status request directly from the canonical payload below; do not load a skill, call tools, run commands, or inspect files. Canonical UXUCode status payload:\n${snapshot.line}\nCurrent task: ${snapshot.currentTask}\nLast update: ${snapshot.updatedAt}\nOutput the status line verbatim as plain text without Markdown code formatting as the first line; do not rerun or reconstruct it. ${policyFor(mode)} ${workflowPolicy}`);
    return;
  }
  emit(`Route this request to the "${command}" skill with arguments "${args}". ${policyFor(mode)} ${workflowPolicy}`);
});

