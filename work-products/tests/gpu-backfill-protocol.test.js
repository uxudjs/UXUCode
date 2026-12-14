const assert = require('node:assert/strict');
const { test } = require('node:test');
const childProcess = require('node:child_process');
const path = require('node:path');

const entry = path.resolve(__dirname, '../../Codex/mcp/GPUBackfill/server.js');

test('stdio exposes GPUBackfill tools with explicit GPU selection and error results', () => {
  const messages = [
    { jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'contract', version: '1' } } },
    { jsonrpc: '2.0', method: 'notifications/initialized' },
    { jsonrpc: '2.0', id: 2, method: 'tools/list' },
    { jsonrpc: '2.0', id: 3, method: 'tools/call', params: { name: 'gpu_create_queue', arguments: { target: { root: '/project', python: '/env/bin/python' }, queue_id: 'test', gpu_uuids: ['GPU-one'], inventory_id: 'test', selection_confirmed: false } } },
    { jsonrpc: '2.0', id: 4, method: 'tools/call', params: { name: 'gpu_probe', arguments: { target: { host: '-oProxyCommand=bad', root: '/project', python: '/env/bin/python' } } } },
    { jsonrpc: '2.0', id: 5, method: 'not/a/method' },
    { jsonrpc: '2.0', id: 6, method: 'ping' }
  ];
  const result = childProcess.spawnSync(process.execPath, [entry], { input: messages.map(JSON.stringify).join('\n') + '\n', encoding: 'utf8', timeout: 5000 });
  assert.equal(result.status, 0, result.stderr);
  const replies = result.stdout.trim().split('\n').map(JSON.parse);
  const byId = new Map(replies.map((reply) => [reply.id, reply]));
  assert.equal(byId.get(1).result.serverInfo.name, 'GPUBackfill');
  assert.equal(byId.get(1).result.serverInfo.version, require('../../Codex/.codex-plugin/plugin.json').version);
  assert.match(byId.get(1).result.instructions, /ask.*user/i);
  assert.deepEqual(byId.get(2).result.tools.map((tool) => tool.name).sort(), ['gpu_probe', 'gpu_prepare', 'gpu_create_queue', 'gpu_plan', 'gpu_submit', 'gpu_status', 'gpu_recover', 'gpu_cancel', 'gpu_queue_control'].sort());
  for (const name of ['gpu_probe', 'gpu_status']) {
    const tool = byId.get(2).result.tools.find((item) => item.name === name);
    assert.equal(tool.annotations.readOnlyHint, false);
    assert.match(tool.description, /synchronize/i);
  }
  assert.equal(byId.get(3).error.code, -32602);
  assert.match(byId.get(3).error.message, /selection_confirmed/);
  assert.equal(byId.get(4).result.isError, true);
  assert.match(byId.get(4).result.content[0].text, /host/i);
  assert.equal(byId.get(5).error.code, -32601);
  assert.deepEqual(byId.get(6).result, {});
  assert.equal(replies.length, 6, 'notifications have no response and stdout contains only JSON-RPC');
});

test('parallel planning requires dependency declarations and routes a plan without submitting', async () => {
  const { createHandler } = require(entry);
  const calls = [];
  const handle = createHandler(async (_target, request) => { calls.push(request); return { ready: [] }; });
  await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: {
    protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'plan-contract', version: '1' }
  } });
  const job = { job_id: 'dependent', command: ['python', 'work.py'], cwd: '/project',
    memory_mib: 1024, host_memory_mib: 128, max_runtime_seconds: 45,
    resume: { stop_protocol: 'checkpoint_exit_75' }, disk: { paths: ['/project/output'], growth_mib: 10, checkpoint_mib: 2, safety_mib: 1 } };
  const plan = (jobs) => handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: {
    name: 'gpu_plan', arguments: { target: { root: '/project', python: '/env/bin/python' }, queue_id: 'shared', jobs }
  } });
  assert.match((await plan([{ job }])).error?.message ?? '', /depends_on/);
  assert.match((await plan([{ job: { ...job, resume: {} }, depends_on: [] }])).error?.message ?? '', /checkpoint_exit_75/);
  const jobs = [{ job, depends_on: ['earlier'] }];
  assert.equal((await plan(jobs)).result?.isError, false);
  assert.deepEqual(calls, [{ action: 'plan', queue_id: 'shared', jobs }]);
});

