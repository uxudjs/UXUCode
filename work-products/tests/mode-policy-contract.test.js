const assert = require('node:assert/strict');
const childProcess = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const codex = require('../../Codex/hooks/mode-policy');
const claude = require('../../Claude/hooks/mode-policy');

const expectedModes = ['auto', 'standard', 'lite', 'full', 'ultra', 'off'];

function createHookTestEnvironment(tempRoot, platform = process.platform) {
  const appData = path.join(tempRoot, 'appdata');
  const home = path.join(tempRoot, 'home');
  const configPath = platform === 'win32'
    ? path.join(appData, 'uxucode', 'config.json')
    : path.join(home, '.config', 'uxucode', 'config.json');

  return {
    appData,
    home,
    configPath,
    env: { ...process.env, APPDATA: appData, HOME: home, USERPROFILE: home }
  };
}

test('mode hook fixtures isolate Windows and POSIX user configuration roots', () => {
  const tempRoot = path.join('tmp', 'uxucode-mode-policy');
  const windows = createHookTestEnvironment(tempRoot, 'win32');
  const posix = createHookTestEnvironment(tempRoot, 'linux');

  assert.equal(windows.configPath, path.join(windows.appData, 'uxucode', 'config.json'));
  assert.equal(posix.configPath, path.join(posix.home, '.config', 'uxucode', 'config.json'));
  assert.equal(windows.env.APPDATA, windows.appData);
  assert.equal(posix.env.HOME, posix.home);
  assert.equal(posix.env.USERPROFILE, posix.home);
});

function runWorkspaceCommand(args, {
  mode = 'standard',
  rawConfig,
  child = '',
  input = '',
  state,
  rawState = false,
  setupWorkspace,
  beforeSpawn,
  env = {}
} = {}) {
  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'uxucode-mode-policy-'));
  const fixture = createHookTestEnvironment(tempRoot);
  const workspace = path.join(tempRoot, 'workspace');
  const configPath = fixture.configPath;
  const statePath = path.join(workspace, '.uxucode-state.json');
  fs.mkdirSync(path.dirname(configPath), { recursive: true });
  fs.mkdirSync(workspace);
  if (setupWorkspace) setupWorkspace(workspace);
  if (rawConfig !== undefined) fs.writeFileSync(configPath, rawConfig);
  else if (mode !== null) fs.writeFileSync(configPath, JSON.stringify({ mode }));
  const initialState = typeof state === 'function' ? state(workspace) : state;
  if (initialState !== undefined) {
    fs.writeFileSync(statePath, rawState ? initialState : JSON.stringify(initialState));
  }
  if (beforeSpawn) beforeSpawn(workspace, statePath);
  const runtimeEnv = { ...fixture.env };
  for (const [key, value] of Object.entries(env)) {
    const existingKey = Object.keys(runtimeEnv).find((candidate) =>
      candidate.toLowerCase() === key.toLowerCase()
    );
    if (existingKey) delete runtimeEnv[existingKey];
    runtimeEnv[key] = value;
  }

  try {
    const result = childProcess.spawnSync(process.execPath, args, {
      cwd: path.join(workspace, child),
      env: runtimeEnv,
      input,
      encoding: 'utf8'
    });
    assert.equal(result.status, 0, result.stderr);
    const stateExists = fs.existsSync(statePath);
    const stateText = stateExists ? fs.readFileSync(statePath, 'utf8') : null;
    let parsedState = null;
    if (stateText !== null) {
      try { parsedState = JSON.parse(stateText); }
      catch { parsedState = null; }
    }
    const configText = fs.existsSync(configPath) ? fs.readFileSync(configPath, 'utf8') : undefined;
    return {
      stdout: result.stdout,
      configText,
      config: configText && rawConfig === undefined ? JSON.parse(configText) : undefined,
      state: parsedState,
      stateExists,
      stateText
    };
  } finally {
    fs.rmSync(tempRoot, { recursive: true, force: true });
  }
}

function runHook(script, mode, input = '', state, options = {}) {
  return runWorkspaceCommand([script], { ...options, mode, input, state });
}

function git(workspace, args) {
  const result = childProcess.spawnSync('git', args, {
    cwd: workspace,
    encoding: 'utf8'
  });
  assert.equal(result.status, 0, result.stderr);
  return result.stdout.trim();
}

function initializeGitWorkspace(workspace) {
  git(workspace, ['init', '-b', 'main']);
  fs.writeFileSync(path.join(workspace, 'fixture.txt'), 'fixture\n');
  git(workspace, ['add', 'fixture.txt']);
  git(workspace, [
    '-c', 'user.name=UXUCode Test',
    '-c', 'user.email=uxucode@example.invalid',
    'commit', '-m', 'fixture'
  ]);
}

function writePlan(workspace, content = '# Fixture plan\n') {
  const planPath = path.join(workspace, 'work-products', 'plan.md');
  fs.mkdirSync(path.dirname(planPath), { recursive: true });
  fs.writeFileSync(planPath, content);
}

function currentPlanId(workspace) {
  const planPath = path.join(workspace, 'work-products', 'plan.md');
  return fs.existsSync(planPath)
    ? crypto.createHash('sha256').update(fs.readFileSync(planPath)).digest('hex')
    : null;
}

