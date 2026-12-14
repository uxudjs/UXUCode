#!/usr/bin/env node
'use strict';

const { invoke } = require('./transport');

const VERSION = '5.11.0';
const PROTOCOL_VERSION = '2025-11-25';
const MAX_FRAME = 1024 * 1024;
const STOP_PROTOCOL = 'checkpoint_exit_75';
const resumeRequired = 'Shared jobs require verified resume.stop_protocol="checkpoint_exit_75". Use resume.enabled=false to explicitly request an exclusive idle GPU.';
const instructions = 'Use GPUBackfill for authorized Linux NVIDIA jobs locally or via SSH, sharing by default. Obtain one coordination root per server, exact Python path, commands and budgets from the user or approved project. First call gpu_probe and show inventory. Reuse only a specifically authorized, unpaused entry in confirmed_queues. If unclear, ask the user. For new selections or changed hardware ask the user which cards to use, then gpu_create_queue with their exact UUIDs. Never select cards yourself. Confirm parallel scope, dependencies, paths and budgets before gpu_plan. Submit only authorized ready jobs. Replan after dependencies finish. Verify STOP, complete checkpoint and exit 75 before sharing. Existing deployments synchronize automatically. Detached workers survive disconnects. Use gpu_status with compact=true for routine polling and full job details before recovery.';

const text = { type: 'string', minLength: 1, maxLength: 8192, pattern: '^[^\u0000]+$' };
const identifier = { type: 'string', pattern: '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$' };
const positive = { type: 'integer', minimum: 1 };
const nonnegative = { type: 'integer', minimum: 0 };
const object = (properties, required = []) => ({ type: 'object', properties, required, additionalProperties: false });
const target = object({ host: text, root: { ...text, pattern: '^/[^\u0000]*$' }, python: { ...text, pattern: '^/[^\u0000]*$' } }, ['root', 'python']);
const job = object({
  job_id: identifier,
  command: { type: 'array', items: text, minItems: 1, maxItems: 256 },
  cwd: { ...text, pattern: '^/[^\u0000]*$' },
  memory_mib: positive,
  memory_estimate: object({
    workload_key: { type: 'string', pattern: '^[a-f0-9]{64}$', description: 'Stable identity of the workload, configuration and runtime.' },
    observed_peak_mib: { ...positive, description: 'Measured peak for the complete GPU process group, including driver memory.' }
  }, ['workload_key']),
  max_runtime_seconds: { type: ['number', 'null'], exclusiveMinimum: 0 },
  resume: { ...object({ enabled: { type: 'boolean', default: true }, stop_protocol: { const: STOP_PROTOCOL },
    grace_seconds: positive, max_restarts: nonnegative }), description: resumeRequired, oneOf: [
      { required: ['stop_protocol'], properties: { enabled: { const: true } } },
      { required: ['enabled'], properties: { enabled: { const: false } }, not: { required: ['stop_protocol'] } }
    ] },
  multi_gpu: object({ sharding_supported: { const: true }, gpu_count: { ...positive, minimum: 2 }, memory_mib_per_gpu: { type: 'array', items: positive, minItems: 2 }, compatible_models: { type: 'array', items: text, minItems: 1, uniqueItems: true } }, ['sharding_supported', 'gpu_count', 'memory_mib_per_gpu', 'compatible_models']),
  host_memory_mib: positive,
  host_memory_estimate: object({
    workload_key: { type: 'string', pattern: '^[a-f0-9]{64}$', description: 'Identity of the workload, input sizes, runtime and parallelism.' },
    calibration: { const: true, description: 'Use the authorized host RAM cap for a separately approved calibration run.' }
  }, ['workload_key']),
  gpu_memory_pool_mib_per_gpu: { type: 'array', items: positive, minItems: 1,
    description: 'Opt-in MiB per allocated GPU in CUDA device order, bounded by each declared peak. The training process must honor GPU_BACKFILL_GPU_MEMORY_POOL_MIB_PER_GPU.' },
  disk: object({ paths: { type: 'array', items: { ...text, pattern: '^/[^\u0000]*$' }, minItems: 1, uniqueItems: true },
    growth_mib: nonnegative, checkpoint_mib: nonnegative, safety_mib: nonnegative },
  ['paths', 'growth_mib', 'checkpoint_mib', 'safety_mib'])
}, ['job_id', 'command', 'cwd', 'memory_mib', 'host_memory_mib', 'max_runtime_seconds', 'resume', 'disk']);
const plannedJob = object({ job, depends_on: { type: 'array', items: identifier, maxItems: 32, uniqueItems: true } }, ['job', 'depends_on']);