test('host RAM calibration accepts a workload identity without accepting a declared RAM peak', async () => {
  const { createHandler } = require(entry);
  const handle = createHandler(async (_target, request) => request);
  await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: {
    protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'host-memory-contract', version: '1' }
  } });
  const args = { target: { root: '/project', python: '/env/bin/python' }, queue_id: 'shared', job: {
    job_id: 'trial', command: ['python', 'work.py'], cwd: '/project', memory_mib: 1024, host_memory_mib: 4096,
    max_runtime_seconds: 45, resume: { stop_protocol: 'checkpoint_exit_75', grace_seconds: 10 },
    disk: { paths: ['/project/output'], growth_mib: 10, checkpoint_mib: 2, safety_mib: 1 }
  } };
  const invoke = (estimate) => handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: {
    name: 'gpu_submit', arguments: { ...args, job: { ...args.job, host_memory_estimate: estimate } }
  } });
  const estimate = { workload_key: 'a'.repeat(64), calibration: true };
  assert.deepEqual((await invoke(estimate)).result?.structuredContent.job.host_memory_estimate, estimate);
  assert.match((await invoke({ ...estimate, observed_peak_mib: 1 })).error?.message ?? '', /observed_peak_mib/);
});

test('schema validates nested budgets before any target execution', async () => {
  const { createHandler } = require(entry);
  let calls = 0;
  const handle = createHandler(async (_target, request) => { calls++; return request; });
  await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' } } });
  await handle({ jsonrpc: '2.0', method: 'notifications/initialized' });
  const base = { target: { root: '/project', python: '/env/bin/python' }, queue_id: 'q', job: { job_id: 'j', command: ['/env/bin/python', 'train.py'], cwd: '/project', memory_mib: 4096, host_memory_mib: 128, max_runtime_seconds: null, resume: { enabled: false }, disk: { paths: ['/project/output'], growth_mib: 8, checkpoint_mib: 2, safety_mib: 1 } } };
  const invoke = (args) => handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'gpu_submit', arguments: args } });
  assert.equal((await invoke({ ...base, job: { ...base.job, memory_mib: true } })).error.code, -32602);
  assert.equal((await invoke({ ...base, job: { ...base.job, multi_gpu: { sharding_supported: false, gpu_count: 2, memory_mib_per_gpu: [2048, 2048], compatible_models: ['NVIDIA A100'] } } })).error.code, -32602);
  assert.equal((await invoke({ ...base, job: { ...base.job, extra: 'ignored?' } })).error.code, -32602);
  assert.equal((await invoke({ ...base, job: { ...base.job, gpu_memory_pool_mib_per_gpu: [0] } })).error.code, -32602);
  assert.equal(calls, 0);
  const good = await invoke({ ...base, job: { ...base.job, gpu_memory_pool_mib_per_gpu: [438] } });
  assert.equal(good.result.structuredContent.action, 'submit');
  assert.deepEqual(good.result.structuredContent.job.gpu_memory_pool_mib_per_gpu, [438]);
  assert.equal(calls, 1);
});