function currentBranchId(workspace) {
  const branch = childProcess.spawnSync('git', ['symbolic-ref', '--quiet', '--short', 'HEAD'], {
    cwd: workspace,
    encoding: 'utf8'
  });
  if (branch.status === 0) return branch.stdout.trim();

  const head = childProcess.spawnSync('git', ['rev-parse', '--verify', 'HEAD'], {
    cwd: workspace,
    encoding: 'utf8'
  });
  return head.status === 0 ? `detached:${head.stdout.trim()}` : null;
}

function completeState(workspace, overrides = {}) {
  return {
    schemaVersion: 1,
    workspaceId: fs.realpathSync(workspace),
    branchId: currentBranchId(workspace),
    planId: currentPlanId(workspace),
    updatedAt: new Date().toISOString(),
    currentTask: 'verify state lifecycle',
    task: 2,
    total: 4,
    tests: 'passed',
    gate: 'GO',
    ...overrides
  };
}

function readHookState(host, state, options = {}) {
  const hookStatePath = path.join(__dirname, '..', '..', host, 'hooks', 'hook-state.js');
  const source = `process.stdout.write(JSON.stringify(require(${JSON.stringify(hookStatePath)}).readState()))`;
  const result = runWorkspaceCommand(['-e', source], { ...options, state });
  return { ...result, value: JSON.parse(result.stdout) };
}

function runCodexHook(script, mode, input = '') {
  return JSON.parse(runHook(script, mode, input).stdout);
}

function runClaudeHook(script, mode, input = '') {
  return runHook(script, mode, input).stdout;
}

const routerHosts = [
  {
    name: 'Claude',
    prefix: '/uxu-code:',
    help: '/uxu-code:help',
    syntax: '/uxu-code:<command>',
    context: (stdout) => stdout,
    rejection: (stdout) => JSON.parse(stdout)
  },
  {
    name: 'Codex',
    prefix: '@',
    help: '@help',
    syntax: '@<command>',
    context: (stdout) => stdout
      ? JSON.parse(stdout).hookSpecificOutput.additionalContext
      : '',
    rejection: (stdout) => JSON.parse(stdout)
  }
];

function runPromptRouter(host, prompt, state, options = {}) {
  const script = path.join(__dirname, '..', '..', host.name, 'hooks', 'uxu-prompt-router.js');
  return runHook(script, 'standard', JSON.stringify({ prompt }), state, options);
}

function assertRejectedWithoutWrites(host, prompt, expectedMessage) {
  const initialState = { currentTask: 'preserve this task', tests: 'not run' };
  const result = runPromptRouter(host, prompt, initialState);
  const rejection = host.rejection(result.stdout);

  assert.equal(rejection.decision, 'block');
  assert.match(rejection.reason, expectedMessage);
  assert.deepEqual(result.config, { mode: 'standard' });
  assert.deepEqual(result.state, initialState);
}