const definitions = [
  ['gpu_probe', 'probe', 'List GPUs, inventory_id and matching confirmed_queues with pause state. Existing deployments synchronize and may resume verified authorized work. Ask the user before new GPU selections.', {}, []],
  ['gpu_prepare', 'prepare', 'Verify and atomically activate the bundled worker without launching or restarting jobs. Routine calls update existing deployments automatically.', {}, []],
  ['gpu_create_queue', 'create_queue', 'Bind a queue to the exact UUIDs and inventory confirmed by the user. No automatic expansion. External sharing defaults to true.', { queue_id: identifier, gpu_uuids: { type: 'array', items: text, minItems: 1, uniqueItems: true }, inventory_id: text, selection_confirmed: { const: true }, allow_external: { type: 'boolean', default: true } }, ['queue_id', 'gpu_uuids', 'inventory_id', 'selection_confirmed']],
  ['gpu_plan', 'plan', 'Suggest concurrent placements or wait reasons using live resources and reservations. Set depends_on=[] for independent jobs. No submissions or reservations.', { queue_id: identifier, jobs: { type: 'array', items: plannedJob, minItems: 1, maxItems: 32 } }, ['queue_id', 'jobs']],
  ['gpu_submit', 'submit', 'Launch an authorized detached job with time, GPU, RAM and disk limits. Verify STOP, complete checkpoint and exit 75 for shared retries. Multi-GPU requires sharding and compatible models. Estimates need matching measured evidence and cannot raise limits. Authorize calibration separately. Use exclusive write directories on one supported filesystem and disk.DiskBudget.reserve before extra writes.', { queue_id: identifier, job }, ['queue_id', 'job']],
  ['gpu_status', 'status', 'Get jobs, queues and active release. Existing deployments synchronize and continue verified unstarted or checkpointed work. Use compact=true for progress and full job_id results for diagnosis or recovery.', { queue_id: identifier, job_id: identifier, compact: { type: 'boolean', default: false } }, []],
  ['gpu_recover', 'recover', 'With explicit approval, recover the original request once. Use verified attempt 0 for an unstarted job or a settled STOP, exit 75 and checkpoint for a positive attempt. Rechecks leases and budgets.', { job_id: identifier, request_id: { type: 'string', pattern: '^[a-f0-9]{64}$' }, attempt: nonnegative, recovery_confirmed: { const: true } }, ['job_id', 'request_id', 'attempt', 'recovery_confirmed']],
  ['gpu_cancel', 'cancel', 'Cancel this managed job only. Requests STOP, may terminate its processes after grace, and never restarts it.', { job_id: identifier }, ['job_id']],
  ['gpu_queue_control', 'queue_control', 'Pause or resume queue admission. Running jobs continue.', { queue_id: identifier, paused: { type: 'boolean' } }, ['queue_id', 'paused']]
];
const tools = definitions.map(([name, action, description, properties, required]) => ({
  name,
  description,
  inputSchema: object({ target, ...properties }, ['target', ...required]),
  annotations: { title: name, readOnlyHint: false, destructiveHint: action === 'cancel', idempotentHint: action !== 'submit', openWorldHint: true }
}));

function validate(schema, value, location = 'arguments') {
  if (Object.hasOwn(schema, 'const') && value !== schema.const) throw new Error(`${location} must be ${JSON.stringify(schema.const)}`);
  if (schema.type) {
    const types = Array.isArray(schema.type) ? schema.type : [schema.type];
    const matches = types.some((type) => type === 'null' ? value === null : type === 'array' ? Array.isArray(value) : type === 'object' ? value !== null && typeof value === 'object' && !Array.isArray(value) : type === 'integer' ? Number.isSafeInteger(value) : type === 'number' ? typeof value === 'number' && Number.isFinite(value) : typeof value === type);
    if (!matches) throw new Error(`${location} must have type ${types.join(' or ')}`);
  }
  if (typeof value === 'string') {
    if (schema.minLength && value.length < schema.minLength) throw new Error(`${location} is empty`);
    if (schema.maxLength && value.length > schema.maxLength) throw new Error(`${location} is too long`);
    if (schema.pattern && !new RegExp(schema.pattern).test(value)) throw new Error(`${location} has an invalid format`);
  }
  if (typeof value === 'number') {
    if (schema.minimum !== undefined && value < schema.minimum) throw new Error(`${location} must be >= ${schema.minimum}`);
    if (schema.exclusiveMinimum !== undefined && value <= schema.exclusiveMinimum) throw new Error(`${location} must be > ${schema.exclusiveMinimum}`);
  }
  if (Array.isArray(value)) {
    if (schema.minItems !== undefined && value.length < schema.minItems) throw new Error(`${location} needs at least ${schema.minItems} items`);
    if (schema.maxItems !== undefined && value.length > schema.maxItems) throw new Error(`${location} has too many items`);
    if (schema.uniqueItems && new Set(value.map((item) => JSON.stringify(item))).size !== value.length) throw new Error(`${location} contains duplicate items`);
    if (schema.items) value.forEach((item, index) => validate(schema.items, item, `${location}[${index}]`));
  } else if (value !== null && typeof value === 'object') {
    for (const required of schema.required || []) if (!Object.hasOwn(value, required)) throw new Error(`${location}.${required} is required`);
    for (const key of Object.keys(value)) {
      if (!Object.hasOwn(schema.properties || {}, key)) {
        if (schema.additionalProperties === false) throw new Error(`${location}.${key} is not supported`);
      } else validate(schema.properties[key], value[key], `${location}.${key}`);
    }
  }
}

