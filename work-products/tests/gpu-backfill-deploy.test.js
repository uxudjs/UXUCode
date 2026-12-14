const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { EventEmitter } = require('node:events');
const { PassThrough } = require('node:stream');
const { test } = require('node:test');
const { spawn, spawnSync } = require('node:child_process');
const transport = require('../../Codex/mcp/GPUBackfill/transport.js');

const target = { host: 'research@training-host', root: '/srv/project with spaces', python: '/srv/env/bin/python' };

test('target rejects shell options, traversal and Windows execution roots', () => {
  assert.deepEqual(transport.validateTarget(target), target);
  for (const bad of [
    { ...target, host: '-oProxyCommand=bad' },
    { ...target, host: 'host; touch /tmp/bad' },
    { ...target, root: '/srv/../other' },
    { ...target, root: 'C:\\project' },
    { ...target, python: 'python3' },
    { ...target, extra: true }
  ]) assert.throws(() => transport.validateTarget(bad));
});

test('SSH launch keeps user data out of the command and enforces known host keys', () => {
  const launch = transport.buildLaunch(target, 'print("bootstrap")', 'win32');
  assert.equal(launch.command, 'ssh');
  assert.ok(launch.args.includes('StrictHostKeyChecking=yes'));
  assert.ok(launch.args.includes('BatchMode=yes'));
  assert.ok(launch.args.includes('Compression=yes'));
  assert.equal(launch.args.at(-2), target.host);
  assert.ok(!launch.args.at(-1).includes(target.root));
  assert.ok(launch.args.at(-1).startsWith("'/srv/env/bin/python' -I -B -c '"));
  assert.throws(() => transport.buildLaunch({ root: '/srv/project', python: '/usr/bin/python3' }, '', 'win32'), /Linux|SSH/);
});

test('bundle identity binds all fixed runtime files, in stable filename order', () => {
  const files = { 'worker.py': 'def dispatch(request, release_dir=None): return {}\n', 'checkpoint.py': '# checkpoint\n', 'disk.py': '# disk\n' };
  const result = transport.bundleIdentity(files);
  const expected = crypto.createHash('sha256');
  for (const name of Object.keys(files).sort()) expected.update(name + '\0').update(files[name]).update('\0');
  assert.equal(result, expected.digest('hex'));
  assert.throws(() => transport.bundleIdentity({ ...files, '../escape.py': 'bad' }));
});

function fakeSpawn(output, capture, code = 0) {
  return (command, args, options) => {
    capture.command = command; capture.args = args; capture.options = options;
    const child = new EventEmitter();
    child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.stdin = new PassThrough();
    child.kill = () => { capture.killed = true; };
    let input = '';
    child.stdin.on('data', value => { input += value; });
    child.stdin.on('finish', () => {
      capture.payload = JSON.parse(input);
      queueMicrotask(() => {
        if (code) child.stdin.emit('error', Object.assign(new Error('write EPIPE'), { code: 'EPIPE' }));
        const stream = code ? child.stderr : child.stdout;
        stream.end(output);
        child.emit('close', code);
      });
    });
    queueMicrotask(() => child.emit('spawn'));
    return child;
  };
}

test('invoke sends JSON on stdin, ignores request root override and parses one result', async () => {
  const captured = {};
  const files = { 'checkpoint.py': '# helper\n', 'disk.py': '# disk\n', 'worker.py': '# worker\n' };
  const result = await transport.invoke(target, { action: 'status', root: '/outside', job_id: 'job-1' }, {
    spawn: fakeSpawn('{"ok":true}\n', captured), files, bootstrap: '# trusted bootstrap'
  });
  assert.deepEqual(result, { ok: true });
  assert.equal(captured.payload.request.root, target.root);
  assert.equal(captured.options.shell, false);
  assert.equal(captured.payload.request.action, 'status');
  assert.equal(captured.payload.release_id, transport.bundleIdentity(files));
});

test('invoke reports bootstrap errors and rejects unknown actions before spawning', async () => {
  const captured = {};
  const options = { spawn: fakeSpawn('{"error":"deployment conflict"}\n', captured), files: { 'checkpoint.py': '', 'disk.py': '', 'worker.py': '' }, bootstrap: '' };
  await assert.rejects(transport.invoke(target, { action: 'prepare' }, options), /deployment conflict/);
  await assert.rejects(transport.invoke(target, { action: 'execute_shell' }, options), /action/);
});

