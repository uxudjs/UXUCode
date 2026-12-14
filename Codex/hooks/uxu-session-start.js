#!/usr/bin/env node

const { hasCodeGraph, readConfig, readState } = require('./hook-state');
const { codeLookupPolicy, intentPolicy, policyFor, resolveMode, workflowPolicy } = require('./mode-policy');

const config = readConfig();
const mode = resolveMode(config.mode);
const state = readState();
const context = [
  `UXUCode is active in ${mode} mode.`,
  'Optional commands use @<command> only. No aliases.',
  intentPolicy,
  policyFor(mode),
  hasCodeGraph() ? codeLookupPolicy : '',
  workflowPolicy,
  state.currentTask ? `Current task: ${state.currentTask}.` : '',
  state.tests ? `Last recorded tests: ${state.tests}.` : ''
].filter(Boolean).join(' ');

process.stdout.write(JSON.stringify({
  systemMessage: `UXUCODE:${mode.toUpperCase()}`,
  hookSpecificOutput: { hookEventName: 'SessionStart', additionalContext: context }
}));