function createHandler(execute = invoke) {
  let initialized = false;
  return async function handle(message) {
    const rawId = message && Object.hasOwn(message, 'id') ? message.id : null;
    const validId = rawId === null || typeof rawId === 'string' || (typeof rawId === 'number' && Number.isFinite(rawId));
    const id = validId ? rawId : null;
    const error = (code, detail) => ({ jsonrpc: '2.0', id, error: { code, message: detail } });
    if (!message || typeof message !== 'object' || Array.isArray(message) || message.jsonrpc !== '2.0' || typeof message.method !== 'string' || !validId) return error(-32600, 'Invalid JSON-RPC request');
    if (!Object.hasOwn(message, 'id')) return null;
    if (message.method === 'ping') return { jsonrpc: '2.0', id, result: {} };
    if (message.method === 'initialize') {
      if (initialized) return error(-32600, 'Already initialized');
      if (typeof message.params?.protocolVersion !== 'string' || !message.params.clientInfo || !message.params.capabilities) return error(-32602, 'initialize requires protocolVersion, clientInfo and capabilities');
      initialized = true;
      return { jsonrpc: '2.0', id, result: { protocolVersion: PROTOCOL_VERSION, serverInfo: { name: 'GPUBackfill', version: VERSION }, capabilities: { tools: {} }, instructions } };
    }
    if (!initialized) return error(-32600, 'Initialize GPUBackfill before calling tools');
    if (message.method === 'tools/list') return { jsonrpc: '2.0', id, result: { tools } };
    if (message.method !== 'tools/call') return error(-32601, 'Method not found');
    const index = definitions.findIndex(([name]) => name === message.params?.name);
    if (index < 0) return error(-32602, 'Unknown GPUBackfill tool');
    const args = message.params.arguments || {};
    const action = definitions[index][1];
    const jobs = action === 'submit' ? [args.job] : action === 'plan' && Array.isArray(args.jobs) ? args.jobs.map(item => item?.job) : [];
    if (jobs.some(job => job && (job.resume?.enabled === false
      ? Object.hasOwn(job.resume, 'stop_protocol') : job.resume?.stop_protocol !== STOP_PROTOCOL))) {
      return error(-32602, resumeRequired);
    }
    try { validate(tools[index].inputSchema, args); } catch (failure) { return error(-32602, failure.message); }
    const { target: destination, ...request } = args;
    try {
      const result = await execute(destination, { ...request, action });
      return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: JSON.stringify(result) }], structuredContent: result, isError: false } };
    } catch (failure) {
      const result = { content: [{ type: 'text', text: failure.message }], isError: true };
      if (failure.requestState) result.structuredContent = { code: failure.code, request_state: failure.requestState };
      return { jsonrpc: '2.0', id, result };
    }
  };
}

function serve(input = process.stdin, output = process.stdout) {
  const handle = createHandler();
  let pending = Promise.resolve();
  let buffer = '';
  let discarding = false;
  const send = (message) => { if (message) output.write(JSON.stringify(message) + '\n'); };
  const parseError = () => send({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'Invalid or oversized JSON frame' } });
  const enqueue = (line) => {
    if (!line.trim()) return;
    pending = pending.then(async () => {
      let message;
      try { message = JSON.parse(line); } catch { parseError(); return; }
      send(await handle(message));
    }).catch((failure) => { process.stderr.write(`GPUBackfill: ${failure.message}\n`); });
  };
  input.setEncoding('utf8');
  input.on('data', (chunk) => {
    for (const part of chunk.match(/[^\n]*\n|[^\n]+$/g) || []) {
      const complete = part.endsWith('\n');
      if (!discarding) {
        buffer += complete ? part.slice(0, -1) : part;
        if (Buffer.byteLength(buffer) > MAX_FRAME) { buffer = ''; discarding = true; pending = pending.then(parseError); }
      }
      if (complete) { if (!discarding) enqueue(buffer); buffer = ''; discarding = false; }
    }
  });
  input.on('end', () => { if (buffer && !discarding) enqueue(buffer); });
  return () => pending;
}

if (require.main === module) serve();
module.exports = { createHandler, tools, validate, serve };