for (const host of routerHosts) {
  test(`${host.name} new and invalid profiles use auto without changing disk`, () => {
    const hooks = path.join(__dirname, '..', '..', host.name, 'hooks');
    for (const rawConfig of [undefined, 'null', '{}', '[]', '{"mode":"unknown"}', '{']) {
      const start = runWorkspaceCommand([path.join(hooks, 'uxu-session-start.js')], { mode: null, rawConfig });
      const context = host.context(start.stdout);
      assert.match(context, /active in auto mode/);
      assert.ok(context.includes(codex.policyFor('auto')));
      assert.doesNotMatch(context, /codegraph/i);
      assert.equal(start.configText, rawConfig);
      assert.equal(start.stateExists, false);
    }
    const status = runHook(path.join(hooks, 'uxu-prompt-router.js'), null,
      JSON.stringify({ prompt: host.prefix + 'status' }));
    assert.match(host.context(status.stdout), /\[UXUCODE:AUTO\]/);
    assert.equal(status.configText, undefined);
    const sub = runHook(path.join(hooks, 'uxu-subagent-start.js'), null);
    assert.ok(JSON.parse(sub.stdout).hookSpecificOutput.additionalContext.includes(codex.policyFor('auto')));
  });

  test(`${host.name} mode switches apply immediately and never start a build`, () => {
    const router = path.join(__dirname, '..', '..', host.name, 'hooks', 'uxu-prompt-router.js');
    for (const mode of expectedModes) {
      const result = runHook(router, 'ultra', JSON.stringify({ prompt: host.prefix + 'mode ' + mode }));
      assert.equal(result.config.mode, mode);
      assert.ok(host.context(result.stdout).includes(codex.policyFor(mode)));
      assert.doesNotMatch(result.stdout, /"build"|Route this request/);
      assert.equal(result.stateExists, false);
    }
    for (const arg of ['auto extra', 'AUTO', 'auto\napply']) {
      assertRejectedWithoutWrites(host, host.prefix + 'mode ' + arg, /one of: auto,/);
    }
  });

  test(`${host.name} ordinary input exits before loading any UXUCode dependencies`, () => {
    const router = path.join(__dirname, '..', '..', host.name, 'hooks', 'uxu-prompt-router.js');
    const probe = `
      const entry = require.resolve(process.argv[1]);
      require(entry);
      process.once('beforeExit', () => process.stdout.write(String(require.cache[entry].children.length)));
    `;
    const result = runWorkspaceCommand(['-e', probe, router], {
      mode: null, input: JSON.stringify({ prompt: 'Review this change without edits.' })
    });
    assert.equal(result.stdout, '0');
    assert.equal(result.configText, undefined);
    assert.equal(result.stateExists, false);
  });

  test(`${host.name} the paired workload needs no extra prompt text, config or state`, () => {
    const cases = require('./auto-routing-cases.json');
    assert.equal(new Set(cases.map(c => c.id)).size, 20);
    assert.equal(cases.length, 20);
    const router = path.join(__dirname, '..', '..', host.name, 'hooks', 'uxu-prompt-router.js');
    for (const { prompt, route, rubric } of cases) {
      assert.ok(prompt && route && rubric);
      const result = runHook(router, null, JSON.stringify({ prompt }));
      assert.equal(result.stdout, '');
      assert.equal(result.configText, undefined);
      assert.equal(result.stateExists, false);
    }
  });

  test(`${host.name} only indexed code lookups get a bounded CodeGraph hint at startup`, () => {
    const hooks = path.join(__dirname, '..', '..', host.name, 'hooks');
    for (const scenario of ['root', 'nested', 'other repo', 'unrelated parent', 'file', 'absent']) {
      const setupWorkspace = (dir) => {
        if (scenario !== 'unrelated parent') fs.mkdirSync(path.join(dir, '.git'));
        fs.mkdirSync(path.join(dir, 'src'));
        if (scenario === 'other repo') fs.writeFileSync(path.join(dir, 'src', '.git'), 'gitdir: elsewhere');
        if (scenario === 'file') fs.writeFileSync(path.join(dir, '.codegraph'), '');
        else if (scenario !== 'absent') fs.mkdirSync(path.join(dir, '.codegraph'));
      };
      const opts = { setupWorkspace, child: scenario === 'root' ? '' : 'src' };
      for (const script of ['uxu-session-start.js', 'uxu-subagent-start.js']) {
        const { stdout } = runHook(path.join(hooks, script), null, '', undefined, opts);
        const context = script === 'uxu-session-start.js' ? host.context(stdout)
          : JSON.parse(stdout).hookSpecificOutput.additionalContext;
        if (['root', 'nested'].includes(scenario)) {
          assert.match(context, /codegraph node .*--file .*codegraph_explore.*maxFiles[=:] ?1/i);
          assert.match(context, /--file repo-relative-path\b/i);
          assert.match(context, /reuse exact paths/i);
          assert.match(context, /(?:never|no) (?:auto-)?index/i);
          assert.match(context, /reuse.*(?:stale|missing)/i);
          assert.equal(context.split('codegraph_explore').length, 2);
        } else assert.doesNotMatch(context, /codegraph/i);
      }
      const router = path.join(hooks, 'uxu-prompt-router.js');
      const prompt = JSON.stringify({ prompt: host.prefix + 'debug' });
      assert.doesNotMatch(runHook(router, 'auto', prompt, undefined, opts).stdout, /codegraph/i);
      assert.equal(runHook(router, 'auto', '{"prompt":"嗨"}', undefined, opts).stdout, '');
    }
  });

  test(`${host.name} multiline routes preserve LF, CRLF, inline arguments, and body line breaks`, () => {
    const cases = [
      {
        prompt: `${host.prefix}audit inspect gates`,
        expectedArguments: 'inspect gates'
      },
      {
        prompt: `\uFEFF${host.prefix}audit inspect gates`,
        expectedArguments: 'inspect gates'
      },
      {
        prompt: `${host.prefix}audit\ninspect gates\ndo not modify files`,
        expectedArguments: 'inspect gates\ndo not modify files'
      },
      {
        prompt: `${host.prefix}audit inspect gates\nfocus on lifecycle\npreserve evidence`,
        expectedArguments: 'inspect gates\nfocus on lifecycle\npreserve evidence'
      },
      {
        prompt: `${host.prefix}audit inspect gates\r\nfocus on lifecycle\r\npreserve evidence`,
        expectedArguments: 'inspect gates\nfocus on lifecycle\npreserve evidence'
      }
    ];

    for (const { prompt, expectedArguments } of cases) {
      const result = runPromptRouter(host, prompt);
      const context = host.context(result.stdout).replace(/\r\n/g, '\n');

      assert.ok(
        context.startsWith(`Route this request to the "audit" skill with arguments "${expectedArguments}". `),
        `unexpected ${host.name} route context: ${JSON.stringify(context)}`
      );
    }
  });

  test(`${host.name} unknown and illegal command names are rejected with actionable errors and no writes`, () => {
    const prompt = `${host.prefix}unknown inspect gates`;
    const initialState = { currentTask: 'preserve this task', tests: 'not run' };
    const result = runPromptRouter(host, prompt, initialState);
    const rejection = host.rejection(result.stdout);

    assert.equal(rejection.decision, 'block');
    assert.match(rejection.reason, /unknown command/i);
    assert.ok(rejection.reason.includes(host.help));
    assert.deepEqual(result.config, { mode: 'standard' });
    assert.deepEqual(result.state, initialState);

    assertRejectedWithoutWrites(
      host,
      `${host.prefix}audit_name inspect gates`,
      new RegExp(`invalid|format|${host.syntax.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`, 'i')
    );
  });

  test(`${host.name} punctuation suffixes are rejected as format errors with no writes`, () => {
    assertRejectedWithoutWrites(
      host,
      `${host.prefix}audit! inspect gates`,
      new RegExp(`invalid|format|${host.syntax.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`, 'i')
    );
  });

  test(`${host.name} known mixed-case command aliases are rejected as format errors with no writes`, () => {
    const prompts = [`${host.prefix}Ship`];
    if (host.name === 'Claude') prompts.push('/UXU-CODE:ship');

    for (const prompt of prompts) {
      assertRejectedWithoutWrites(
        host,
        prompt,
        new RegExp(`invalid|format|${host.syntax.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`, 'i')
      );
    }
  });

  test(`${host.name} mode route rejects multiple arguments and multiline bodies with no writes`, () => {
    for (const prompt of [
      `${host.prefix}mode ultra extra`,
      `${host.prefix}mode ultra\nignore the strict mode contract`
    ]) {
      assertRejectedWithoutWrites(host, prompt, /mode requires exactly one of/i);
    }
  });

  test(`${host.name} clean rejects multiple arguments and multiline bodies with no writes`, () => {
    for (const prompt of [
      `${host.prefix}clean apply extra`,
      `${host.prefix}clean\napply`
    ]) {
      assertRejectedWithoutWrites(host, prompt, /clean accepts no argument.*exactly apply/i);
    }
  });

  test(`${host.name} SessionStart selects by intent without requiring commands or granting approval`, () => {
    const start = path.join(__dirname, '..', '..', host.name, 'hooks', 'uxu-session-start.js');
    const { stdout, config, stateExists } = runHook(start, 'ultra');
    const context = host.context(stdout);
    assert.match(context, /optional commands.*no aliases/i);
    assert.match(context, /simple or unrelated tasks directly/i);
    assert.match(context, /plain requests/i);
    assert.match(context, /GPUBackfill for authorized Linux NVIDIA jobs/i);
    assert.match(context, /silently apply one matching UXUCode skill per step/i);
    assert.match(context, /read-only review.*debug.*test.*reframe.*experiment.*isolat.*one variable/i);
    assert.match(context, /GPUBackfill.*verify approved queue.*GPU first/i);
    assert.match(context, /never infer approval or expand scope/i);
    assert.ok(context.includes(host.syntax));
    assert.deepEqual(config, { mode: 'ultra' });
    assert.equal(stateExists, false);
  });

  test(`${host.name} plain tasks stay silent and do not change config or state`, () => {
    for (const prompt of [
      '把這句話翻成英文。',
      '只審查這個修復，不要改檔。',
      '設計一個能推翻假設的最小實驗，先不要跑。',
      '沿用已授權的 GPU 佇列，只規劃哪些任務可以並行。',
      'Fix the failing test. Do not ship.',
      'What does ' + host.prefix + 'build auto do?'
    ]) {
      const result = runPromptRouter(host, prompt);
      assert.equal(result.stdout, '');
      assert.deepEqual(result.config, { mode: 'standard' });
      assert.equal(result.stateExists, false);
    }
  });

  test(`${host.name} multiline ordinary prompts produce no router output and no writes`, () => {
    const initialState = { currentTask: 'preserve this task', tests: 'not run' };
    const result = runPromptRouter(host, 'Please audit the gates.\nDo not modify files.', initialState);

    assert.equal(result.stdout, '');
    assert.deepEqual(result.config, { mode: 'standard' });
    assert.deepEqual(result.state, initialState);
  });
}