test('Windows retries a missing SSH executable using installed Git for Windows with the same strict arguments', async context => {
  const previous = process.env.ProgramFiles;
  process.env.ProgramFiles = path.win32.join('Q:\\', 'GPUBackfill fixture');
  context.after(() => {
    if (previous === undefined) delete process.env.ProgramFiles;
    else process.env.ProgramFiles = previous;
  });
  const installed = path.win32.join(process.env.ProgramFiles, 'Git', 'usr', 'bin', 'ssh.exe');
  context.mock.method(fs, 'existsSync', name => name === installed);
  const calls = [];
  const captured = {};
  const spawnSSH = (command, args, options) => {
    calls.push({ command, args });
    if (command === installed) return fakeSpawn('{"ok":true}', captured)(command, args, options);
    const child = new EventEmitter();
    child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.stdin = new PassThrough();
    child.kill = () => {};
    queueMicrotask(() => {
      child.emit('error', Object.assign(new Error('spawn ssh ENOENT'), { code: 'ENOENT' }));
      child.emit('close', -1);
    });
    return child;
  };
  assert.deepEqual(await transport.invoke(target, { action: 'status' }, { platform: 'win32', spawn: spawnSSH }), { ok: true });
  assert.deepEqual(calls.map(call => call.command), ['ssh', installed]);
  assert.deepEqual(calls[0].args, calls[1].args);
  assert.ok(calls[1].args.includes('StrictHostKeyChecking=yes'));
  assert.equal(captured.payload.request.action, 'status');
});

test('a failed SSH exchange reports uncertain submission and never starts another connection', async () => {
  const captured = {};
  let calls = 0;
  await assert.rejects(transport.invoke(target, { action: 'submit', job: { job_id: 'job-1' } }, {
    platform: 'win32',
    spawn: (...args) => {
      calls++;
      return fakeSpawn('connection reset during SSH exchange', captured, 255)(...args);
    }
  }), error => {
    assert.equal(error.code, 'transport_closed');
    assert.equal(error.requestState, 'unknown');
    assert.match(error.message, /connection reset.*gpu_status/s);
    return true;
  });
  assert.equal(calls, 1);
  assert.equal(captured.payload.request.job.job_id, 'job-1');
});

const repo = path.resolve(__dirname, '../..');
const temporaryRoot = path.join(__dirname, '.tmp');
const bootstrapSource = fs.readFileSync(path.join(repo, 'Codex/mcp/GPUBackfill/bootstrap.py'), 'utf8');

function linuxPath(value) {
  return process.platform === 'win32' ? '/mnt/' + value[0].toLowerCase() + value.slice(2).replaceAll('\\', '/') : value;
}

function runPython(source, input, timeout = 10000) {
  const interpreter = linuxPath(path.join(repo, '.venv/bin/python'));
  const command = process.platform === 'win32' ? path.join(process.env.SystemRoot, 'System32/wsl.exe') : interpreter;
  const prefix = process.platform === 'win32' ? ['-d', 'Ubuntu', '--exec', interpreter] : [];
  return spawnSync(command, [...prefix, '-I', '-B', '-c', source], {
    input, encoding: 'utf8', timeout, windowsHide: true, shell: false
  });
}

const linuxReady = ['win32', 'linux'].includes(process.platform) && runPython('import sys; print(sys.version_info.major)', '').status === 0;
const linuxOnly = { skip: linuxReady ? false : 'Repository Linux .venv is unavailable; no global Python fallback' };

test('Linux disk budgets verify allocation receipts, concurrency and checkpoint admission', { ...linuxOnly, timeout: 120000 }, () => {
  const suite = linuxPath(path.join(__dirname, 'gpu-backfill-disk.py'));
  const result = runPython('import runpy,sys; runpy.run_path(sys.stdin.read(),run_name="__main__")', suite, 120000);
  assert.equal(result.status, 0, result.stdout + result.stderr);
});

test('Linux regressions cover the four GPUBackfill review fixes', { ...linuxOnly, timeout: 120000 }, () => {
  const suite = linuxPath(path.join(__dirname, 'gpu-backfill-review-fixes.py'));
  const result = runPython('import runpy,sys; sys.argv=[sys.stdin.read()]; runpy.run_path(sys.argv[0],run_name="__main__")', suite, 110000);
  assert.equal(result.error, undefined, result.error && result.error.message);
  assert.equal(result.status, 0, result.stdout + result.stderr);
});