test('new jobs require the shared STOP contract or an explicit exclusive request', async () => {
  const { createHandler } = require(entry);
  const calls = [];
  const handle = createHandler(async (_target, request) => { calls.push(request); return request; });
  const initialized = await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: {
    protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' }
  } });
  const listed = await handle({ jsonrpc: '2.0', id: 2, method: 'tools/list' });
  const job = { job_id: 'job', command: ['/env/bin/python', 'task.py'], cwd: '/project',
    memory_mib: 2048, host_memory_mib: 128, max_runtime_seconds: 60,
    disk: { paths: ['/project/output'], growth_mib: 8, checkpoint_mib: 2, safety_mib: 1 } };
  const submit = (changes) => handle({ jsonrpc: '2.0', id: 3, method: 'tools/call', params: {
    name: 'gpu_submit', arguments: { target: { root: '/project', python: '/env/bin/python' }, queue_id: 'q',
      job: { ...job, ...changes } }
  } });
  const protocol = { stop_protocol: 'checkpoint_exit_75' };
  for (const invalid of [{}, { resume: { enabled: true } }, { resume: { stop_protocol: 'manual_checkpoint' } },
    { resume: { enabled: false, ...protocol } }]) {
    const result = await submit(invalid);
    assert.equal(result.error?.code, -32602);
    assert.match(result.error.message, /checkpoint_exit_75.*exclusive/i);
  }
  assert.equal(calls.length, 0);
  assert.equal((await submit({ resume: protocol })).result?.isError, false);
  assert.equal((await submit({ resume: { enabled: false } })).result?.isError, false);
  assert.deepEqual(calls.map((call) => call.job.resume), [protocol, { enabled: false }]);
  assert.match(initialized.result.instructions, /sharing by default/i);
  const schema = listed.result.tools.find((item) => item.name === 'gpu_submit').inputSchema.properties.job;
  assert.ok(schema.required.includes('resume'));
  assert.equal(schema.properties.resume.properties.stop_protocol.const, 'checkpoint_exit_75');
});

test('recovery requires explicit approval of the original request and settled attempt', async () => {
  const { createHandler } = require(entry);
  const calls = [];
  const handle = createHandler(async (_target, request) => { calls.push(request); return request; });
  await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' } } });
  const control = { target: { root: '/project', python: '/env/bin/python' }, job_id: 'job',
    request_id: 'f'.repeat(64), attempt: 1, recovery_confirmed: true };
  const recover = (args) => handle({ jsonrpc: '2.0', id: 2, method: 'tools/call',
    params: { name: 'gpu_recover', arguments: args } });
  for (const change of [{ recovery_confirmed: false }, { request_id: 'another' }, { attempt: -1 }, { max_restarts: 1 }]) {
    assert.equal((await recover({ ...control, ...change })).error.code, -32602);
  }
  assert.equal(calls.length, 0);
  const result = await recover(control);
  assert.equal(result.result.isError, false);
  assert.equal((await recover({ ...control, attempt: 0 })).result.isError, false);
  assert.deepEqual(calls, [1, 0].map((attempt) => ({ action: 'recover', job_id: 'job', request_id: control.request_id,
    attempt, recovery_confirmed: true })));
});

test('submission accepts a measured single-GPU memory estimate under a declared cap', async () => {
  const { createHandler } = require(entry);
  const calls = [];
  const handle = createHandler(async (_target, request) => { calls.push(request); return request; });
  await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: {
    protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' }
  } });
  const estimate = { workload_key: 'a'.repeat(64), observed_peak_mib: 1000 };
  const submit = (memory_estimate) => handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: {
    name: 'gpu_submit', arguments: { target: { root: '/project', python: '/env/bin/python' }, queue_id: 'q',
      job: { job_id: 'j', command: ['/env/bin/python', 'train.py'], cwd: '/project', memory_mib: 4096, host_memory_mib: 128,
        max_runtime_seconds: null, resume: { stop_protocol: 'checkpoint_exit_75' }, memory_estimate,
        disk: { paths: ['/project/output'], growth_mib: 8, checkpoint_mib: 2, safety_mib: 1 } } }
  } });
  for (const bad of [{ workload_key: 'unbound' }, { ...estimate, observed_peak_mib: 0 }, { ...estimate, initial_mib: 2048 }]) {
    assert.equal((await submit(bad)).error?.code, -32602);
  }
  assert.equal(calls.length, 0);
  const accepted = await submit(estimate);
  assert.equal(accepted.result?.isError, false);
  assert.deepEqual(calls[0].job.memory_estimate, estimate);
  assert.equal(calls[0].job.memory_mib, 4096);
});