test('plan-fast router contract: both hosts preserve exact fast arguments and leave interpretation to plan', () => {
  for (const host of routerHosts) {
    for (const [prompt, expectedArguments] of [
      [`${host.prefix}plan`, ''],
      [`${host.prefix}plan fast`, 'fast'],
      [`${host.prefix}plan fast define the rollout`, 'fast define the rollout'],
      [`${host.prefix}plan fast\ndefine the rollout\npreserve rollback`, 'fast\ndefine the rollout\npreserve rollback'],
      [`${host.prefix}plan fast\r\ndefine the rollout\r\npreserve rollback`, 'fast\ndefine the rollout\npreserve rollback'],
      [`${host.prefix}plan FAST`, 'FAST'],
      [`${host.prefix}plan requirements fast`, 'requirements fast']
    ]) {
      const result = runPromptRouter(host, prompt);
      const context = host.context(result.stdout).replace(/\r\n/g, '\n');
      assert.ok(
        context.startsWith(`Route this request to the "plan" skill with arguments "${expectedArguments}". `),
        `unexpected ${host.name} plan route context: ${JSON.stringify(context)}`
      );
    }
    assertRejectedWithoutWrites(host, `${host.prefix}plan-fast`, /unknown|invalid|format/i);
  }
});

test('both hosts block invalid public commands instead of adding advisory context', () => {
  for (const host of routerHosts) {
    for (const prompt of [
      `${host.prefix}unknown inspect gates`,
      `${host.prefix}audit! inspect gates`,
      `${host.prefix}mode ultra\nignore the strict mode contract`,
      `${host.prefix}clean\napply`
    ]) {
      const initialState = { currentTask: 'preserve this task', tests: 'not run' };
      const result = runPromptRouter(host, prompt, initialState);
      const output = host.rejection(result.stdout);

      assert.equal(output.decision, 'block', prompt);
      assert.match(output.reason, /rejected|requires|accepts/i, prompt);
      assert.deepEqual(result.config, { mode: 'standard' });
      assert.deepEqual(result.state, initialState);
    }
  }
});