function runtime(version = 1) {
  return {
    'checkpoint.py': '# test checkpoint module\n',
    'disk.py': '# test disk module\n',
    'worker.py': 'VERSION = ' + version + '\ndef dispatch(request, release_dir=None):\n    return {"action": request["action"], "release_dir": release_dir, "version": VERSION}\n'
  };
}

function fixture() {
  fs.mkdirSync(temporaryRoot, { recursive: true });
  const directory = fs.mkdtempSync(path.join(temporaryRoot, 'gpu-backfill-deploy-'));
  return { directory, root: linuxPath(directory) };
}

function rpc(fixture, action, files = runtime(), overrides = {}) {
  const envelope = { request: { action, root: fixture.root }, files, release_id: transport.bundleIdentity(files), ...overrides };
  const result = runPython(bootstrapSource, JSON.stringify(envelope));
  assert.equal(result.error, undefined, result.error && result.error.message);
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

test('Linux bootstrap probe and status do not create the remote runtime directory', linuxOnly, () => {
  const item = fixture();
  assert.deepEqual(rpc(item, 'probe'), { action: 'probe', release_dir: null, version: 1 });
  assert.deepEqual(rpc(item, 'status'), { action: 'status', release_dir: null, version: 1 });
  assert.equal(fs.existsSync(path.join(item.directory, '.gpubackfill')), false);
});

test('Linux release preparation is idempotent and an update preserves old code and state', linuxOnly, () => {
  const item = fixture();
  const first = rpc(item, 'prepare');
  assert.equal(first.updated, true);
  assert.equal(rpc(item, 'prepare').updated, false);
  const state = path.join(item.directory, '.gpubackfill');
  fs.mkdirSync(path.join(state, 'jobs'));
  fs.writeFileSync(path.join(state, 'jobs/sentinel.json'), '{"keep":true}');
  const second = rpc(item, 'create_queue', runtime(2));
  assert.equal(second.version, 2);
  const current = JSON.parse(fs.readFileSync(path.join(state, 'current.json'), 'utf8'));
  assert.equal(current.release_id, transport.bundleIdentity(runtime(2)));
  assert.equal(fs.readFileSync(path.join(state, 'releases', first.release_id, 'worker.py'), 'utf8'), runtime()['worker.py']);
  assert.equal(fs.readFileSync(path.join(state, 'jobs/sentinel.json'), 'utf8'), '{"keep":true}');
});

test('the next status syncs an owned project and an older controller cannot replace a newer runtime', linuxOnly, () => {
  const item = fixture();
  const old = runtime();
  const current = runtime(2);
  current['worker.py'] = "RUNTIME_VERSION = '5.9.0'\n" + current['worker.py'];
  assert.equal(rpc(item, 'prepare', old).updated, true);
  const pointer = path.join(item.directory, '.gpubackfill/current.json');
  const probe = rpc(item, 'probe', current);
  assert.equal(probe.active_release_id, transport.bundleIdentity(current));
  const latest = rpc(item, 'status', current);
  assert.equal(latest.version, 2);
  const id = transport.bundleIdentity(current);
  assert.equal(latest.active_release_id, id);
  assert.equal(JSON.parse(fs.readFileSync(pointer, 'utf8')).release_id, id);
  const lagging = rpc(item, 'status', old);
  assert.equal(lagging.version, 1, 'the older controller uses its bundled reader, not uploaded code');
  assert.equal(lagging.active_release_id, id);
  assert.equal(rpc(item, 'prepare', old).updated, false);
  assert.equal(JSON.parse(fs.readFileSync(pointer, 'utf8')).release_id, id);
});

test('Linux bootstrap rejects upload tampering before creating any state', linuxOnly, () => {
  const item = fixture();
  const result = rpc(item, 'prepare', runtime(), { release_id: '0'.repeat(64) });
  assert.match(result.error, /integrity mismatch/);
  assert.equal(fs.existsSync(path.join(item.directory, '.gpubackfill')), false);
});

test('Linux deployment preserves CRLF source bytes across upload and version verification', linuxOnly, () => {
  const item = fixture();
  const files = Object.fromEntries(Object.entries(runtime()).map(([name, value]) => [name, value.replaceAll('\n', '\r\n')]));
  const first = rpc(item, 'prepare', files);
  assert.equal(first.error, undefined, first.error);
  assert.equal(first.release_id, transport.bundleIdentity(files));
  for (const [name, value] of Object.entries(files)) {
    assert.equal(fs.readFileSync(path.join(item.directory, '.gpubackfill/releases', first.release_id, name), 'utf8'), value);
  }
  assert.equal(rpc(item, 'prepare', files).updated, false);
});

test('Linux bootstrap refuses a damaged active release without overwriting or switching it', linuxOnly, () => {
  const item = fixture();
  const first = rpc(item, 'prepare');
  const state = path.join(item.directory, '.gpubackfill');
  fs.writeFileSync(path.join(state, 'releases', first.release_id, 'worker.py'), '# externally changed\n');
  assert.match(rpc(item, 'prepare', runtime(2)).error, /damaged/);
  assert.equal(JSON.parse(fs.readFileSync(path.join(state, 'current.json'), 'utf8')).release_id, first.release_id);
  assert.equal(fs.existsSync(path.join(state, 'releases', transport.bundleIdentity(runtime(2)))), false);
});

test('Linux bootstrap rejects unknown state ownership and symbolic-link roots', linuxOnly, () => {
  const item = fixture();
  fs.mkdirSync(path.join(item.directory, '.gpubackfill'));
  fs.writeFileSync(path.join(item.directory, '.gpubackfill/unknown'), 'do not overwrite');
  assert.ok(rpc(item, 'prepare').error);
  assert.equal(fs.readFileSync(path.join(item.directory, '.gpubackfill/unknown'), 'utf8'), 'do not overwrite');
  const parent = fixture();
  const targetDirectory = path.join(parent.directory, 'target');
  const linkDirectory = path.join(parent.directory, 'linked');
  fs.mkdirSync(targetDirectory);
  const setup = runPython('import os,sys,json; a=json.load(sys.stdin); os.symlink(a[0],a[1])', JSON.stringify([linuxPath(targetDirectory), linuxPath(linkDirectory)]));
  assert.equal(setup.status, 0, setup.stderr);
  assert.match(rpc({ root: linuxPath(linkDirectory) }, 'prepare').error, /symbolic link/);
  assert.equal(fs.existsSync(path.join(targetDirectory, '.gpubackfill')), false);
});

test('Linux staging self-check failure never activates the new release', linuxOnly, () => {
  const item = fixture();
  const first = rpc(item, 'prepare');
  const broken = { ...runtime(2), 'worker.py': 'raise RuntimeError("self-check failure")\n' };
  assert.match(rpc(item, 'prepare', broken).error, /self-check failure/);
  const state = path.join(item.directory, '.gpubackfill');
  assert.equal(JSON.parse(fs.readFileSync(path.join(state, 'current.json'), 'utf8')).release_id, first.release_id);
  assert.equal(fs.existsSync(path.join(state, 'releases', transport.bundleIdentity(broken))), false);
});

test('Linux release publication can retry after an interrupted update', linuxOnly, () => {
  const item = fixture();
  const first = rpc(item, 'prepare');
  const files = runtime(2);
  const releaseId = transport.bundleIdentity(files);
  const injection = `
    link, rename = os.link, os.rename

    def interrupted_link(source, target, **options):
        if Path(target).name == "disk.py":
            raise OSError("simulated publication interruption")
        return link(source, target, **options)

    def interrupted_rename(source, target):
        if Path(source).name.startswith(".incoming-"):
            raise OSError("simulated publication interruption")
        return rename(source, target)

    os.link, os.rename = interrupted_link, interrupted_rename
`;
  const interrupted = runPython(bootstrapSource.replace('if __name__ == "__main__":', `if __name__ == "__main__":${injection}`),
    JSON.stringify({ request: { action: 'prepare', root: item.root }, files, release_id: releaseId }));
  assert.equal(interrupted.status, 0, interrupted.stderr);
  assert.match(JSON.parse(interrupted.stdout).error, /simulated publication interruption/);

  const state = path.join(item.directory, '.gpubackfill');
  const pointer = () => JSON.parse(fs.readFileSync(path.join(state, 'current.json'), 'utf8')).release_id;
  assert.equal(pointer(), first.release_id);
  assert.equal(rpc(item, 'prepare', files).release_id, releaseId);
  assert.equal(pointer(), releaseId);
});

test('real Linux workers survive control disconnect and stay pinned across release switches', {
  ...linuxOnly, timeout: 180000
}, async (context) => {
  const item = fixture();
  const binaryDirectory = path.join(item.directory, 'bin');
  fs.mkdirSync(binaryDirectory);
  const smi = path.join(binaryDirectory, 'nvidia-smi');
  fs.writeFileSync(smi, '#!/bin/sh\ncase "$*" in\n' +
    '  *--query-gpu=*) printf "%s\\n" "0, GPU-11111111-1111-1111-1111-111111111111, NVIDIA RTX 3090, 24576, 24576, 0" "1, GPU-22222222-2222-2222-2222-222222222222, NVIDIA A100, 40960, 40960, 0" ;;\n' +
    '  *--query-compute-apps=*) exit 0 ;;\n  *) exit 2 ;;\nesac\n');
  const chmod = runPython('import os,sys; os.chmod(sys.stdin.read(),0o700)', linuxPath(smi));
  assert.equal(chmod.status, 0, chmod.stderr);
  const interpreter = linuxPath(path.join(repo, '.venv/bin/python'));
  const selected = { root: item.root, python: interpreter };
  const mockedSpawn = (command, args, options) => {
    const mockPath = linuxPath(binaryDirectory) + ':/usr/bin:/bin';
    return process.platform === 'win32'
      ? spawn(path.join(process.env.SystemRoot, 'System32/wsl.exe'), ['-d', 'Ubuntu', '--exec', '/usr/bin/env', 'PATH=' + mockPath, command, ...args], options)
      : spawn(command, args, { ...options, env: { ...process.env, PATH: mockPath } });
  };
  let files = transport.loadBundle();
  let bootstrap;
  const initialFiles = files;
  const initialBootstrap = bootstrap;
  const call = request => transport.invoke(selected, request, { platform: 'linux', spawn: mockedSpawn, files, bootstrap });
  const terminal = new Set(['completed', 'failed', 'cancelled', 'needs_verification']);
  const jobs = [];
  async function waitFor(jobId, accept, limit = 14000) {
    const deadline = Date.now() + limit;
    let value;
    do {
      const state = await call({ action: 'status', job_id: jobId });
      value = state.jobs.find(job => job.job_id === jobId);
      if (value && accept(value)) return value;
      await new Promise(resolve => setTimeout(resolve, 100));
    } while (Date.now() < deadline);
    throw new Error('Worker did not reach expected state: ' + JSON.stringify(value));
  }
  const stopSetup = 'import os,time; from pathlib import Path; stop=Path(os.environ["GPU_BACKFILL_STOP_FILE"]); end=time.monotonic()+70\n';
  const stopAware = stopSetup + 'while time.monotonic()<end and not stop.exists(): time.sleep(0.05)\n';
  function job(jobId, code) {
    fs.mkdirSync(path.join(item.directory, jobId + '-output'), { recursive: true });
    return { job_id: jobId, cwd: item.root, command: [interpreter, '-I', '-B', '-c', code], memory_mib: 512,
      host_memory_mib: 128,
      disk: { paths: [linuxPath(path.join(item.directory, jobId + '-output'))], growth_mib: 8, checkpoint_mib: 2, safety_mib: 1 },
      max_runtime_seconds: 90, resume: { enabled: false, grace_seconds: 1, max_restarts: 0 } };
  }
  try {
    const probe = await call({ action: 'probe' });
    assert.equal(probe.gpus.length, 2);
    assert.notEqual(probe.gpus[0].name, probe.gpus[1].name);
    assert.equal(fs.existsSync(path.join(item.directory, '.gpubackfill')), false);
    const initial = await call({ action: 'prepare' });
    const preparedStatus = await call({ action: 'status' });
    assert.deepEqual(preparedStatus.jobs, []);
    assert.deepEqual(preparedStatus.queues, []);
    assert.equal(preparedStatus.disk.reserved_mib, 0);
    const queue = await call({ action: 'create_queue', queue_id: 'integration', gpu_uuids: probe.gpus.map(card => card.uuid),
      inventory_id: probe.inventory_id, selection_confirmed: true });
    assert.equal(queue.queue.allow_external, true);
    for (const [id, code] of [
      ['cancel-me', stopAware],
      ['keep-running', 'import time; from pathlib import Path; time.sleep(4); Path("completed-marker").write_text("done")']
    ]) {
      const result = await call({ action: 'submit', queue_id: 'integration', job: job(id, code) });
      jobs.push(id);
      assert.equal(result.status, 'queued');
      assert.ok(result.worker_pid > 0);
    }
    // Each invoke has already closed its control process before this state read.
    const running = await waitFor('cancel-me', value => value.status === 'running');
    files = { ...files, 'worker.py': files['worker.py'] + '\n# Release switch fixture\n' };
    const upgraded = (await call({ action: 'status', job_id: 'cancel-me' })).active_release_id;
    assert.notEqual(upgraded, initial.release_id);
    const current = JSON.parse(fs.readFileSync(path.join(item.directory, '.gpubackfill/current.json'), 'utf8'));
    assert.equal(upgraded, transport.bundleIdentity(files));
    assert.equal(current.release_id, upgraded);
    const pinned = await waitFor('cancel-me', value => value.status === 'running');
    assert.equal(pinned.worker_pid, running.worker_pid);
    const command = runPython('import json,sys; from pathlib import Path; ' +
      'print(json.dumps((Path("/proc") / sys.stdin.read() / "cmdline").read_bytes().decode().split("\\0")))',
    String(pinned.worker_pid));
    assert.equal(command.status, 0, command.stderr);
    assert.equal(JSON.parse(command.stdout)[2], path.posix.join(initial.release_dir, 'worker.py'));
    context.diagnostic(`current=${upgraded}, running worker ${pinned.worker_pid} pinned to ${initial.release_id}`);
    const kept = await waitFor('keep-running', value => terminal.has(value.status));
    assert.equal(kept.status, 'completed', JSON.stringify(kept));
    assert.equal(fs.readFileSync(path.join(item.directory, 'completed-marker'), 'utf8'), 'done');
    const nextGPU = probe.gpus.find(card => !pinned.gpu_uuids.includes(card.uuid));
    await call({ action: 'create_queue', queue_id: 'adaptive', gpu_uuids: [nextGPU.uuid],
      inventory_id: probe.inventory_id, selection_confirmed: true });
    await call({ action: 'queue_control', queue_id: 'adaptive', paused: true });
    const recordRelease = stopSetup + 'import json; ' +
      'Path("resumed-marker").write_text(json.dumps([os.environ["GPU_BACKFILL_HELPER_DIR"], ' +
      'json.loads(os.environ["GPU_BACKFILL_GPU_MEMORY_POOL_MIB_PER_GPU"])]))\n' +
      'finish=Path("finish-pool")\nwhile time.monotonic()<end and not stop.exists() and not finish.exists(): time.sleep(0.05)\n';
    const adaptive = await call({ action: 'submit', queue_id: 'adaptive',
      job: { ...job('paused', recordRelease), memory_mib: 1024, resume: { stop_protocol: 'checkpoint_exit_75', max_restarts: 1 },
        memory_estimate: { workload_key: 'b'.repeat(64), observed_peak_mib: 512 },
        gpu_memory_pool_mib_per_gpu: [384] } });
    assert.equal(adaptive.gpu_memory.estimate_mib, 768);
    jobs.push('paused');
    await waitFor('paused', value => value.status === 'waiting');
    assert.equal(fs.existsSync(path.join(item.directory, 'resumed-marker')), false);
    await call({ action: 'queue_control', queue_id: 'adaptive', paused: false });
    const marker = path.join(item.directory, 'resumed-marker');
    await waitFor('paused', value => value.status === 'running' && fs.existsSync(marker));
    const fromOldRelease = await transport.invoke(selected, { action: 'status', job_id: 'paused' },
      { platform: 'linux', spawn: mockedSpawn, files: initialFiles, bootstrap: initialBootstrap });
    assert.equal(fromOldRelease.jobs[0].status, 'running');
    assert.equal(fromOldRelease.jobs[0].disk.effective.total_mib, 11);
    assert.equal(fromOldRelease.jobs[0].gpu_memory.estimate_mib, 768);
    assert.equal(fromOldRelease.jobs[0].worker_release_id, upgraded);
    assert.deepEqual(JSON.parse(fs.readFileSync(marker, 'utf8')), [path.posix.join(item.root, '.gpubackfill/releases', upgraded), [384]]);
    assert.equal((await waitFor('cancel-me', value => value.status === 'running')).worker_pid, pinned.worker_pid);
    fs.writeFileSync(path.join(item.directory, 'finish-pool'), '');
    const resumed = await waitFor('paused', value => terminal.has(value.status));
    assert.equal(resumed.status, 'completed', JSON.stringify(resumed));
    await call({ action: 'cancel', job_id: 'cancel-me' });
    const cancelled = await waitFor('cancel-me', value => terminal.has(value.status));
    assert.equal(cancelled.status, 'cancelled');
    assert.equal(cancelled.worker_pid, pinned.worker_pid);
    assert.equal(cancelled.last_attempt.reason, 'cancelled');

    const finishPlanned = path.join(item.directory, 'finish-planned');
    const waitForFinish = stopSetup + 'while time.monotonic()<end and not stop.exists() and not Path("finish-planned").exists(): time.sleep(0.05)\n';
    const candidates = ['parallel-one', 'parallel-two'].map(id => ({
      job: { ...job(id, waitForFinish), resume: { stop_protocol: 'checkpoint_exit_75', grace_seconds: 10 } },
      depends_on: []
    }));
    const plan = await call({ action: 'plan', queue_id: 'adaptive', jobs: candidates });
    assert.deepEqual(plan.waiting, []);
    assert.deepEqual(plan.ready.map(item => [item.job_id, item.gpus[0].uuid]),
      candidates.map(({ job }) => [job.job_id, nextGPU.uuid]));
    for (const { job } of candidates) {
      assert.equal((await call({ action: 'submit', queue_id: 'adaptive', job })).status, 'queued');
      jobs.push(job.job_id);
    }
    const concurrent = await Promise.all(candidates.map(({ job }) => waitFor(job.job_id, value => value.status === 'running')));
    assert.ok(concurrent.every(value => value.gpu_uuids[0] === nextGPU.uuid));
    fs.writeFileSync(finishPlanned, '');
    const finished = await Promise.all(candidates.map(({ job }) => waitFor(job.job_id, value => terminal.has(value.status))));
    assert.ok(finished.every(value => value.status === 'completed'));
  } finally {
    for (const id of jobs) {
      await call({ action: 'cancel', job_id: id }).catch(() => {});
      await waitFor(id, value => terminal.has(value.status), 10000);
    }
  }
});

test('a blank Linux project shares a busy GPU and replays a round after MCP disconnects', {
  skip: process.platform === 'linux' ? linuxOnly.skip : 'Requires local Linux process-group telemetry', timeout: 150000
}, async () => {
  const item = fixture();
  const output = path.join(item.directory, 'output');
  const bin = path.join(item.directory, 'bin');
  fs.mkdirSync(output);
  fs.mkdirSync(bin);
  const workload = path.join(item.directory, 'rounds.py');
  fs.copyFileSync(path.join(__dirname, 'fixtures/gpu-backfill-rounds.py'), workload);
  const python = path.join(repo, '.venv/bin/python');
  const gpu = 'GPU-round-fixture';
  const statusPath = path.join(item.directory, '.gpubackfill/jobs/rounds/status.json');
  const smi = path.join(bin, 'nvidia-smi');
  fs.writeFileSync(smi, `#!${python}\n` + `
import json, os, sys
from pathlib import Path
if any(arg.startswith('--query-gpu=') for arg in sys.argv):
    print('0, ${gpu}, Fixture NVIDIA GPU, 24000, 20000, 25')
else:
    print('${gpu}, ${process.pid}, 1600')
    try:
        state = json.loads(Path(${JSON.stringify(statusPath)}).read_text())
        pid = state['target_pid']
        if state['status'] in ('running', 'stopping') and os.getpgid(pid) == pid:
            print(f'${gpu}, {pid}, 1800')
    except (KeyError, OSError):
        pass
`, { mode: 0o700 });
  const env = { ...process.env, PATH: `${bin}:${process.env.PATH}` };
  const target = { root: item.root, python };

  function mcp(name, args = {}) {
    // Each call launches a fresh client process and closes its stdio connection.
    const messages = [
      { jsonrpc: '2.0', id: 1, method: 'initialize', params: {
        protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'rounds-fixture', version: '1' }
      } },
      { jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name, arguments: { target, ...args } } }
    ];
    const result = spawnSync(process.execPath, [path.join(repo, 'Codex/mcp/GPUBackfill/server.js')], {
      input: messages.map(JSON.stringify).join('\n') + '\n', env, encoding: 'utf8', timeout: 25000
    });
    assert.equal(result.status, 0, result.stderr || String(result.error));
    return result.stdout.trim().split('\n').map(JSON.parse).find((reply) => reply.id === 2);
  }

  const probe = mcp('gpu_probe').result.structuredContent;
  assert.equal(probe.gpus[0].processes[0].pid, process.pid);
  assert.equal(mcp('gpu_create_queue', { queue_id: 'round-queue', gpu_uuids: [gpu],
    inventory_id: probe.inventory_id, selection_confirmed: true }).result.isError, false);
  const job = { job_id: 'rounds', command: [python, workload, output, '2', '1.5'], cwd: item.root,
    memory_mib: 4096, host_memory_mib: 64, max_runtime_seconds: 120,
    resume: { stop_protocol: 'checkpoint_exit_75', grace_seconds: 10, max_restarts: 1 },
    memory_estimate: { workload_key: 'e'.repeat(64), observed_peak_mib: 1000 },
    disk: { paths: [output], growth_mib: 8, checkpoint_mib: 2, safety_mib: 1 } };
  const submit = () => mcp('gpu_submit', { queue_id: 'round-queue', job });
  const terminal = new Set(['completed', 'cancelled', 'failed', 'needs_verification']);
  const read = (pathname) => JSON.parse(fs.readFileSync(pathname, 'utf8'));
  try {
    const currentPath = path.join(item.directory, '.gpubackfill/current.json');
    const current = fs.readFileSync(currentPath, 'utf8');
    const unverified = { ...job };
    delete unverified.resume;
    const alternate = transport.loadBundle();
    alternate['worker.py'] += '\n# Unverified direct CLI submission fixture\n';
    await assert.rejects(transport.invoke(target, { action: 'submit', queue_id: 'round-queue', job: unverified }, {
      platform: 'linux', files: alternate, spawn: (command, args, options) => spawn(command, args, { ...options, env })
    }), /checkpoint_exit_75.*exclusive/);
    assert.equal(fs.readFileSync(currentPath, 'utf8'), current);
    assert.equal(fs.existsSync(statusPath), false);

    const queued = submit().result;
    assert.equal(queued.isError, false, JSON.stringify(queued));
    assert.equal(queued.structuredContent.gpu_memory.estimate_mib, 1280);
    const deadline = Date.now() + 80000;
    while (!terminal.has(read(statusPath).status) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    const settled = mcp('gpu_status', { job_id: 'rounds' }).result.structuredContent.jobs[0];
    assert.equal(settled.status, 'completed', JSON.stringify(settled));
    assert.equal(settled.attempt, 2);
    assert.equal(settled.last_attempt.returncode, 0);
    assert.equal(settled.gpu_memory.estimate_mib, 2304);
    assert.match(settled.worker_release_id, /^[a-f0-9]{64}$/);
    const first = path.join(path.dirname(statusPath), 'attempts/attempt-0001');
    assert.deepEqual(read(path.join(first, 'STOP')), { reason: 'GPU_memory_estimate_exceeded' });
    assert.equal(read(path.join(first, 'receipt.json')).returncode, 75);
    assert.equal(read(path.join(output, 'result.json')).completed, 2);
    const ledger = path.join(output, 'work.jsonl');
    const before = fs.readFileSync(ledger, 'utf8');
    const work = before.trim().split('\n').map(JSON.parse);
    const replayed = work.filter((event) => event.attempt === 'attempt-0001' && work.some((other) =>
      other.attempt === 'attempt-0002' && other.round === event.round && other.part === event.part));
    assert.ok(replayed.length > 0, 'partial work is visible and is replayed from the whole-round checkpoint');
    assert.match(submit().result.content[0].text, /job ID already exists/);
    assert.equal(fs.readFileSync(ledger, 'utf8'), before);
  } finally {
    if (fs.existsSync(statusPath) && !terminal.has(read(statusPath).status)) {
      assert.equal(mcp('gpu_cancel', { job_id: 'rounds' }).result.isError, false);
      const deadline = Date.now() + 25000;
      while (!terminal.has(read(statusPath).status) && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 200));
      }
    }
  }
});