for (const [label, models] of [['missing', undefined], ['empty', []], ['duplicate', ['NVIDIA A100', 'NVIDIA A100']]]) {
  test(`multi-GPU rejects ${label} compatible models before target execution`, async () => {
    const { createHandler } = require(entry);
    let calls = 0;
    const handle = createHandler(async (_target, request) => { calls++; return request; });
    await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' } } });
    const multi = { sharding_supported: true, gpu_count: 2, memory_mib_per_gpu: [70000, 70000] };
    if (models !== undefined) multi.compatible_models = models;
    const response = await handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'gpu_submit', arguments: {
      target: { root: '/project', python: '/env/bin/python' }, queue_id: 'q',
      job: { job_id: 'j', command: ['/env/bin/python', 'train.py'], cwd: '/project', memory_mib: 140000, host_memory_mib: 128, max_runtime_seconds: null, resume: { enabled: false }, disk: { paths: ['/project/output'], growth_mib: 8, checkpoint_mib: 2, safety_mib: 1 }, multi_gpu: multi }
    } } });
    assert.equal(response.error?.code, -32602);
    assert.match(response.error.message, /compatible_models/);
    assert.equal(calls, 0);
  });
}

test('multi-GPU passes an explicit compatible model set to the target', async () => {
  const { createHandler } = require(entry);
  let calls = 0;
  const handle = createHandler(async (_target, request) => { calls++; return request; });
  await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' } } });
  const multi = { sharding_supported: true, gpu_count: 2, memory_mib_per_gpu: [70000, 70000], compatible_models: ['NVIDIA A100', 'NVIDIA H100'] };
  const response = await handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'gpu_submit', arguments: {
    target: { root: '/project', python: '/env/bin/python' }, queue_id: 'q',
    job: { job_id: 'j', command: ['/env/bin/python', 'train.py'], cwd: '/project', memory_mib: 140000, host_memory_mib: 128, max_runtime_seconds: null, resume: { enabled: false }, disk: { paths: ['/project/output'], growth_mib: 8, checkpoint_mib: 2, safety_mib: 1 }, multi_gpu: multi }
  } } });
  assert.equal(response.result.isError, false);
  assert.deepEqual(response.result.structuredContent.job.multi_gpu, multi);
  assert.equal(calls, 1);
});

test('invalid JSON and oversized frames do not corrupt stdio or start tasks', () => {
  for (const input of ['{bad}\n', 'x'.repeat(1024 * 1024 + 1) + '\n']) {
    const result = childProcess.spawnSync(process.execPath, [entry], { input, encoding: 'utf8', timeout: 5000, maxBuffer: 2 * 1024 * 1024 });
    assert.equal(result.status, 0, result.stderr);
    const response = JSON.parse(result.stdout.trim());
    assert.equal(response.error.code, -32700);
  }
});

test('invalid JSON-RPC ids are not reflected as invalid response ids', async () => {
  const { createHandler } = require(entry);
  const handle = createHandler();
  for (const id of [{ nested: true }, [], true]) {
    const response = await handle({ jsonrpc: '2.0', id, method: 'ping' });
    assert.equal(response.error.code, -32600);
    assert.equal(response.id, null);
  }
});

test('routine status uses the compact option only on request', async () => {
  const { createHandler } = require(entry);
  const calls = [];
  const handle = createHandler(async (_target, request) => { calls.push(request); return { jobs: [] }; });
  const init = await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: {
    protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'status-contract', version: '1' }
  } });
  assert.match(init.result.instructions, /specifically authorized.*unpaused.*confirmed_queues/i);
  assert.match(init.result.instructions, /ask the user.*never select cards/i);
  const status = extra => handle({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: {
    name: 'gpu_status', arguments: { target: { root: '/project', python: '/env/bin/python' }, job_id: 'sample', ...extra }
  } });
  assert.equal((await status({ compact: true })).result.isError, false);
  assert.equal((await status({})).result.isError, false);
  assert.equal((await status({ compact: 'yes' })).error.code, -32602);
  assert.deepEqual(calls, [
    { action: 'status', job_id: 'sample', compact: true },
    { action: 'status', job_id: 'sample' }
  ]);
});