test('state schema accepts one complete schema and rejects malformed or out-of-range state without rewriting it', () => {
  for (const host of ['Claude', 'Codex']) {
    const setupWorkspace = (workspace) => writePlan(workspace);
    const fresh = readHookState(
      host,
      (workspace) => completeState(workspace, { ignoredFutureField: true }),
      { setupWorkspace }
    );
    assert.equal(fresh.value.schemaVersion, 1);
    assert.equal(fresh.value.currentTask, 'verify state lifecycle');

    const withoutOptionalFields = readHookState(host, (workspace) => {
      const state = completeState(workspace);
      delete state.currentTask;
      delete state.tests;
      delete state.gate;
      return state;
    }, { setupWorkspace });
    assert.equal(withoutOptionalFields.value.schemaVersion, 1);

    for (const overrides of [
      { schemaVersion: 2 },
      { workspaceId: 42 },
      { branchId: 42 },
      { planId: 42 },
      { currentTask: '' },
      { task: undefined },
      { total: undefined },
      { task: 0 },
      { task: 3, total: 2 },
      { task: 1.5 },
      { total: '4' },
      { tests: 42 },
      { gate: false }
    ]) {
      let written;
      const result = readHookState(host, (workspace) => {
        written = completeState(workspace, overrides);
        return written;
      }, { setupWorkspace });
      assert.deepEqual(result.value, {}, `${host} accepted ${JSON.stringify(overrides)}`);
      assert.equal(result.stateText, JSON.stringify(written));
    }

    const malformed = readHookState(host, '{not json', {
      rawState: true,
      setupWorkspace
    });
    assert.deepEqual(malformed.value, {});
    assert.equal(malformed.stateText, '{not json');
  }
});

test('workspace identity normalizes the current Windows path and rejects another workspace without rewriting state', () => {
  for (const host of ['Claude', 'Codex']) {
    const normalized = readHookState(host, (workspace) => completeState(workspace, {
      workspaceId: process.platform === 'win32'
        ? fs.realpathSync(workspace).replace(/\\/g, '/').toUpperCase()
        : fs.realpathSync(workspace)
    }));
    assert.equal(normalized.value.currentTask, 'verify state lifecycle');

    let written;
    const mismatched = readHookState(host, (workspace) => {
      written = completeState(workspace, {
        workspaceId: path.join(fs.realpathSync(workspace), 'different-workspace')
      });
      return written;
    });
    assert.deepEqual(mismatched.value, {});
    assert.equal(mismatched.stateText, JSON.stringify(written));
  }
});

test('branch identity binds named branches, detached HEAD, and non-Git workspaces deterministically', () => {
  for (const host of ['Claude', 'Codex']) {
    const named = readHookState(host, (workspace) => completeState(workspace), {
      setupWorkspace: initializeGitWorkspace
    });
    assert.equal(named.value.branchId, 'main');

    const changed = readHookState(host, (workspace) => completeState(workspace), {
      setupWorkspace: initializeGitWorkspace,
      beforeSpawn: (workspace) => git(workspace, ['switch', '-c', 'other'])
    });
    assert.deepEqual(changed.value, {});

    const detached = readHookState(host, (workspace) => completeState(workspace), {
      setupWorkspace: (workspace) => {
        initializeGitWorkspace(workspace);
        git(workspace, ['checkout', '--detach']);
      }
    });
    assert.match(detached.value.branchId, /^detached:[0-9a-f]{40,64}$/);

    const nonGit = readHookState(host, (workspace) => completeState(workspace));
    assert.equal(nonGit.value.branchId, null);
  }
});

test('plan identity hashes plan bytes, rejects changed plans, and accepts null when no plan exists', () => {
  for (const host of ['Claude', 'Codex']) {
    const withPlan = readHookState(host, (workspace) => completeState(workspace), {
      setupWorkspace: (workspace) => writePlan(workspace, '# Plan A\n')
    });
    assert.match(withPlan.value.planId, /^[0-9a-f]{64}$/);

    const changed = readHookState(host, (workspace) => completeState(workspace), {
      setupWorkspace: (workspace) => writePlan(workspace, '# Plan A\n'),
      beforeSpawn: (workspace) => writePlan(workspace, '# Plan B\n')
    });
    assert.deepEqual(changed.value, {});

    const withoutPlan = readHookState(host, (workspace) => completeState(workspace));
    assert.equal(withoutPlan.value.planId, null);
  }
});

