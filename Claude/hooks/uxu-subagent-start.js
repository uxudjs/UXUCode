#!/usr/bin/env node

const { hasCodeGraph, readConfig } = require('./hook-state');
const { codeLookupPolicy, policyFor, resolveMode, workflowPolicy } = require('./mode-policy');

const mode = resolveMode(readConfig().mode);
const context = [policyFor(mode), hasCodeGraph() ? codeLookupPolicy : '', workflowPolicy].filter(Boolean).join(' ');

process.stdout.write(JSON.stringify({
  hookSpecificOutput: {
    hookEventName: 'SubagentStart',
    additionalContext: context
  }
}));