test('identity probe execution and plan read failures fail closed instead of matching legal null identities', () => {
  for (const host of ['Claude', 'Codex']) {
    const gitProbeFailure = readHookState(host, (workspace) => completeState(workspace), {
      env: { PATH: '' }
    });
    assert.deepEqual(gitProbeFailure.value, {}, `${host} accepted a failed Git identity probe`);

    const gitProbeExitFailure = readHookState(host, (workspace) => completeState(workspace, {
      branchId: null
    }), {
      setupWorkspace: initializeGitWorkspace,
      env: { GIT_DIR: 'missing-git-dir' }
    });
    assert.deepEqual(
      gitProbeExitFailure.value,
      {},
      `${host} accepted an abnormal Git identity probe exit`
    );

    const unreadablePlan = readHookState(host, (workspace) => completeState(workspace, {
      planId: null
    }), {
      setupWorkspace: writePlan,
      beforeSpawn: (workspace) => {
        const planPath = path.join(workspace, 'work-products', 'plan.md');
        fs.rmSync(planPath);
        fs.mkdirSync(planPath);
      }
    });
    assert.deepEqual(unreadablePlan.value, {}, `${host} accepted a failed plan identity probe`);
  }
});

test('freshness accepts current timestamps and rejects expired, future, or malformed timestamps', () => {
  for (const host of ['Claude', 'Codex']) {
    const current = readHookState(host, (workspace) => completeState(workspace));
    assert.equal(current.value.currentTask, 'verify state lifecycle');

    for (const updatedAt of [
      new Date(Date.now() - (24 * 60 + 1) * 60 * 1000).toISOString(),
      new Date(Date.now() + 6 * 60 * 1000).toISOString(),
      'not-a-date'
    ]) {
      let written;
      const result = readHookState(host, (workspace) => {
        written = completeState(workspace, { updatedAt });
        return written;
      });
      assert.deepEqual(result.value, {}, `${host} accepted ${updatedAt}`);
      assert.equal(result.stateText, JSON.stringify(written));
    }
  }
});

test('both host mode policies expose the documented six-mode contract', () => {
  for (const policy of [codex, claude]) {
    assert.deepEqual(policy.supportedModes, expectedModes);
    assert.equal(policy.resolveMode(), 'auto');
    assert.equal(policy.resolveMode('invalid'), 'auto');
  }

  for (const mode of expectedModes) {
    assert.equal(codex.resolveMode(mode), mode);
    assert.equal(codex.policyFor(mode), claude.policyFor(mode));
  }
  assert.equal(codex.intentPolicy, claude.intentPolicy);
});

test('enabled modes retain safety and validation while preserving their distinct guidance', () => {
  for (const mode of expectedModes.filter((mode) => mode !== 'off')) {
    const policy = codex.policyFor(mode);
    assert.match(policy, /Correctness, safety, explicit requirements, and validation evidence outrank compactness\./);
  }

  assert.match(codex.policyFor('auto'), /risk.*(?:failure|uncertainty).*teach.*risk/i);
  assert.match(codex.policyFor('standard'), /smallest correct implementation/i);
  assert.match(codex.policyFor('lite'), /teaching context/i);
  assert.match(codex.policyFor('full'), /reuse, YAGNI/i);
  assert.match(codex.policyFor('ultra'), /very short outcome-first output/i);
});

test('off omits compact-output and simplification instructions but retains safety boundaries', () => {
  const policy = codex.policyFor('off');

  assert.match(policy, /Correctness, safety, explicit requirements, and validation evidence remain required\./);
  assert.doesNotMatch(policy, /compact-output/i);
  assert.doesNotMatch(policy, /simplification/i);
});

test('every Codex hook includes the configured mode policy', () => {
  const hooks = [
    ['uxu-session-start.js'],
    ['uxu-prompt-router.js', JSON.stringify({ prompt: '@build' })],
    ['uxu-subagent-start.js']
  ];

  for (const mode of expectedModes) {
    for (const [script, input] of hooks) {
      const output = runCodexHook(path.join(__dirname, '..', '..', 'Codex', 'hooks', script), mode, input);
      assert.ok(output.hookSpecificOutput.additionalContext.includes(codex.policyFor(mode)));
      assert.equal(output.hookSpecificOutput.additionalContext.split(codex.intentPolicy).length - 1,
        Number(script === 'uxu-session-start.js'));
    }
  }
});

test('every Claude hook includes the configured mode policy', () => {
  const hooks = [
    ['uxu-session-start.js'],
    ['uxu-prompt-router.js', JSON.stringify({ prompt: '/uxu-code:build' })],
    ['uxu-subagent-start.js']
  ];

  for (const mode of expectedModes) {
    for (const [script, input] of hooks) {
      const output = runClaudeHook(path.join(__dirname, '..', '..', 'Claude', 'hooks', script), mode, input);
      const context = script === 'uxu-subagent-start.js' ? JSON.parse(output).hookSpecificOutput.additionalContext : output;
      assert.ok(context.includes(claude.policyFor(mode)));
      assert.equal(context.split(claude.intentPolicy).length - 1, Number(script === 'uxu-session-start.js'));
    }
  }
});

test('mode route updates shared config without creating, refreshing, or rewriting project state', () => {
  for (const [pkg, prompt] of [
    ['Claude', '/uxu-code:mode ultra'],
    ['Codex', '@mode ultra']
  ]) {
    const script = path.join(__dirname, '..', '..', pkg, 'hooks', 'uxu-prompt-router.js');
    const absent = runHook(script, 'standard', JSON.stringify({ prompt }));
    assert.equal(absent.stateExists, false);
    assert.equal(absent.config.mode, 'ultra');
    assert.match(absent.stdout, /UXUCode mode changed to ultra\./);

    const preservedText = '{\n  "schemaVersion": 0,\n  "mode": "full",\n  "legacy": true\n}\n';
    const existing = runHook(script, 'standard', JSON.stringify({ prompt }), preservedText, {
      rawState: true
    });
    assert.equal(existing.config.mode, 'ultra');
    assert.equal(existing.stateText, preservedText);
  }
});

test('SessionStart state uses the shared mode source, injects fresh state, and ignores stale state and state.mode', () => {
  for (const host of routerHosts) {
    const script = path.join(__dirname, '..', '..', host.name, 'hooks', 'uxu-session-start.js');
    const fresh = runHook(
      script,
      'lite',
      '',
      (workspace) => completeState(workspace, { mode: 'full' }),
      { setupWorkspace: writePlan }
    );
    const freshContext = host.context(fresh.stdout);
    assert.match(freshContext, /UXUCode is active in lite mode\./);
    assert.match(freshContext, /Current task: verify state lifecycle\./);
    assert.match(freshContext, /Last recorded tests: passed\./);

    const stale = runHook(script, 'lite', '', (workspace) => completeState(workspace, {
      workspaceId: path.join(workspace, 'other'),
      mode: 'ultra'
    }), { setupWorkspace: writePlan });
    const staleContext = host.context(stale.stdout);
    assert.match(staleContext, /UXUCode is active in lite mode\./);
    assert.doesNotMatch(staleContext, /Current task:/);
    assert.doesNotMatch(staleContext, /Last recorded tests:/);
  }
});

test('state writer interface is absent after the mode route has no state-writing caller', () => {
  for (const host of ['Claude', 'Codex']) {
    const hookStatePath = path.join(__dirname, '..', '..', host, 'hooks', 'hook-state.js');
    const hookState = require(hookStatePath);
    const source = fs.readFileSync(hookStatePath, 'utf8');

    assert.equal(hookState.writeState, undefined);
    assert.doesNotMatch(source, /\bwriteState\b/);
  }
});

test('status line uses shared-config mode and shows only fresh task, tests, and gate fields', () => {
  for (const pkg of ['Claude', 'Codex']) {
    const script = path.join(__dirname, '..', '..', pkg, 'hooks', 'uxu-statusline.js');
    const result = runHook(
      script,
      'lite',
      '',
      (workspace) => completeState(workspace, { mode: 'full', task: 2, total: 3 }),
      { setupWorkspace: writePlan }
    );

    assert.equal(result.stdout, '[UXUCODE:LITE] task 2/3 · tests passed · gate GO');
  }
});

function codexSkillLink(name, file = path.resolve(__dirname, '../../Codex/skills', name, 'SKILL.md')) {
  return '[$uxu-code:' + name + '](' + file.replace(/[\\()]/g, '\\$&') + ')';
}

test('Codex native status selection returns the identical read-only @status snapshot', () => {
  const host = routerHosts.find(h => h.name === 'Codex');
  const file = path.resolve(__dirname, '../../Codex/skills/status/SKILL.md');
  const forms = new Set([
    '$uxu-code:status', codexSkillLink('status'),
    '[$uxu-code:status](' + file + ')',
    '[$uxu-code:status](' + file.split(path.sep).join('/') + ')'
  ]);
  const updatedAt = new Date().toISOString();
  const fresh = workspace => completeState(workspace, { updatedAt });
  const stale = workspace => completeState(workspace, { updatedAt: '2000-01-01T00:00:00Z' });
  for (const prompt of forms) {
    const router = path.resolve(__dirname, '../../Codex/hooks/uxu-prompt-router.js');
    const result = runHook(router, null, JSON.stringify({ prompt }));
    assert.match(host.context(result.stdout), /\[UXUCODE:AUTO\] task unknown · tests unknown · gate unknown/);
    assert.equal(result.configText, undefined);
    assert.equal(result.stateExists, false);
  }
  for (const state of [undefined, fresh, stale]) {
    const run = prompt => runPromptRouter(host, prompt, state, { setupWorkspace: writePlan });
    const expected = run('@status').stdout;
    assert.match(expected, /Canonical UXUCode status payload:/);
    for (const form of forms) {
      const result = run('  ' + form + '\n');
      assert.equal(result.stdout, expected);
      assert.deepEqual(result.config, { mode: 'standard' });
      assert.equal(result.stateExists, Boolean(state));
      if (state !== fresh) assert.doesNotMatch(result.stdout, /tests passed|gate GO/);
    }
  }
});

test('Codex native status requires a standalone link to this plugin, without arguments', () => {
  const host = routerHosts.find(h => h.name === 'Codex');
  const link = codexSkillLink('status');
  const previous = path.resolve(__dirname, 'previous/skills/status/SKILL.md');
  for (const prompt of [
    'status', '$status', '$other:status', '$uxu-code:status now', '$uxu-code:status\n@mode off',
    'Explain $uxu-code:status', 'Explain ' + link, '> ' + link, '`' + link + '`',
    link + ' apply', link + '\n@mode off', link + '\n' + link, link.replace('uxu-code:', 'other:'),
    codexSkillLink('status', previous), codexSkillLink('status', '../skills/status/SKILL.md'),
    codexSkillLink('status', 'https://example.invalid/skills/status/SKILL.md')
  ]) {
    const result = runPromptRouter(host, prompt);
    assert.equal(result.stdout, '', prompt);
    assert.deepEqual(result.config, { mode: 'standard' });
    assert.equal(result.stateExists, false);
  }
});

test('Codex native skill links never turn other skills or their arguments into commands', () => {
  const host = routerHosts.find(h => h.name === 'Codex');
  const skills = path.resolve(__dirname, '../../Codex/skills');
  const prompts = fs.readdirSync(skills, { withFileTypes: true })
    .filter(entry => entry.isDirectory() && entry.name !== 'status')
    .flatMap(entry => [codexSkillLink(entry.name), '$uxu-code:' + entry.name]);
  prompts.push(codexSkillLink('mode') + ' off', codexSkillLink('clean') + ' apply', codexSkillLink('build') + ' auto');
  for (const prompt of prompts) {
    const result = runPromptRouter(host, prompt);
    assert.equal(result.stdout, '', prompt);
    assert.deepEqual(result.config, { mode: 'standard' });
    assert.equal(result.stateExists, false);
  }
  const claude = routerHosts.find(h => h.name === 'Claude');
  assert.equal(runPromptRouter(claude, codexSkillLink('status')).stdout, '');
  assert.equal(runPromptRouter(claude, '$uxu-code:status').stdout, '');
});

test('status route supplies the canonical payload without plugin-root shell variables', () => {
  for (const host of routerHosts) {
    const result = runPromptRouter(
      host,
      `${host.prefix}status`,
      (workspace) => completeState(workspace, { task: 2, total: 3 }),
      { setupWorkspace: writePlan }
    );
    const context = host.context(result.stdout);
    const skillPath = path.join(__dirname, '..', '..', host.name, 'skills', 'status', 'SKILL.md');
    const skill = fs.readFileSync(skillPath, 'utf8');

    assert.match(context, /Canonical UXUCode status payload:/);
    assert.match(context, /\[UXUCODE:STANDARD\] task 2\/3 · tests passed · gate GO/);
    assert.match(context, /Current task: verify state lifecycle/);
    assert.match(context, /Last update: \d{4}-\d{2}-\d{2}T/);
    assert.doesNotMatch(skill, /process\.env\.(?:CLAUDE_PLUGIN_ROOT|PLUGIN_ROOT)/);
    assert.match(skill, /canonical status payload supplied by .*`UserPromptSubmit` hook/i);
    if (host.name === 'Codex') {
      assert.match(context, /answer this status request directly/i);
      assert.match(context, /do not load a skill, call tools, run commands, or inspect files/i);
      assert.doesNotMatch(context, /Route this request to the "status" skill/i);
    }
  }
});

test('stale status shows unknown fields and never exposes passed or GO', () => {
  for (const pkg of ['Claude', 'Codex']) {
    const script = path.join(__dirname, '..', '..', pkg, 'hooks', 'uxu-statusline.js');
    const result = runHook(script, 'lite', '', (workspace) => completeState(workspace, {
      updatedAt: new Date(Date.now() - 25 * 60 * 60 * 1000).toISOString(),
      mode: 'full'
    }));

    assert.equal(result.stdout, '[UXUCODE:LITE] task unknown · tests unknown · gate unknown');
    assert.doesNotMatch(result.stdout, /passed|GO/);
  }
});

test('optional state is silent and non-blocking while status fields remain unknown', () => {
  for (const pkg of ['Claude', 'Codex']) {
    const script = path.join(__dirname, '..', '..', pkg, 'hooks', 'uxu-statusline.js');
    const result = runHook(script, 'lite');
    assert.equal(result.stdout, '[UXUCODE:LITE] task unknown · tests unknown · gate unknown');

    const skillPath = path.join(__dirname, '..', '..', pkg, 'skills', 'status', 'SKILL.md');
    const skill = fs.readFileSync(skillPath, 'utf8');
    assert.match(skill, /shared config/i);
    assert.match(skill, /state\.mode.*ignore/i);
    assert.match(skill, /24 hours?/i);
    assert.match(skill, /5 minutes?/i);
    assert.match(skill, /last update.*unknown/i);
    assert.match(skill, /optional/i);
    assert.doesNotMatch(skill, /process\.env\.(?:CLAUDE_PLUGIN_ROOT|PLUGIN_ROOT)/);
    assert.match(skill, /`UserPromptSubmit` hook/i);
    assert.match(skill, /canonical status payload/i);
    assert.match(skill, /status line exactly/i);
  }
});

test('static host guidance delegates mode selection to the session hook', () => {
  for (const guide of ['Codex/AGENTS.md', 'Claude/CLAUDE.md']) {
    const content = fs.readFileSync(path.join(__dirname, '..', '..', guide), 'utf8');
    assert.doesNotMatch(content, /Default to UXUCode `standard` mode\./);
    assert.match(content, /session hook selects the configured UXUCode mode/);
  }
});
