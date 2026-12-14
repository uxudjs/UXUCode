"""Linux NVIDIA backfill worker. Standard library; no test modes on the wire."""
import csv
import fcntl
from functools import lru_cache
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid

import checkpoint
import disk

MARGIN_MIB = 1024
HOST_CRITICAL_MIB = 256
HOST_CRITICAL_SECONDS = 15
STARTUP_TIMEOUT_SECONDS = 60
PRESSURE_INSPECTION_TIMEOUT_SECONDS = 120
PRODUCT = {'product': 'GPUBackfill', 'state_version': 2}
RUNTIME_VERSION = '5.12.1'
TERMINAL = {'completed', 'failed', 'cancelled', 'needs_verification'}
STORAGE_CHANGED = {'disk_filesystem_changed', 'disk_write_directory_changed'}
RECOVERABLE_STOPS = ('GPU_memory_headroom', 'resource_or_ledger_unavailable: admission gate busy during inspection')
POOL_FIELD = 'gpu_memory_pool_mib_per_gpu'
POOL_ENV = 'GPU_BACKFILL_GPU_MEMORY_POOL_MIB_PER_GPU'
ESTIMATE_FIELD = 'memory_estimate'
ESTIMATE_STOP = 'GPU_memory_estimate_exceeded'
HOST_ESTIMATE_FIELD = 'host_memory_estimate'
HOST_ESTIMATE_STOP = 'host_memory_estimate_exceeded'
ESTIMATE_STOPS = (ESTIMATE_STOP, HOST_ESTIMATE_STOP)
STOP_PROTOCOL = 'checkpoint_exit_75'
RESUME_REQUIRED = f'Shared jobs require resume.stop_protocol="{STOP_PROTOCOL}". Use resume.enabled=false for an exclusive GPU.'
CHECKPOINT_STOPS = (*RECOVERABLE_STOPS, *ESTIMATE_STOPS, 'host_memory_mib_headroom',
                    'host_memory_critical', 'disk_free_mib_headroom')
QUEUED_RECOVERY = 'target_never_started'
JOB_FIELDS = {'job_id', 'command', 'cwd', 'memory_mib', 'max_runtime_seconds',
              'resume', 'multi_gpu', 'host_memory_mib', 'disk', POOL_FIELD, ESTIMATE_FIELD, HOST_ESTIMATE_FIELD}


class _InspectionPending(ValueError):
    """The current sample cannot verify pressure across a concurrent change."""


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value):
        raise ValueError('invalid identifier')
    return value


def _number(value, minimum=0):
    if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
        raise ValueError('invalid finite numeric value')
    return value


def _path(value, root=None, directory=False):
    path = Path(value)
    if not path.is_absolute() or path.absolute() != path.resolve() or path.is_symlink():
        raise ValueError('absolute paths without links are required')
    if root is not None:
        try:
            path.relative_to(root)
        except ValueError:
            raise ValueError('path escapes project root')
    if directory and not path.is_dir():
        raise ValueError('directory does not exist')
    return path


def _base(root, create=False):
    root = _path(root, directory=True)
    base = _path(root / '.gpubackfill', root)
    if create:
        try:
            base.mkdir()
        except FileExistsError:
            pass
        else:
            _write(base / 'product.json', PRODUCT, exclusive=True)
    if not base.exists():
        return base
    if base.exists() and not base.is_dir():
        raise ValueError('invalid coordination directory')
    try:
        marker = _read(base / 'product.json')
    except (OSError, ValueError) as error:
        raise ValueError('unrecognized GPUBackfill ownership marker') from error
    if (marker != PRODUCT
            or type(marker['state_version']) is not int):
        raise ValueError('unrecognized GPUBackfill ownership marker')
    if create:
        for relative in ('locks', 'jobs', 'queues', 'state', 'state/reservations', 'state/queue-control'):
            path = _path(base / relative, root)
            path.mkdir(exist_ok=True)
    return base


def _boot_id():
    value = Path('/proc/sys/kernel/random/boot_id').read_text(encoding='ascii').strip()
    if not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', value):
        raise ValueError('invalid host boot identity')
    return value


def _read(path):
    path = _path(path)
    for _ in range(2):
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('expected a regular JSON file')
        descriptor = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'r', encoding='utf-8') as stream:
            after = os.fstat(stream.fileno())
            if (before.st_dev, before.st_ino) == (after.st_dev, after.st_ino):
                return json.load(stream)
    raise ValueError('file changed while opening')


def _write(path, value, exclusive=False):
    path = _path(path)
    if path.exists() and not path.is_file():
        raise ValueError('invalid JSON destination')
    data = (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True) + '\n').encode('utf-8')
    pending = path if exclusive else path.with_name(path.name + '.' + uuid.uuid4().hex + '.pending')
    descriptor = os.open(str(pending), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    if not exclusive:
        os.replace(str(pending), str(path))
    checkpoint._sync(path.parent)


def _lock(path, shared=False, existing=False):
    path = _path(path)
    flags = os.O_RDONLY if existing else os.O_RDWR | os.O_CREAT
    descriptor = os.open(str(path), flags | os.O_NOFOLLOW, 0o600)
    stream = os.fdopen(descriptor, 'rb' if existing else 'a+b')
    try:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('lease must be a regular file')
        fcntl.flock(stream, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        return stream
    except BlockingIOError:
        stream.close()
        return None
    except BaseException:
        stream.close()
        raise


def snapshot(root):
    """Bounded read-only telemetry; unsupported/unknown fields fail closed."""
    text = subprocess.check_output(['nvidia-smi', '--query-gpu=index,uuid,name,memory.total,memory.free,utilization.gpu',
                                    '--format=csv,noheader,nounits'], text=True, timeout=15)
    process_text = subprocess.check_output(['nvidia-smi', '--query-compute-apps=gpu_uuid,pid,used_gpu_memory',
                                            '--format=csv,noheader,nounits'], text=True, timeout=15)
    cards = []
    for row in csv.reader(io.StringIO(text)):
        if not row:
            continue
        if len(row) != 6:
            raise ValueError('invalid NVIDIA GPU telemetry')
        index, identifier, model, total, free, utilization = [v.strip() for v in row]
        if not re.fullmatch(r'[0-9]+', index) or not re.fullmatch(r'GPU-[A-Za-z0-9-]+', identifier) or not model:
            raise ValueError('invalid NVIDIA GPU identity')
        total, free, utilization = (_number(float(v)) for v in (total, free, utilization))
        if total <= 0 or free > total or utilization > 100:
            raise ValueError('invalid NVIDIA GPU resources')
        cards.append(dict(index=int(index), uuid=identifier, name=model, memory_total_mib=total,
                          memory_free_mib=free, utilization=utilization, processes=[]))
    by_uuid = {g['uuid']: g for g in cards}
    if len(by_uuid) != len(cards):
        raise ValueError('duplicate GPU UUID')
    seen = set()
    for row in csv.reader(io.StringIO(process_text)):
        if not row:
            continue
        if len(row) != 3:
            raise ValueError('invalid NVIDIA process telemetry')
        identifier, pid, used = [v.strip() for v in row]
        if identifier not in by_uuid or not re.fullmatch(r'[1-9][0-9]*', pid) or (identifier, pid) in seen:
            raise ValueError('invalid NVIDIA compute identity')
        seen.add((identifier, pid))
        by_uuid[identifier]['processes'].append(dict(pid=int(pid), used_mib=_number(float(used))))
    available = _host_available_mib()
    return dict(gpus=cards, host_memory_mib=available, host_observed_at=time.monotonic(),
                disk_free_mib=shutil.disk_usage(str(root)).free / 1048576)


def _host_available_mib():
    memory = subprocess.check_output(['free', '-b'], text=True, timeout=5, env=dict(os.environ, LC_ALL='C'))
    rows = [line.split() for line in memory.splitlines() if line.strip()]
    header = ['total', 'used', 'free', 'shared', 'buff/cache', 'available']
    if len(rows) < 2 or rows[0] != header or rows[1][0] != 'Mem:' or len(rows[1]) != 7:
        raise ValueError('invalid host memory telemetry')
    values = [int(v) for v in rows[1][1:]]
    if values[0] <= 0 or any(v < 0 or v > values[0] for v in values):
        raise ValueError('invalid host memory range')
    return values[-1] / 1048576


def _inventory(cards):
    identity = sorted((g['uuid'], g['name'], g['memory_total_mib']) for g in cards)
    if len({g[0] for g in identity}) != len(identity):
        raise ValueError('duplicate GPU identity')
    return checkpoint.request_identity(identity)


def _queue(base, identifier):
    value = _read(base / 'queues' / (_id(identifier) + '.json'))
    required = {'version', 'queue_id', 'gpu_uuids', 'inventory_id', 'allow_external'}
    if (not isinstance(value, dict) or set(value) != required or value['version'] != 1
            or value['queue_id'] != identifier or type(value['allow_external']) is not bool
            or not isinstance(value['gpu_uuids'], list) or not value['gpu_uuids']
            or any(not isinstance(v, str) or not re.fullmatch(r'GPU-[A-Za-z0-9-]+', v) for v in value['gpu_uuids'])
            or len(set(value['gpu_uuids'])) != len(value['gpu_uuids'])
            or not isinstance(value['inventory_id'], str) or not re.fullmatch(r'[0-9a-f]{64}', value['inventory_id'])):
        raise ValueError('invalid queue ledger')
    return value


def _queue_views(base, queue_id=None):
    ids = [queue_id] if queue_id else [path.stem for path in sorted(_path(base / 'queues', base).glob('*.json'))]
    return [dict(_queue(base, key), paused=_paused(base, key)) for key in ids]


def _check_queue(base, request):
    expected = {key: request[key] for key in ('queue_id', 'gpu_uuids', 'inventory_id', 'allow_external')}
    expected['version'] = 1
    if _queue(base, request['queue_id']) != expected:
        raise ValueError('immutable queue changed')


def _paused(base, queue_id):
    path = base / 'state/queue-control' / (queue_id + '.json')
    if not path.exists():
        return False
    value = _read(path)
    if not isinstance(value, dict) or set(value) != {'paused'} or type(value['paused']) is not bool:
        raise ValueError('invalid queue control ledger')
    return value['paused']


def validate_job(job, root, queue, *, sample=None):
    if not isinstance(job, dict) or set(job) - JOB_FIELDS:
        raise ValueError('unknown task fields')
    required = {'job_id', 'command', 'cwd', 'memory_mib', 'host_memory_mib', 'max_runtime_seconds', 'disk'}
    if not required.issubset(job):
        raise ValueError('missing task fields')
    result = dict(job)
    _id(job['job_id'])
    if (not isinstance(job['command'], list) or not job['command']
            or any(not isinstance(v, str) or not v or '\x00' in v for v in job['command'])):
        raise ValueError('command must be a nonempty argument array')
    executable = Path(job['command'][0])
    if not executable.is_absolute() or not executable.is_file() or not os.access(str(executable), os.X_OK):
        raise ValueError('command executable must be an existing absolute executable path')
    result['cwd'] = str(_path(job['cwd'], _path(root, directory=True), directory=True))
    _number(job['memory_mib'], 1)
    if job['max_runtime_seconds'] is not None:
        _number(job['max_runtime_seconds'], 0.001)
    result['host_memory_mib'] = _number(job['host_memory_mib'], 1)
    result['enforce_host_memory'] = True
    resume = job.get('resume')
    if not isinstance(resume, dict) or set(resume) - {'enabled', 'grace_seconds', 'max_restarts', 'stop_protocol'}:
        raise ValueError(RESUME_REQUIRED)
    enabled = resume.get('enabled', True)
    if (type(enabled) is not bool or (enabled and resume.get('stop_protocol') != STOP_PROTOCOL)
            or (not enabled and 'stop_protocol' in resume)):
        raise ValueError(RESUME_REQUIRED)
    grace = _number(resume.get('grace_seconds', 60), 1)
    retries = resume.get('max_restarts', 3 if enabled else 0)
    if grace > 600 or type(retries) is not int or not 0 <= retries <= 10000:
        raise ValueError('invalid recovery budget')
    result['resume'] = dict(enabled=enabled, grace_seconds=grace, max_restarts=retries)
    if enabled:
        result['resume']['stop_protocol'] = STOP_PROTOCOL
    result['disk_basis'] = disk.prepare(_path(root, directory=True), job['disk'])
    result.update(queue_id=queue['queue_id'], gpu_uuids=queue['gpu_uuids'],
                  inventory_id=queue['inventory_id'], allow_external=queue['allow_external'])
    current = sample if sample is not None else snapshot(root)
    if _inventory(current['gpus']) != queue['inventory_id']:
        raise ValueError('hardware inventory changed; probe and select again')
    cards = [g for g in current['gpus'] if g['uuid'] in queue['gpu_uuids']]
    multi = job.get('multi_gpu')
    if multi is not None:
        if (not isinstance(multi, dict) or set(multi) - {'sharding_supported', 'gpu_count', 'memory_mib_per_gpu', 'compatible_models'}
                or multi.get('sharding_supported') is not True or type(multi.get('gpu_count')) is not int
                or not 2 <= multi['gpu_count'] <= len(cards)
                or not isinstance(multi.get('memory_mib_per_gpu'), list)
                or len(multi['memory_mib_per_gpu']) != multi['gpu_count']):
            raise ValueError('multi-GPU requires existing sharding and explicit per-card budgets')
        for budget in multi['memory_mib_per_gpu']:
            _number(budget, 1)
        models = multi.get('compatible_models')
        if (not isinstance(models, list) or not models or any(not isinstance(v, str) or not v for v in models)
                or len(set(models)) != len(models)):
            raise ValueError('invalid compatible GPU models')
        cards = [g for g in cards if g['name'] in models]
        if not cards:
            raise ValueError('no selected GPU matches the declared compatible models')
    maximum = max(g['memory_total_mib'] - MARGIN_MIB for g in cards)
    if job['memory_mib'] > maximum:
        if multi is None:
            raise ValueError('task exceeds every single GPU; provide a verified sharding adapter')
        candidates = sorted((g['memory_total_mib'] - MARGIN_MIB for g in cards), reverse=True)
        budgets = sorted(multi['memory_mib_per_gpu'], reverse=True)
        if len(candidates) < len(budgets) or any(b > c for b, c in zip(budgets, candidates)):
            raise ValueError('per-card sharding budgets do not fit the selected GPU models')
        result['gpu_count'] = multi['gpu_count']
    else:
        result['gpu_count'] = 1
    if POOL_FIELD in job:
        pool = job[POOL_FIELD]
        budgets = [job['memory_mib']] if result['gpu_count'] == 1 else multi['memory_mib_per_gpu']
        if (not isinstance(pool, list) or len(pool) != len(budgets)
                or any(type(amount) is not int or not 0 < amount <= budget for amount, budget in zip(pool, budgets))):
            raise ValueError('GPU memory pool requires one positive MiB value per GPU within its peak budget')
    if ESTIMATE_FIELD in job:
        estimate = job[ESTIMATE_FIELD]
        if (not isinstance(estimate, dict) or set(estimate) - {'workload_key', 'observed_peak_mib'}
                or not isinstance(estimate.get('workload_key'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', estimate['workload_key'])):
            raise ValueError('GPU memory estimate requires a 64-character workload key')
        if (not enabled or multi is not None or type(job['memory_mib']) is not int
                or len({(g['name'], g['memory_total_mib']) for g in cards}) != 1):
            raise ValueError('GPU memory estimate requires a homogeneous single-GPU checkpoint job and an integer cap')
        if 'observed_peak_mib' in estimate:
            peak = estimate['observed_peak_mib']
            if type(peak) is not int or not 0 < peak <= job['memory_mib']:
                raise ValueError('measured GPU memory peak must fit the authorized cap')
    if HOST_ESTIMATE_FIELD in job:
        estimate = job[HOST_ESTIMATE_FIELD]
        if (not enabled or type(job['host_memory_mib']) is not int or not isinstance(estimate, dict)
                or set(estimate) - {'workload_key', 'calibration'}
                or not isinstance(estimate.get('workload_key'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', estimate['workload_key'])
                or ('calibration' in estimate and estimate['calibration'] is not True)):
            raise ValueError('host memory estimation requires a shared checkpoint job, an integer cap and a workload key')
    return result


def _active(base):
    result = []
    for path in sorted((base / 'state/reservations').glob('*.json')):
        # A released UUID is never reused. Only parse records whose lease is still held.
        probe = _lock(path.with_suffix('.lock'), shared=True, existing=True)
        if probe is not None:
            probe.close()
            continue
        value = _read(path)
        required = {'version', 'reservation_id', 'job_id', 'attempt', 'gpus', 'exclusive',
                    'host_memory_mib', 'disk', 'pgid'}
        if (not isinstance(value, dict) or set(value) != required or value['version'] != 2
                or value['reservation_id'] != path.stem or not re.fullmatch(r'[0-9a-f]{32}', path.stem)
                or type(value['exclusive']) is not bool or not isinstance(value['gpus'], list) or not value['gpus']):
            raise ValueError('invalid reservation ledger')
        _id(value['job_id'])
        if not re.fullmatch(r'attempt-[0-9]{4,}', str(value['attempt'])):
            raise ValueError('invalid reservation attempt')
        for gpu in value['gpus']:
            if not isinstance(gpu, dict) or set(gpu) != {'uuid', 'memory_mib'} or not re.fullmatch(r'GPU-[A-Za-z0-9-]+', str(gpu['uuid'])):
                raise ValueError('invalid reservation GPU')
            _number(gpu['memory_mib'], 1)
        if len(set(g['uuid'] for g in value['gpus'])) != len(value['gpus']):
            raise ValueError('duplicate reserved GPU')
        _number(value['host_memory_mib'], 1)
        disk.validate_state(value['disk'])
        if value['pgid'] is not None and (type(value['pgid']) is not int or value['pgid'] <= 0):
            raise ValueError('invalid reservation process group')
        result.append(value)
    groups = [r['pgid'] for r in result if r['pgid'] is not None]
    if len(groups) != len(set(groups)):
        raise ValueError('ambiguous reservation process group')
    return result


def _usage(card, reservations, allow_external, *, admission=True):
    total, free, utilization = (_number(card[k]) for k in ('memory_total_mib', 'memory_free_mib', 'utilization'))
    if total <= 0 or free > total or utilization > 100 or not isinstance(card['processes'], list):
        raise ValueError('invalid GPU sample')
    observed = {r['reservation_id']: 0 for r in reservations}
    seen = set()
    used_total = 0
    for process in card['processes']:
        pid = process['pid']
        if type(pid) is not int or pid <= 0 or pid in seen:
            raise ValueError('invalid GPU process sample')
        seen.add(pid)
        used = _number(process['used_mib'])
        used_total += used
        if used_total > total or (admission and used_total > total - free):
            raise ValueError('GPU process memory exceeds sampled device usage')
        try:
            group = os.getpgid(pid)
        except ProcessLookupError as error:
            raise _InspectionPending('GPU process exited during inspection') from error
        except OSError as error:
            raise ValueError('GPU process changed or cannot be attributed') from error
        matches = [r for r in reservations if r['pgid'] == group
                   and any(g['uuid'] == card['uuid'] for g in r['gpus'])]
        if not matches:
            if not allow_external:
                return None
        else:
            observed[matches[0]['reservation_id']] += used
    if not seen and utilization and not allow_external:
        return None
    return observed


def _host_usage_mib(group):
    """Sum proportional resident memory for the target process group."""
    total_kib = 0
    observed = False
    for process in Path('/proc').iterdir():
        if not process.name.isdecimal():
            continue
        pid = int(process.name)
        try:
            if os.getpgid(pid) != group:
                continue
            with (process / 'smaps_rollup').open(encoding='utf-8') as memory:
                pss = next((line.split() for line in memory if line.startswith('Pss:')), None)
            if os.getpgid(pid) != group:
                raise _InspectionPending('host process group changed during inspection')
        except (FileNotFoundError, ProcessLookupError):
            continue
        if pss is None or len(pss) != 3 or pss[2] != 'kB' or not pss[1].isdecimal():
            raise ValueError('invalid proportional host memory telemetry')
        total_kib += int(pss[1])
        observed = True
    if not observed:
        raise _InspectionPending('host process group exited during inspection')
    return total_kib / 1024


def _leader_start_ticks(pid):
    header, sep, tail = (Path('/proc') / str(pid) / 'stat').read_text(encoding='utf-8').rpartition(') ')
    fields = tail.split()
    if (not sep or not header.startswith(str(pid) + ' (') or len(fields) < 20
            or fields[0] in ('Z', 'X') or (int(fields[2]), int(fields[3])) != (pid, pid)):
        raise ValueError('unverifiable host process leader')
    return int(fields[19])


def _leader_anon_mib(pid, start):
    if _leader_start_ticks(pid) != start:
        raise ValueError('host process start identity changed')
    with (Path('/proc') / str(pid) / 'smaps_rollup').open(encoding='utf-8') as memory:
        pss = next((line.split() for line in memory if line.startswith('Pss_Anon:')), [])
    if (len(pss) != 3 or pss[2] != 'kB' or not pss[1].isdecimal()
            or _leader_start_ticks(pid) != start):
        raise ValueError('unverifiable anonymous host memory')
    return int(pss[1]) // 1024


def _same_host_leader(identity):
    if identity is None:
        return False
    try:
        return _leader_start_ticks(identity['pid']) == identity['start_ticks']
    except (OSError, ValueError):
        return False


def _sample_for_admission(root, base, active):
    sample = snapshot(root)
    observed_at = sample.get('host_observed_at')
    if observed_at is None or not any(r['pgid'] is not None for r in active):
        return sample
    try:
        boot = _boot_id()
    except (OSError, ValueError):
        return sample
    first, identities = {}, {}
    for reservation in active:
        identifier, pid = reservation['reservation_id'], reservation['pgid']
        if pid is None:
            continue
        try:
            proof = _read(base / 'state/reservations' / (identifier + '.host-identity'))
            if (not isinstance(proof, dict) or set(proof) != {'boot_id', 'pid', 'start_ticks'}
                    or proof['boot_id'] != boot or type(proof['pid']) is not int or proof['pid'] != pid
                    or type(proof['start_ticks']) is not int or proof['start_ticks'] < 0):
                continue
            first[identifier] = _leader_anon_mib(pid, proof['start_ticks'])
            identities[identifier] = pid, proof['start_ticks']
        except (OSError, ValueError):
            continue
    if not first:
        return sample
    try:
        available = min(sample['host_memory_mib'], _host_available_mib())
    except (OSError, ValueError, subprocess.SubprocessError):
        return sample
    verified = {}
    for identifier, (pid, start) in identities.items():
        try:
            verified[identifier] = min(first[identifier], _leader_anon_mib(pid, start))
        except (OSError, ValueError):
            continue
    if time.monotonic() - observed_at > 2:
        return sample
    return dict(sample, host_memory_mib=available, host_resident_mib=verified)


def _admission_inputs(root, base, read_active=None):
    read_active = read_active or _active
    active = read_active(base)
    sample = _admission_sample(root, base, active)
    if (sample.get('host_resident_mib') or sample.get('host_estimates_mib')) and read_active(base) != active:
        raise _InspectionPending('reservation ledger changed during host memory inspection')
    return sample, active


def _host_budget(request):
    return request.get('host_admission_mib', request['host_memory_mib'])


def _admission_sample(root, base, active):
    sample = _sample_for_admission(root, base, active)
    resident = sample.get('host_resident_mib', {})
    estimates = {}
    for record in active:
        identifier = record['reservation_id']
        if record['pgid'] is not None and identifier not in resident:
            continue
        try:
            budget = _read(base / 'state/reservations' / (identifier + '.host-budget'))
            job_id = record['job_id']
            saved, request_id = _job_request(base / 'jobs' / job_id, job_id)
            estimate = saved[HOST_ESTIMATE_FIELD]['estimate_mib']
            if (type(estimate) is int and 0 < estimate < saved['host_memory_mib'] == record['host_memory_mib']
                    and budget == dict(job_id=job_id, request_id=request_id, attempt=record['attempt'], estimate_mib=estimate)):
                estimates[identifier] = estimate
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return dict(sample, host_estimates_mib=estimates)


def _host_reservations(sample, active):
    resident = sample.get('host_resident_mib', {})
    estimates = sample.get('host_estimates_mib', {})
    budgets = [(r['reservation_id'], estimates.get(r['reservation_id'], r['host_memory_mib'])) for r in active]
    credit = sum(min(budget, resident.get(identifier, 0)) for identifier, budget in budgets)
    return dict(available_mib=_number(sample['host_memory_mib']), resident_credit_mib=credit,
                remaining_reserved_mib=sum(budget for _, budget in budgets) - credit,
                emergency_floor_mib=HOST_CRITICAL_MIB)


class Reservation:
    def __init__(self, base, record, gpu_locks, slot_lock, write_directories):
        self.base, self.record = base, record
        self.uuids = [g['uuid'] for g in record['gpus']]
        self.gpu_locks, self.slot_lock = gpu_locks, slot_lock
        self.path = base / 'state/reservations' / (record['reservation_id'] + '.json')
        self.pending_disk = None
        self.write_directories = write_directories
        self.gpu_peak_mib = 0
        self.host_pressure_since = None
        self.host_sample = None
        self.host_admission_mib = record['host_memory_mib']
        self.host_identity = None
        self.host_peak_mib = self.host_verified_peak_mib = 0
        self.host_progress = None

    @property
    def fds(self):
        return tuple(s.fileno() for s in self.gpu_locks + [self.slot_lock])

    def set_process(self, pid):
        if self.record['pgid'] is not None or os.getpgid(pid) != pid:
            raise ValueError('target must lead its newly created process group')
        try:
            proof = dict(boot_id=_boot_id(), pid=pid, start_ticks=_leader_start_ticks(pid))
            _write(self.path.with_suffix('.host-identity'), proof, exclusive=True)
            self.host_identity = proof
        except (OSError, ValueError):
            pass  # An unverified process retains its full host memory reservation.
        self.record = dict(self.record, pgid=pid)
        _write(self.path, self.record)

    def close(self):
        # Close, never LOCK_UN: descendants inherit this open-file-description lease.
        for stream in self.gpu_locks + ([self.slot_lock] if self.slot_lock else []):
            stream.close()
        self.gpu_locks, self.slot_lock = [], None

    def released(self):
        stream = _lock(self.path.with_suffix('.lock'), shared=True, existing=True)
        if stream is None:
            return False
        stream.close()
        return True


def _capacities(request, sample, active, note_wait=None, *, conflicts=disk.conflicts):
    if _inventory(sample['gpus']) != request['inventory_id']:
        raise ValueError('hardware inventory changed; select again')
    host = _host_reservations(sample, active)
    host_required = _host_budget(request) + host['remaining_reserved_mib']
    if host['available_mib'] < max(host['emergency_floor_mib'], host_required):
        if note_wait is not None:
            note_wait('host_memory_mib_headroom')
        return []
    if (_number(sample['disk_free_mib']) - sum(disk.total(r['disk']) for r in active)
            < disk.total(request['disk'])):
        if note_wait is not None:
            note_wait('disk_free_mib_headroom')
        return []
    paths = tuple(request['disk']['paths'])
    if any(conflicts(paths, tuple(r['disk']['paths'])) for r in active):
        if note_wait is not None:
            note_wait('disk_write_path_reserved')
        return []
    result = []
    for card in sample['gpus']:
        if card['uuid'] not in request['gpu_uuids']:
            continue
        same = [r for r in active if any(g['uuid'] == card['uuid'] for g in r['gpus'])]
        if any(r['exclusive'] for r in same):
            continue
        if not request['resume']['enabled'] and (same or card['processes'] or card['utilization'] != 0):
            continue
        observed = _usage(card, same, request['allow_external'])
        if observed is None:
            continue
        unallocated = peak_total = 0
        over = False
        for reservation in same:
            budget = next(g['memory_mib'] for g in reservation['gpus'] if g['uuid'] == card['uuid'])
            peak_total += budget
            usage = observed[reservation['reservation_id']]
            over = over or usage > budget
            unallocated += max(0, budget - usage)
        if not over:
            capacity = min(card['memory_free_mib'] - unallocated, card['memory_total_mib'] - peak_total) - MARGIN_MIB
            result.append((card, capacity))
    return sorted(result, key=lambda item: (item[1], item[0]['uuid']))


def _gpu_budgets(request):
    return ([request['memory_mib']] if request['gpu_count'] == 1
            else request['multi_gpu']['memory_mib_per_gpu'])


def _placement(request, candidates, claim=None):
    budgets = _gpu_budgets(request)
    multi = request.get('multi_gpu')
    chosen = [None] * len(budgets)
    chosen_ids = set()
    for rank, budget in sorted(enumerate(budgets), key=lambda item: -item[1]):
        busy = too_small = False
        for card, free in candidates:
            identifier = card['uuid']
            if identifier in chosen_ids or (multi is not None and card['name'] not in multi['compatible_models']):
                continue
            if free < budget:
                too_small = True
                continue
            if claim is not None and not claim(identifier):
                busy = True
                continue
            chosen_ids.add(identifier)
            chosen[rank] = dict(uuid=identifier, memory_mib=budget)
            break
        else:
            if busy:
                return None, 'GPU_lease_busy'
            return None, 'GPU_memory_headroom' if too_small else 'no_admitted_GPU'
    return chosen, None


def acquire(root, request, attempt, disk_state=None, *, note_wait=None, note_sample=None):
    base = _base(root, create=True)
    wait_reasons = []
    observed = None

    def report(reason):
        if observed is not None:
            note_sample(dict(observed, reason=reason))

    def blocked(reason):
        reason = wait_reasons[0] if wait_reasons else reason
        report(reason)
        if note_wait is not None:
            note_wait(reason)
        return None

    def capacities_now():
        nonlocal observed
        sampled, active = _admission_inputs(root, base)
        candidates = _capacities(request, sampled, active, note_wait=wait_reasons.append)
        if note_sample is not None:
            observed = dict(sampled_at=time.time(), host_memory=_host_reservations(sampled, active),
                            disk_free_mib=sampled['disk_free_mib'],
                            gpus=[dict(uuid=card['uuid'], memory_free_mib=card['memory_free_mib'])
                                  for card in sampled['gpus'] if card['uuid'] in request['gpu_uuids']])
        return candidates

    gate = _lock(base / 'locks/admission.lock')
    if gate is None:
        return blocked('admission_gate_busy')
    handles, slot = [], None
    try:
        basis = disk.prepare(Path(root), request['disk'])
        if basis['filesystem'] != request['disk_basis']['filesystem']:
            raise ValueError('disk filesystem changed since submission')
        effective = disk_state or disk.initial(request['disk'], request['disk_basis'])
        disk.validate_state(effective)
        request = dict(request, disk=effective)
        write_directories = disk.directory_identities(root, effective['paths'], effective['filesystem'])
        candidates = capacities_now()

        def claim(identifier):
            stream = _lock(base / 'locks' / (identifier + '.lock'), shared=request['resume']['enabled'])
            if stream is None:
                return False
            handles.append(stream)
            return True

        chosen, unavailable = _placement(request, candidates, claim)
        if unavailable:
            return blocked(unavailable)
        fresh = {c['uuid']: free for c, free in capacities_now()}
        if any(fresh.get(g['uuid'], -1) < g['memory_mib'] for g in chosen):
            return blocked('GPU_capacity_changed')
        identifier = uuid.uuid4().hex
        slot = _lock(base / 'state/reservations' / (identifier + '.lock'))
        record = dict(version=2, reservation_id=identifier, job_id=request['job_id'], attempt=attempt,
                      gpus=chosen, exclusive=not request['resume']['enabled'], pgid=None,
                      host_memory_mib=request['host_memory_mib'], disk=dict(effective, sequence=0))
        reservation = Reservation(base, record, handles, slot, write_directories)
        reservation.host_admission_mib = _host_budget(request)
        if reservation.host_admission_mib < record['host_memory_mib']:
            _write(reservation.path.with_suffix('.host-budget'),
                   dict(job_id=record['job_id'], request_id=request['host_request_id'], attempt=attempt,
                        estimate_mib=reservation.host_admission_mib), exclusive=True)
        _write(reservation.path, record, exclusive=True)
        handles, slot = [], None
        report(None)
        return reservation
    finally:
        for stream in handles + ([slot] if slot else []):
            stream.close()
        gate.close()


def _inspection_active(base, *, existing=True):
    gate = _lock(base / 'locks/admission.lock', shared=True, existing=existing)
    if gate is None:
        raise _InspectionPending('admission gate busy during inspection')
    with gate:
        return _active(base)


def _pressure(root, request, reservation):
    effective_disk = reservation.record['disk']
    if disk.filesystem(root) != effective_disk['filesystem']:
        return 'disk_filesystem_changed'
    try:
        directories = disk.directory_identities(root, effective_disk['paths'], effective_disk['filesystem'])
    except disk.WriteDirectoryChanged:
        return 'disk_write_directory_changed'
    if directories != reservation.write_directories:
        return 'disk_write_directory_changed'
    # Lease release can cross telemetry even when ledger writes are serialized.
    active = _inspection_active(reservation.base)
    group = reservation.record['pgid']
    admitting = group is None
    sample = _admission_sample(root, reservation.base, active) if admitting else snapshot(root)
    if _inventory(sample['gpus']) != request['inventory_id']:
        return 'hardware_inventory_changed'
    if _inspection_active(reservation.base) != active:
        raise _InspectionPending('reservation ledger changed during inspection')
    if not any(r['reservation_id'] == reservation.record['reservation_id'] for r in active):
        return 'reservation_missing'
    reason = None
    host_available = _number(sample['host_memory_mib'])
    if admitting:
        host = reservation.host_sample = _host_reservations(sample, active)
        if host_available < max(host['emergency_floor_mib'], host['remaining_reserved_mib']):
            reason = 'host_memory_mib_headroom'
    else:
        identity = reservation.host_identity if HOST_ESTIMATE_FIELD in request else None
        measuring = _same_host_leader(identity)
        host_used = _host_usage_mib(group) if request.get('enforce_host_memory') else None
        host_limit = reservation.record['host_memory_mib']
        reservation.host_sample = dict(available_mib=host_available, used_mib=host_used, limit_mib=host_limit)
        if HOST_ESTIMATE_FIELD in request and host_used is not None:
            peak = math.ceil(host_used)
            reservation.host_peak_mib = max(reservation.host_peak_mib, peak)
            if measuring and _same_host_leader(identity):
                reservation.host_verified_peak_mib = max(reservation.host_verified_peak_mib, peak)
                if effective_disk['step'] > 0:
                    reservation.host_progress = effective_disk['sequence'], effective_disk['step']
            reservation.host_sample.update(estimate_mib=reservation.host_admission_mib, metric='process_group_pss')
        if host_used is not None and host_used > host_limit:
            return 'host_memory_budget_exceeded'
        if host_available >= HOST_CRITICAL_MIB:
            reservation.host_pressure_since = None
        else:
            now = time.monotonic()
            if reservation.host_pressure_since is None:
                reservation.host_pressure_since = now
            if host_available == 0 or now - reservation.host_pressure_since >= HOST_CRITICAL_SECONDS:
                reason = 'host_memory_critical'
        if reason is None and host_used is not None and host_used > reservation.host_admission_mib:
            reason = HOST_ESTIMATE_STOP
    if reason is None and _number(sample['disk_free_mib']) < sum(disk.total(r['disk']) for r in active):
        reason = 'disk_free_mib_headroom'
    cards = {g['uuid']: g for g in sample['gpus']}
    for selected in reservation.record['gpus']:
        card = cards.get(selected['uuid'])
        if card is None:
            return 'GPU_missing'
        if not admitting:
            usage = _usage(card, [reservation.record], allow_external=True, admission=False)
            own_usage = usage[reservation.record['reservation_id']]
            if ESTIMATE_FIELD in request:
                reservation.gpu_peak_mib = max(reservation.gpu_peak_mib, math.ceil(own_usage))
            if own_usage > selected['memory_mib']:
                return 'GPU_memory_budget_exceeded'
            continue
        same = [r for r in active if any(g['uuid'] == card['uuid'] for g in r['gpus'])]
        usage = _usage(card, same, request['allow_external'] and not reservation.record['exclusive'])
        if usage is None:
            if reason in (None, 'GPU_memory_headroom'):
                reason = 'external_GPU_process'
            continue
        remaining = 0
        for item in same:
            budget = next(g['memory_mib'] for g in item['gpus'] if g['uuid'] == card['uuid'])
            if usage[item['reservation_id']] > budget:
                return 'GPU_memory_budget_exceeded'
            remaining += max(0, budget - usage[item['reservation_id']])
        if card['memory_free_mib'] - remaining < MARGIN_MIB:
            reason = reason or 'GPU_memory_headroom'
    return reason


def _disk_status(root, reservation=None, active=None):
    if active is None:
        active = _active(_base(root))
    return dict(sampled_at=time.time(), free_mib=shutil.disk_usage(str(root)).free / disk.MIB,
                reserved_mib=sum(disk.total(r['disk']) for r in active),
                effective=_disk_view(reservation.record['disk']) if reservation else None)


def _disk_view(value):
    view = dict((key, value[key]) for key in ('paths', 'filesystem', 'growth_mib', 'checkpoint_mib',
                                            'safety_mib', 'sequence', 'step', 'mode'))
    return dict(view, total_mib=disk.total(value), basis=dict(files=len(value['baseline']),
                allocated_bytes=sum(v['allocated_bytes'] for v in value['baseline'].values())))


def _disk_update(root, request, reservation, attempt):
    path = attempt / 'disk-request.json'
    if not path.exists():
        return None
    report = _read(path)
    identity = dict(job_id=request['job_id'], request_id=checkpoint.request_identity(request),
                    attempt=attempt.name)
    if (not isinstance(report, dict) or set(report) != set(identity) | {'growth_mib', 'checkpoint_mib', 'progress'}
            or any(report[k] != v for k, v in identity.items())):
        raise ValueError('disk report request or attempt identity changed')
    sequence = report['progress'].get('sequence') if isinstance(report['progress'], dict) else None
    response_path = attempt / 'disk-response.json'
    previous = _read(response_path)
    if type(sequence) is int and sequence == previous['sequence']:
        if previous.get('report_id') != checkpoint.request_identity(report):
            raise ValueError('disk report replay changed bytes')
        return None
    gate = _lock(reservation.base / 'locks/admission.lock')
    if gate is None:
        return None
    try:
        state = reservation.record['disk']
        if type(sequence) is not int or sequence != state['sequence'] + 1:
            raise ValueError('stale disk update sequence')
        accepted, reason, candidate = False, None, None
        try:
            if disk.directory_identities(root, state['paths'], state['filesystem']) != reservation.write_directories:
                raise disk.WriteDirectoryChanged('disk write directory was replaced')
            candidate = disk.revise(state, request['disk'], {k: report[k] for k in ('growth_mib', 'checkpoint_mib', 'progress')})
            active = _active(reservation.base)
            if not any(r['reservation_id'] == reservation.record['reservation_id'] for r in active):
                raise ValueError('disk reservation lease missing')
            available = shutil.disk_usage(str(root)).free / disk.MIB
            others = sum(disk.total(r['disk']) for r in active
                         if r['reservation_id'] != reservation.record['reservation_id'])
            if available < others + disk.total(candidate):
                reason = 'disk_headroom'
                reservation.pending_disk = candidate
            else:
                accepted = True
        except disk.WriteDirectoryChanged:
            reason = 'disk_write_directory_changed'
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            reason = str(error)
        effective = candidate if accepted else dict(state, sequence=sequence)
        reservation.record = dict(reservation.record, disk=effective)
        _write(reservation.path, reservation.record)
        if not accepted:
            stop = attempt / 'STOP'
            _write(stop, dict(reason='disk_update_denied: ' + str(reason)), exclusive=not stop.exists())
        _write(response_path, dict(identity, sequence=sequence, accepted=accepted, reason=reason,
                                   disk=effective, report_id=checkpoint.request_identity(report)))
        if reason in STORAGE_CHANGED:
            return reason
        return None if accepted else 'disk_update_denied: ' + str(reason)
    finally:
        gate.close()


def _signal(child, signum):
    # child was created here with start_new_session; never signal telemetry PIDs.
    try:
        os.killpg(child.pid, signum)
    except ProcessLookupError:
        pass


def _job_lock(path, descriptor, busy):
    if descriptor is None:
        stream = _lock(path, existing=True)
        if stream is None:
            raise ValueError(busy)
        return stream
    if type(descriptor) is not int or descriptor <= 2:
        raise ValueError('invalid inherited job lease')
    stream = os.fdopen(descriptor, 'rb')
    try:
        expected, actual = _path(path).lstat(), os.fstat(descriptor)
        if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(expected, actual):
            raise ValueError('inherited job lease identity changed')
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return stream
    except BaseException:
        stream.close()
        raise


def _job_request(job, job_id):
    request = _read(job / 'request.json')
    request_id = checkpoint.request_identity(request)
    if (not isinstance(request, dict) or request.get('job_id') != job_id
            or _read(job / 'identity.json') != {'request_id': request_id}):
        raise ValueError('immutable request changed')
    return request, request_id


def _completed_attempt(job, state):
    number = state.get('attempt')
    if state.get('status') != 'completed' or type(number) is not int or not 1 <= number < 2 ** 53:
        return False
    attempt = _path(job / 'attempts' / ('attempt-%04d' % number), job, directory=True)
    receipt = _read(attempt / 'receipt.json')
    return (isinstance(receipt, dict) and set(receipt) == {'reason', 'returncode', 'runtime_seconds'}
            and type(receipt['returncode']) is int and receipt['returncode'] == 0
            and receipt['reason'] is None and not _path(attempt / 'STOP').exists()
            and state.get('last_attempt') == dict(receipt, attempt=number))


def _historical_gpu_peak(base, request):
    workload = request[ESTIMATE_FIELD]['workload_key']
    peak = 0
    for job in (base / 'jobs').iterdir():
        try:
            state = _read(job / 'status.json')
            if state['status'] != 'completed':
                continue
            memory = state.get('gpu_memory', {})
            observed = memory.get('observed_peak_mib')
            if memory.get('workload_key') != workload or type(observed) is not int or observed <= peak:
                continue
            prior, request_id = _job_request(job, job.name)
            if (request_id != state.get('request_id') or prior.get(ESTIMATE_FIELD, {}).get('workload_key') != workload
                    or prior['inventory_id'] != request['inventory_id'] or prior['gpu_uuids'] != request['gpu_uuids']
                    or memory.get('limit_mib') != prior['memory_mib'] or observed > prior['memory_mib']):
                continue
            if _completed_attempt(job, state):
                peak = observed
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return peak


def _estimated_gpu_mib(request, peak):
    if not peak:
        return request['memory_mib']
    padded = max(peak * 1.25, peak + 256, max(request.get(POOL_FIELD, [0])) + 256)
    return min(request['memory_mib'], math.ceil(padded / 256) * 256)


def _set_submission_estimate(base, job):
    if ESTIMATE_FIELD not in job:
        return
    estimate = job[ESTIMATE_FIELD]
    declared = estimate.get('observed_peak_mib', 0)
    history = _historical_gpu_peak(base, job)
    peak = max(declared, history)
    if peak > job['memory_mib']:
        raise ValueError('observed GPU memory peak exceeds the authorized cap')
    source = 'authorized_cap'
    if history and history >= declared:
        source = 'matching_completed_jobs'
    elif declared:
        source = 'declared_observation'
    job[ESTIMATE_FIELD] = dict(estimate, estimate_mib=_estimated_gpu_mib(job, peak),
                               basis_peak_mib=peak or None, source=source)


def _host_progress_receipt(attempt, identity):
    response = _read(attempt / 'disk-response.json')
    demand = disk.validate_state(response['disk'])
    if (any(response.get(key) != value for key, value in identity.items()) or response.get('accepted') is not True
            or response.get('reason') is not None or type(response.get('sequence')) is not int
            or response['sequence'] != demand['sequence'] or demand['sequence'] <= 0 or demand['step'] <= 0):
        raise ValueError('host memory measurement needs accepted progress from this attempt')
    return response


def _record_host_measurement(attempt, identity, reservation, receipt):
    peak = reservation.host_verified_peak_mib
    if not peak or peak != reservation.host_peak_mib or not reservation.host_progress:
        return None
    try:
        progress = _host_progress_receipt(attempt, identity)
        if (progress['sequence'], progress['disk']['step']) != reservation.host_progress:
            return None
        _write(attempt / 'host-observation.json', dict(identity, peak_mib=peak, process=reservation.host_identity,
               reservation_id=reservation.record['reservation_id'], progress_id=checkpoint.request_identity(progress),
               receipt_id=checkpoint.request_identity(receipt)), exclusive=True)
        return peak
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _historical_host_peak(base, request):
    workload = request[HOST_ESTIMATE_FIELD]['workload_key']
    best = 0
    for job in (base / 'jobs').iterdir():
        try:
            state = _read(job / 'status.json')
            measured = state.get('host_memory', {})
            peak = measured.get('verified_peak_mib')
            if (state.get('status') != 'completed' or state.get('attempt') != 1
                    or measured.get('workload_key') != workload or type(peak) is not int or peak <= best):
                continue
            prior, request_id = _job_request(job, job.name)
            if (prior[HOST_ESTIMATE_FIELD]['workload_key'] != workload or state.get('request_id') != request_id
                    or any(prior[key] != request[key] for key in ('inventory_id', 'gpu_uuids', 'gpu_count'))
                    or not 0 < peak <= measured['limit_mib'] == prior['host_memory_mib']
                    or not _completed_attempt(job, state)):
                continue
            attempt = job / 'attempts/attempt-0001'
            identity = dict(job_id=job.name, request_id=request_id, attempt=attempt.name)
            observed = _read(attempt / 'host-observation.json')
            reservation_id = observed['reservation_id']
            if not isinstance(reservation_id, str) or not re.fullmatch(r'[0-9a-f]{32}', reservation_id):
                continue
            ledger = base / 'state/reservations' / (reservation_id + '.json')
            reservation = _read(ledger)
            process = _read(ledger.with_suffix('.host-identity'))
            progress = _host_progress_receipt(attempt, identity)
            receipt = _read(attempt / 'receipt.json')
            if (reservation['job_id'] == job.name and reservation['attempt'] == attempt.name
                    and reservation['pgid'] == process['pid'] == state['target_pid']
                    and reservation['host_memory_mib'] == prior['host_memory_mib']
                    and reservation['disk'] == progress['disk']
                    and observed == dict(identity, peak_mib=peak, process=process, reservation_id=reservation_id,
                                         progress_id=checkpoint.request_identity(progress),
                                         receipt_id=checkpoint.request_identity(receipt))):
                best = peak
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return best


def _set_host_estimate(base, request):
    if HOST_ESTIMATE_FIELD not in request:
        return
    policy = request[HOST_ESTIMATE_FIELD]
    cap = request['host_memory_mib']
    peak = 0 if policy.get('calibration') else _historical_host_peak(base, request)
    runtime = request['max_runtime_seconds']
    resume = request['resume']
    can_retry = resume['max_restarts'] > 0 and (runtime is None or runtime > resume['grace_seconds'] + 5)
    # A measured peak above this request's cap can never justify a lower reservation.
    estimate = min(cap, math.ceil(max(peak * 1.25, peak + 256) / 256) * 256) if peak and can_retry else cap
    source = 'authorized_cap'
    if peak:
        source = 'matching_completed_jobs' if can_retry else 'hard_cap_without_retry'
    request[HOST_ESTIMATE_FIELD] = dict(policy, estimate_mib=estimate, basis_peak_mib=peak or None,
                                        source=source)


def _host_memory_state(request):
    return dict(request[HOST_ESTIMATE_FIELD], limit_mib=request['host_memory_mib'], observed_peak_mib=0)


def _dependency_completed(base, job_id):
    try:
        job = _path(base / 'jobs' / job_id, base, directory=True)
        state = _read(job / 'status.json')
        _, identity = _job_request(job, job_id)
        return (state.get('job_id') == job_id and state.get('request_id') == identity
                and _completed_attempt(job, state))
    except (OSError, ValueError, AttributeError):
        return False


def _pack_jobs(jobs, sample, active, conflicts):
    planned = list(active)
    ready, waiting = [], []
    for job in jobs:
        reasons = []
        candidates = _capacities(job, sample, planned, reasons.append, conflicts=conflicts)
        gpus, unavailable = _placement(job, candidates)
        if unavailable:
            waiting.append(dict(job_id=job['job_id'], reason=reasons[0] if reasons else unavailable))
            continue
        placement = dict(job_id=job['job_id'], gpus=gpus)
        if HOST_ESTIMATE_FIELD in job:
            placement['host_memory'] = _host_memory_state(job)
        ready.append(placement)
        planned.append(dict(reservation_id='plan-' + job['job_id'], pgid=None, gpus=gpus,
                            exclusive=not job['resume']['enabled'], host_memory_mib=_host_budget(job),
                            disk=job['disk']))
    return ready, waiting


def _best_packing(eligible, sample, active):
    def priority(job):
        return -job['gpu_count'], job['resume']['enabled'], -max(_gpu_budgets(job))

    def score(plan):
        return len(plan[0]), sum(gpu['memory_mib'] for item in plan[0] for gpu in item['gpus'])

    # Only lexical path conflicts are invariant across orders of this snapshot.
    conflicts = lru_cache(maxsize=1024)(disk.conflicts)
    constrained = sorted(eligible, key=lambda job: (priority(job), job['job_id']))
    best = _pack_jobs(constrained, sample, active, conflicts)
    if not best[0] or not best[1]:
        return best
    compact = sorted(eligible, key=lambda job: (sum(_gpu_budgets(job)), _host_budget(job), job['job_id']))
    if compact != constrained:
        best = max(best, _pack_jobs(compact, sample, active, conflicts), key=score)
    # A partial prefix can unblock a pair even when two large jobs tie.
    if priority(constrained[0]) == priority(constrained[-1]):
        return best
    for index in range(1, len(constrained)):
        if not best[1]:
            break
        order = constrained[index:] + constrained[:index]
        best = max(best, _pack_jobs(order, sample, active, conflicts), key=score)
    return best


def _plan_queue(root, base, request):
    queue = _queue(base, request['queue_id'])
    items = request.get('jobs')
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise ValueError('planning requires 1 to 32 jobs')
    gate = _path(base / 'locks/admission.lock', base)
    current, active = _admission_inputs(root, base, _inspection_active if gate.exists() else None)
    dependencies, jobs = {}, {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {'job', 'depends_on'}:
            raise ValueError('each planned job requires job and depends_on')
        parents = item['depends_on']
        if not isinstance(parents, list) or len(parents) > 32 or len({_id(parent) for parent in parents}) != len(parents):
            raise ValueError('depends_on must list up to 32 distinct job IDs')
        job = validate_job(item['job'], root, queue, sample=current)
        job_id = job['job_id']
        if job_id in jobs or _path(base / 'jobs' / job_id, base).exists():
            raise ValueError('planned job IDs must be new and distinct')
        jobs[job_id], dependencies[job_id] = job, parents

    graph = {job_id: set(parents) & jobs.keys() for job_id, parents in dependencies.items()}
    resolved = set()
    while graph:
        available = {job_id for job_id, parents in graph.items() if parents <= resolved}
        if not available:
            raise ValueError('planned jobs contain a dependency cycle')
        resolved.update(available)
        for job_id in available:
            del graph[job_id]

    existing = {parent for parents in dependencies.values() for parent in parents if parent not in jobs}
    completed = {parent for parent in existing if _dependency_completed(base, parent)}
    paused = _paused(base, queue['queue_id'])
    eligible, waiting = [], []
    for job_id, job in jobs.items():
        pending = [parent for parent in dependencies[job_id] if parent not in completed]
        if pending:
            waiting.append(dict(job_id=job_id, reason='dependencies_pending', depends_on=pending))
            continue
        if paused:
            waiting.append(dict(job_id=job_id, reason='queue_paused'))
            continue
        limit, resume = job['max_runtime_seconds'], job['resume']
        if resume['enabled'] and limit is not None and limit <= resume['grace_seconds'] + 5:
            waiting.append(dict(job_id=job_id, reason='runtime_budget'))
            continue
        _set_submission_estimate(base, job)
        _set_host_estimate(base, job)
        budget = job.get(ESTIMATE_FIELD, {}).get('estimate_mib', job['memory_mib'])
        allocation = dict(job, memory_mib=budget, disk=disk.initial(job['disk'], job['disk_basis']))
        if HOST_ESTIMATE_FIELD in job:
            allocation['host_admission_mib'] = job[HOST_ESTIMATE_FIELD]['estimate_mib']
        eligible.append(allocation)

    ready, short_on_resources = _best_packing(eligible, current, active)
    return dict(queue_id=queue['queue_id'], inventory_id=queue['inventory_id'], host_memory=_host_reservations(current, active), ready=ready,
                waiting=waiting + short_on_resources)


def _queued_recovery_source(job, request, identity):
    state = _read(job / 'status.json')
    if (not isinstance(state, dict) or state.get('job_id') != identity['job_id']
            or state.get('request_id', identity['request_id']) != identity['request_id']
            or state.get('queue_id') != request['queue_id'] or state.get('launch_boot_id') != _boot_id()
            or type(state.get('attempt', 0)) is not int or state.get('attempt', 0) != 0
            or _number(state.get('runtime_seconds', 0)) != 0
            or any(_path(job / entry).exists() for entry in ('attempts', 'checkpoints', 'CANCEL'))):
        raise ValueError('cannot prove this submission never started a target on the current boot')
    started_path = _path(job / 'STARTED')
    started = _read(started_path) if started_path.exists() else None
    if started is not None and (not isinstance(started, dict) or set(started) != {'pid'}
                                or type(started['pid']) is not int or started['pid'] <= 0):
        raise ValueError('invalid original job start receipt')
    age = _number(time.monotonic() - _number(state.get('launch_monotonic_seconds')))
    waiting = state.get('status') == 'waiting' and started and state.get('worker_pid') == started['pid']
    launch_expired = state.get('status') == 'launching' and age >= STARTUP_TIMEOUT_SECONDS
    launch_failure = None
    if state.get('status') == 'failed' and state.get('reason') == 'worker_spawn_failed' and started is None:
        launch_failure = _read(job / 'launch-receipt.json')
        if (not isinstance(state.get('detail'), str)
                or launch_failure != {'started': False, 'error': state['detail']}
                or launch_failure['started'] is not False):
            raise ValueError('invalid failed launch receipt')
    elif not (waiting or launch_expired):
        raise ValueError('submission is not eligible for queued recovery')
    limit = request['max_runtime_seconds']
    cfg = request['resume']
    if limit is not None and cfg['enabled'] and cfg['grace_seconds'] + 5 >= limit:
        raise ValueError('insufficient runtime budget for recovery')
    digest = checkpoint.request_identity([state, started, launch_failure])
    return state, None, dict(identity, evidence_id=digest, receipt_id=digest,
                             reason=QUEUED_RECOVERY, runtime_seconds=0)


def _recovery_source(job, request, identity):
    number = identity['attempt']
    if number == 0:
        return _queued_recovery_source(job, request, identity)
    attempt = _path(job / 'attempts' / ('attempt-%04d' % number), job, directory=True)
    state = _read(job / 'status.json')
    receipt = _read(attempt / 'receipt.json')
    stop = _read(attempt / 'STOP')
    cfg = request['resume']
    waiting_to_resume = isinstance(state, dict) and state.get('status') == 'waiting_resume'
    if (not isinstance(state, dict) or not isinstance(receipt, dict)
            or set(receipt) != {'reason', 'returncode', 'runtime_seconds'}
            or type(receipt['returncode']) is not int or receipt['returncode'] != 75
            or receipt['reason'] not in (CHECKPOINT_STOPS if waiting_to_resume else RECOVERABLE_STOPS)
            or stop != {'reason': receipt['reason']}
            or any(state.get(key) != value for key, value in identity.items()) or type(state.get('attempt')) is not int
            or state.get('queue_id') != request['queue_id'] or state.get('last_attempt') != dict(receipt, attempt=number)
            or state.get('runtime_seconds') != receipt['runtime_seconds']
            or not cfg['enabled'] or _path(job / 'CANCEL').exists()
            or _path(attempt.with_name('attempt-%04d' % (number + 1))).exists()):
        raise ValueError('job is not eligible for settled resource recovery')
    if waiting_to_resume:
        if number > cfg['max_restarts']:
            raise ValueError('automatic retry budget is exhausted')
    elif (state.get('status') != 'failed' or state.get('reason') != 'target_exit_75'
          or type(state.get('returncode')) is not int or state['returncode'] != 75 or number <= cfg['max_restarts']):
        raise ValueError('job is not eligible for settled resource recovery')
    runtime = _number(receipt['runtime_seconds'])
    limit = request['max_runtime_seconds']
    if limit is not None and runtime + cfg['grace_seconds'] + 5 >= limit:
        raise ValueError('insufficient runtime budget for recovery')
    estimate = request.get(ESTIMATE_FIELD)
    if estimate is not None:
        memory = state.get('gpu_memory')
        if (not isinstance(memory, dict) or memory.get('workload_key') != estimate['workload_key']
                or memory.get('limit_mib') != request['memory_mib']
                or type(memory.get('estimate_mib')) is not int
                or not estimate['estimate_mib'] <= memory['estimate_mib'] <= request['memory_mib']
                or type(memory.get('observed_peak_mib')) is not int
                or not 0 <= memory['observed_peak_mib'] <= request['memory_mib']):
            raise ValueError('invalid adaptive GPU memory state')
    host_policy = request.get(HOST_ESTIMATE_FIELD)
    if host_policy is not None:
        host = state.get('host_memory')
        cap = request['host_memory_mib']
        starting = host_policy['estimate_mib']
        if (not isinstance(host, dict) or host.get('workload_key') != host_policy['workload_key']
                or host.get('limit_mib') != cap or host.get('basis_peak_mib') != host_policy['basis_peak_mib']
                or type(host.get('estimate_mib')) is not int or type(host.get('observed_peak_mib')) is not int
                or not 0 <= host['observed_peak_mib'] <= cap):
            raise ValueError('invalid adaptive host memory state')
        using_initial = host['estimate_mib'] == starting and host.get('source') == host_policy['source']
        using_cap = (host['estimate_mib'] == cap and host.get('source') == 'hard_cap_after_overrun'
                     and starting < host['observed_peak_mib'])
        final_attempt = (host['estimate_mib'] == cap and host.get('source') == 'hard_cap_without_retry'
                         and number >= cfg['max_restarts'])
        if (not (using_initial or using_cap or final_attempt)
                or (number >= cfg['max_restarts'] and host['estimate_mib'] != cap)
                or (receipt['reason'] == HOST_ESTIMATE_STOP and not using_cap)):
            raise ValueError('invalid adaptive host memory state')
    started = _read(job / 'STARTED')
    if (not isinstance(started, dict) or set(started) != {'pid'}
            or type(started['pid']) is not int or started['pid'] <= 0):
        raise ValueError('invalid original job start receipt')
    selected = _read(attempt / 'selected.json')
    ids = selected.get('gpu_uuids') if isinstance(selected, dict) else None
    if (not isinstance(ids, list) or len(ids) != request['gpu_count']
            or any(not isinstance(item, str) or item not in request['gpu_uuids'] for item in ids)
            or len(set(ids)) != len(ids) or selected.get('request_id') != identity['request_id']
            or ids != state.get('gpu_uuids')):
        raise ValueError('recovery GPU selection does not match the settled attempt')
    response = _read(attempt / 'disk-response.json')
    disk_state = disk.validate_state(response.get('disk') if isinstance(response, dict) else None)
    if (any(response.get(key) != value for key, value in dict(identity, attempt=attempt.name).items())
            or response.get('accepted') is not True or response.get('reason') is not None
            or type(response.get('sequence')) is not int or response['sequence'] != disk_state['sequence']
            or disk_state['paths'] != request['disk']['paths']
            or disk_state['filesystem'] != request['disk_basis']['filesystem']
            or disk_state['safety_mib'] != request['disk']['safety_mib']
            or not isinstance(state.get('disk'), dict) or state['disk'].get('effective') != _disk_view(disk_state)):
        raise ValueError('settled disk budget does not match recovery evidence')
    proof = dict(identity, evidence_id=checkpoint.request_identity([state, started, receipt, stop, selected, response]),
                 receipt_id=checkpoint.request_identity(receipt), reason=receipt['reason'], runtime_seconds=runtime)
    return state, disk_state, proof


def _recovery_file(job, number):
    path = job / 'queued-recovery.json' if number == 0 else job / 'attempts' / ('attempt-%04d' % number) / 'recovery.json'
    return _path(path, job)


def _read_recovery(path, identity):
    try:
        value = _read(path)
    except FileNotFoundError:
        return None
    hashes = {'evidence_id', 'receipt_id'}
    checkpoint_fields = {'checkpoint_id', 'checkpoint_sha256'}
    queued = identity['attempt'] == 0
    if (not isinstance(value, dict)
            or set(value) - {'authorization'} != set(identity) | hashes | checkpoint_fields | {'reason', 'runtime_seconds', 'worker_pid'}
            or ('authorization' in value and value['authorization'] != 'upgrade')
            or any(value.get(key) != item for key, item in identity.items())
            or type(value['attempt']) is not int
            or any(not isinstance(value[key], str) or not re.fullmatch(r'[0-9a-f]{64}', value[key])
                   for key in (hashes if queued else hashes | checkpoint_fields))
            or (queued and any(value[key] is not None for key in checkpoint_fields))
            or value['reason'] not in ((QUEUED_RECOVERY,) if queued else CHECKPOINT_STOPS)
            or (value['worker_pid'] is not None and (type(value['worker_pid']) is not int or value['worker_pid'] <= 0))):
        raise ValueError('invalid recovery authorization receipt')
    _number(value['runtime_seconds'])
    return value


def _recovery_result(approval, duplicate):
    return dict(job_id=approval['job_id'], request_id=approval['request_id'], attempt=approval['attempt'],
                next_attempt=approval['attempt'] + 1, reason=approval['reason'], receipt_id=approval['receipt_id'],
                checkpoint_sha256=approval['checkpoint_sha256'], duplicate=duplicate,
                status='recovery_started' if approval['worker_pid'] is not None else 'recovery_requested')


def _recover(root, base, control, release_dir, prepare_release):
    if (set(control) != {'action', 'root', 'job_id', 'request_id', 'attempt', 'recovery_confirmed'}
            or control['recovery_confirmed'] is not True or type(control['attempt']) is not int
            or not 0 <= control['attempt'] < 2 ** 53):
        raise ValueError('explicit recovery confirmation and the original attempt number are required')
    return _recover_job(root, base, _id(control['job_id']), control['attempt'], release_dir,
                        request_identity=control['request_id'], prepare_release=prepare_release)


def _upgrade_candidate(state, release_id):
    if not isinstance(state, dict) or state.get('status') not in ('waiting', 'waiting_resume', 'launching'):
        return False
    source = state.get('worker_release_id', state.get('launch_release_id'))
    return source is None or (isinstance(source, str) and re.fullmatch(r'[0-9a-f]{64}', source) is not None
                              and source != release_id)


def resume_interrupted(root, release):
    base = _base(root)
    access = base.stat()
    if access.st_uid != os.geteuid() or access.st_mode & 0o077:
        return
    jobs = _path(base / 'jobs', root)
    if not jobs.is_dir():
        return
    deadline = time.monotonic() + 2
    for item in sorted(jobs.iterdir()):
        try:
            job = _path(item, jobs, directory=True)
            state = _read(job / 'status.json')
            if not _upgrade_candidate(state, release.name):
                continue
            number = 0
            if state['status'] == 'waiting_resume':
                number = state.get('attempt')
                if type(number) is not int or not 1 <= number < 2 ** 53:
                    continue
            while True:
                try:
                    _recover_job(root, base, _id(job.name), number, release, upgrade=True)
                    break
                except _InspectionPending:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(.05, remaining))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # An in-use or unverifiable job keeps its existing status and evidence.
            continue


def _recover_job(root, base, job_id, number, release_dir, *, request_identity=None, prepare_release=None, upgrade=False):
    job = _path(base / 'jobs' / job_id, root, directory=True)
    request, request_id = _job_request(job, job_id)
    if not upgrade and request_identity != request_id:
        raise ValueError('recovery request identity changed')
    identity = dict(job_id=job_id, request_id=request_id, attempt=number)
    path = _recovery_file(job, number)
    existing = _read_recovery(path, identity)
    if existing is not None and existing['worker_pid'] is not None:
        return _recovery_result(existing, duplicate=True)
    task = _lock(job / 'task.lock', existing=True)
    if task is None:
        existing = _read_recovery(path, identity)
        if existing is not None:
            return _recovery_result(existing, duplicate=True)
        raise ValueError('task or surviving target already holds its lease')
    with task, _job_lock(job / 'worker.lock', None, 'worker already holds its monitoring lease') as monitor:
        existing = _read_recovery(path, identity)
        if existing is not None and existing['worker_pid'] is not None:
            return _recovery_result(existing, duplicate=True)
        _check_queue(base, request)
        state, _, proof = _recovery_source(job, request, identity)
        if upgrade and not _upgrade_candidate(state, release_dir.name):
            raise ValueError('job is not eligible for automatic upgrade recovery')
        if any(item['job_id'] == job_id for item in _inspection_active(base, existing=number != 0)):
            raise ValueError('job still has an active reservation lease')
        manifest = checkpoint.validate_checkpoint(job / 'checkpoints', job_id, request_id) if number else None
        if number and (not manifest or manifest['attempt'] != path.parent.name):
            raise ValueError('recovery requires a complete checkpoint from the settled attempt')
        approval = dict(proof, checkpoint_id=checkpoint.request_identity(manifest) if manifest else None,
                        checkpoint_sha256=manifest['sha256'] if manifest else None, worker_pid=None)
        if existing is not None:
            if approval != {key: value for key, value in existing.items() if key != 'authorization'}:
                raise ValueError('recovery evidence changed since authorization')
            approval = existing
        elif upgrade:
            approval['authorization'] = 'upgrade'
        if prepare_release is not None:
            release_dir = prepare_release()
        release = _path(release_dir or Path(__file__).resolve().parent, root if release_dir else None, directory=True)
        source = _path(release / 'worker.py', release)
        if not source.is_file():
            raise ValueError('missing pinned worker release')
        logfile = _path(path.with_name('recovery-worker.log'), job)
        descriptor = os.open(str(logfile), os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(descriptor, 'ab') as log:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError('recovery worker log must be a regular file')
            if existing is None:
                _write(path, approval)
            leases = task.fileno(), monitor.fileno()
            subprocess.Popen([sys.executable, '-B', str(source), 'recover', str(root), job_id, str(number),
                              *(str(fd) for fd in leases)], cwd=str(release), stdin=subprocess.DEVNULL,
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True, pass_fds=leases)
        return _recovery_result(approval, duplicate=existing is not None)


def run_job(root, job_id, poll_interval=5, *, recovery_attempt=None, lease_fds=(None, None)):
    """Only Python tests may inject the interval; MCP/CLI never accept this field."""
    root, job_id = _path(root, directory=True), _id(job_id)
    base = _base(root)
    job = _path(base / 'jobs' / job_id, root, directory=True)
    task = _job_lock(job / 'task.lock', lease_fds[0], 'task or surviving target already holds its lease')
    try:
        monitor = _job_lock(job / 'worker.lock', lease_fds[1], 'worker already holds its monitoring lease')
    except BaseException:
        task.close()
        raise
    reservation = child = None
    previous_signals, stopped = {}, []
    runtime, attempts = 0.0, 0
    disk_demand = None
    approval = None
    waiting = 'waiting'
    try:
        request, request_id = _job_request(job, job_id)
        cfg = request['resume']
        limit = request['max_runtime_seconds']
        cp_dir = job / 'checkpoints'
        state = dict(job_id=job_id, queue_id=request['queue_id'], status='waiting', worker_pid=os.getpid(),
                     attempt=0, runtime_seconds=0, request_id=request_id)
        initial = _read(job / 'status.json')
        for key in ('launch_boot_id', 'launch_monotonic_seconds', 'launch_release_id'):
            if key in initial:
                state[key] = initial[key]
        estimate = request.get(ESTIMATE_FIELD)
        if estimate is not None:
            state['gpu_memory'] = dict(estimate, limit_mib=request['memory_mib'], observed_peak_mib=0)
        if HOST_ESTIMATE_FIELD in request:
            state['host_memory'] = _host_memory_state(request)
        if recovery_attempt is not None:
            identity = dict(job_id=job_id, request_id=request_id, attempt=recovery_attempt)
            path = _recovery_file(job, recovery_attempt)
            approval = _read_recovery(path, identity)
            prior, disk_demand, proof = _recovery_source(job, request, identity)
            checkpoint_id = checkpoint.request_identity(_read(cp_dir / 'latest.json')) if recovery_attempt else None
            if (approval is None or approval['worker_pid'] is not None
                    or any(approval[key] != value for key, value in proof.items())
                    or approval['checkpoint_id'] != checkpoint_id):
                raise ValueError('recovery authorization no longer matches the settled attempt')
            runtime, attempts = proof['runtime_seconds'], recovery_attempt
            if recovery_attempt:
                state = dict(prior, worker_pid=os.getpid())
                for key in ('target_pid', 'gpu_uuids', 'returncode', 'worker_release_id'):
                    state.pop(key, None)
                waiting = 'waiting_resume'
        release = Path(__file__).resolve().parent
        if release.parent == base / 'releases' and re.fullmatch(r'[0-9a-f]{64}', release.name):
            state['worker_release_id'] = release.name
    except BaseException:
        task.close()
        monitor.close()
        raise

    memory = state.get('gpu_memory') if estimate is not None else None
    host_memory = state.get('host_memory') if HOST_ESTIMATE_FIELD in request else None

    def reserve_host_cap_for_final_attempt():
        if (host_memory is not None and attempts >= cfg['max_restarts']
                and host_memory['estimate_mib'] < host_memory['limit_mib']):
            host_memory.update(estimate_mib=host_memory['limit_mib'], source='hard_cap_without_retry')

    reserve_host_cap_for_final_attempt()

    def update(status, reason=None, **details):
        state.pop('detail', None)
        state.update(status=status, reason=reason, runtime_seconds=runtime, **details)
        try:
            state['disk'] = _disk_status(root, reservation)
            if reservation is None:
                state['disk']['effective'] = _disk_view(disk_demand or disk.initial(request['disk'], request['disk_basis']))
        except (OSError, ValueError) as error:
            state['disk'] = dict(unavailable=str(error))
        _write(job / 'status.json', state)

    def cancelled():
        return bool(stopped or (job / 'CANCEL').exists())

    def remember_admission(sample):
        state['last_admission_sample'] = sample

    try:
        if approval is None or (recovery_attempt == 0 and not _path(job / 'STARTED').exists()):
            _write(job / 'STARTED', dict(pid=os.getpid()), exclusive=True)
        if approval is not None:
            _write(path, dict(approval, worker_pid=os.getpid()))
            update(waiting, 'upgrade_recovery_authorized' if approval.get('authorization') == 'upgrade' else 'recovery_authorized')
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous_signals[sig] = signal.signal(sig, lambda signum, frame: stopped.append(signum))
        while True:
            if cancelled():
                update('cancelled', 'cancelled_waiting')
                return
            _check_queue(base, request)
            if _paused(base, request['queue_id']):
                update(waiting, 'queue_paused')
                time.sleep(poll_interval)
                continue
            name = 'attempt-%04d' % (attempts + 1)
            wait_reasons = []
            allocation = dict(request, memory_mib=memory['estimate_mib']) if memory is not None else request
            if host_memory is not None:
                allocation = dict(allocation, host_admission_mib=host_memory['estimate_mib'], host_request_id=request_id)
            try:
                reservation = acquire(root, allocation, name, disk_demand,
                                      note_wait=wait_reasons.append, note_sample=remember_admission)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                update(waiting, 'resource_or_ledger_unavailable', detail=str(error))
                time.sleep(poll_interval)
                continue
            if reservation is None:
                update(waiting, wait_reasons[0] if wait_reasons else 'no_admitted_GPU')
                time.sleep(poll_interval)
                continue
            if cancelled() or _paused(base, request['queue_id']):
                reservation.close()
                reservation = None
                continue
            manifest = checkpoint.validate_checkpoint(cp_dir, job_id, request_id) if cfg['enabled'] else None
            if attempts and not manifest:
                raise ValueError('resume requires a valid committed checkpoint')
            if approval is not None:
                checkpoint_id = checkpoint.request_identity(manifest) if manifest else None
                if checkpoint_id != approval['checkpoint_id']:
                    raise ValueError('authorized recovery checkpoint changed before launch')
            try:
                launch_pressure = _pressure(root, allocation, reservation)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                launch_pressure = 'resource_or_ledger_unavailable: ' + str(error)
            if launch_pressure:
                reservation.close()
                reservation = None
                if launch_pressure in STORAGE_CHANGED:
                    update('needs_verification', launch_pressure)
                    return
                update(waiting, launch_pressure)
                time.sleep(poll_interval)
                continue
            attempt = job / 'attempts' / name
            attempt.parent.mkdir(exist_ok=True)
            attempt.mkdir(exist_ok=False)
            stop_file = attempt / 'STOP'
            _write(attempt / 'disk-response.json', dict(job_id=job_id, request_id=request_id,
                   attempt=name, sequence=0, accepted=True, reason=None, disk=reservation.record['disk']), exclusive=True)
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', CUDA_VISIBLE_DEVICES=','.join(reservation.uuids),
                       GPU_BACKFILL_JOB_ID=job_id, GPU_BACKFILL_REQUEST_ID=request_id,
                       GPU_BACKFILL_ATTEMPT=name, GPU_BACKFILL_CHECKPOINT_DIR=str(cp_dir),
                       GPU_BACKFILL_STOP_FILE=str(stop_file), GPU_BACKFILL_RESUME=str(int(attempts > 0)),
                       GPU_BACKFILL_RESUME_PATH=str(cp_dir / 'latest.json') if manifest else '',
                       GPU_BACKFILL_HELPER_DIR=str(Path(__file__).resolve().parent))
            env['GPU_BACKFILL_DISK_DIR'] = str(attempt)
            env.pop(POOL_ENV, None)
            if POOL_FIELD in request:
                env[POOL_ENV] = json.dumps(request[POOL_FIELD])
            _write(attempt / 'selected.json', dict(gpu_uuids=reservation.uuids, request_id=request_id), exclusive=True)
            start = time.monotonic()
            with (attempt / 'stdout.log').open('xb') as output, (attempt / 'stderr.log').open('xb') as errors:
                child = subprocess.Popen(request['command'], cwd=request['cwd'], env=env, stdin=subprocess.DEVNULL,
                                         stdout=output, stderr=errors, start_new_session=True,
                                         pass_fds=(task.fileno(), *reservation.fds))
            reservation.set_process(child.pid)
            attempts += 1
            approval, waiting = None, 'waiting'
            update('running', attempt=attempts, target_pid=child.pid, gpu_uuids=reservation.uuids)
            stop_at = term_at = None
            reason = None
            next_sample = time.monotonic() + poll_interval
            inspection_pending_since = None
            while child.poll() is None:
                now = time.monotonic()
                elapsed = runtime + now - start
                if cancelled():
                    reason = 'cancelled'
                elif (reason not in ('GPU_memory_budget_exceeded', 'host_memory_budget_exceeded') and limit is not None
                      and elapsed >= max(0, limit - (cfg['grace_seconds'] + 5 if cfg['enabled'] else 0))):
                    reason = 'runtime_budget'
                if reason is None:
                    try:
                        disk_sequence = reservation.record['disk']['sequence']
                        disk_reason = _disk_update(root, request, reservation, attempt)
                        if disk_reason:
                            reason = disk_reason
                        elif reservation.record['disk']['sequence'] != disk_sequence:
                            update('running')
                    except (OSError, ValueError, subprocess.SubprocessError) as error:
                        reason = 'disk_update_unavailable: ' + str(error)
                if (reason is None or reason in ESTIMATE_STOPS) and now >= next_sample:
                    sampled_reason = None
                    try:
                        sampled_reason = _pressure(root, allocation, reservation)
                        if (sampled_reason == 'GPU_memory_budget_exceeded' and memory is not None
                                and memory['estimate_mib'] < reservation.gpu_peak_mib <= request['memory_mib']):
                            sampled_reason = ESTIMATE_STOP
                    except _InspectionPending as error:
                        reservation.host_pressure_since = None
                        if inspection_pending_since is None:
                            inspection_pending_since = now
                        if time.monotonic() - inspection_pending_since >= PRESSURE_INSPECTION_TIMEOUT_SECONDS:
                            sampled_reason = 'resource_or_ledger_unavailable: ' + str(error)
                    except (OSError, ValueError, subprocess.SubprocessError) as error:
                        sampled_reason = 'resource_or_ledger_unavailable: ' + str(error)
                    else:
                        inspection_pending_since = None
                    if reservation.host_sample is not None:
                        state['last_host_sample'] = reservation.host_sample
                    if host_memory is not None:
                        host_memory['observed_peak_mib'] = max(host_memory['observed_peak_mib'], reservation.host_peak_mib)
                    if reason is None:
                        reason = sampled_reason
                    elif sampled_reason in ('GPU_memory_budget_exceeded', 'host_memory_budget_exceeded'):
                        reason = sampled_reason
                        _write(stop_file, dict(reason=reason))
                        update('stopping', reason)
                    next_sample = now + poll_interval
                if reason and stop_at is None:
                    _write(stop_file, dict(reason=reason), exclusive=not stop_file.exists())
                    stop_at = now
                    update('stopping', reason)
                if stop_at is not None and (now - stop_at >= cfg['grace_seconds'] or (limit is not None and elapsed >= limit)):
                    if term_at is None:
                        _signal(child, signal.SIGTERM)
                        term_at = now
                    elif now - term_at >= 5:
                        _signal(child, signal.SIGKILL)
                time.sleep(min(poll_interval, 0.2))
            code = child.wait()
            runtime += time.monotonic() - start
            if memory is not None:
                memory['observed_peak_mib'] = max(memory['observed_peak_mib'], reservation.gpu_peak_mib)
            disk_demand = reservation.pending_disk or reservation.record['disk']
            reservation.close()
            released = reservation.released()
            receipt = dict(returncode=code, reason=reason if released else 'descendants_hold_leases', runtime_seconds=runtime)
            _write(attempt / 'receipt.json', receipt, exclusive=True)
            state['last_attempt'] = dict(receipt, attempt=attempts)
            if not released:
                # The reaped leader's PGID may be reused. Never signal it after wait().
                update('needs_verification', 'unmanaged_descendants_hold_leases')
                return
            if host_memory is not None and attempts == 1 and code == 0 and reason is None and not cancelled():
                identity = dict(job_id=job_id, request_id=request_id, attempt=name)
                verified_peak = _record_host_measurement(attempt, identity, reservation, receipt)
                if verified_peak is not None:
                    host_memory['verified_peak_mib'] = verified_peak
            reservation = None
            child = None
            if cancelled() or reason == 'cancelled':
                update('cancelled', 'cancelled')
                return
            if reason in ('runtime_budget', 'GPU_memory_budget_exceeded', 'host_memory_budget_exceeded'):
                update('failed', reason, returncode=code)
                return
            if reason in STORAGE_CHANGED:
                update('needs_verification', reason)
                return
            if cfg['enabled'] and reason is not None and reason not in CHECKPOINT_STOPS:
                update('needs_verification', reason, returncode=code)
                return
            if code == 0:
                update('completed')
                return
            manifest = checkpoint.validate_checkpoint(cp_dir, job_id, request_id) if cfg['enabled'] else None
            retry_exit = (code == 75 and manifest is not None and manifest['attempt'] == name
                          and (reason not in ESTIMATE_STOPS or term_at is None))
            if cfg['enabled'] and (code < 0 or (code == 75 and (not retry_exit or stop_at is None
                                                               or _read(stop_file) != {'reason': reason}))):
                update('needs_verification', 'checkpoint_stop_unverified', returncode=code)
                return
            retry_margin = cfg['grace_seconds'] + 5
            retry = (cfg['enabled'] and manifest and retry_exit and attempts <= cfg['max_restarts']
                     and (limit is None or runtime + retry_margin < limit))
            if reason in ESTIMATE_STOPS:
                if not retry:
                    update('failed', reason, returncode=code)
                    return
                if memory is not None and memory['observed_peak_mib'] > memory['estimate_mib']:
                    memory.update(estimate_mib=_estimated_gpu_mib(request, memory['observed_peak_mib']),
                                  basis_peak_mib=memory['observed_peak_mib'], source='attempt_observation')
                if host_memory is not None and host_memory['observed_peak_mib'] > host_memory['estimate_mib']:
                    host_memory.update(estimate_mib=host_memory['limit_mib'], source='hard_cap_after_overrun')
            if not retry:
                update('failed', 'target_exit_%s' % code, returncode=code)
                return
            reserve_host_cap_for_final_attempt()
            waiting = 'waiting_resume'
            update(waiting, reason)
            time.sleep(poll_interval)
    except BaseException as error:
        if child is not None and child.poll() is None:
            _signal(child, signal.SIGKILL)
            child.wait()
        update('needs_verification', str(error))
        raise
    finally:
        if reservation is not None:
            reservation.close()
        for sig, handler in previous_signals.items():
            signal.signal(sig, handler)
        task.close()
        monitor.close()


def dispatch(request, release_dir=None, *, prepare_release=None):
    if not isinstance(request, dict) or 'action' not in request or 'root' not in request:
        raise ValueError('action and root are required')
    action, root = request['action'], _path(request['root'], directory=True)
    base = _base(root, create=action == 'create_queue')
    if action == 'probe':
        cards = snapshot(root)['gpus']
        inventory = _inventory(cards)
        visible = {card['uuid'] for card in cards}
        confirmed = [dict(queue_id=q['queue_id'], gpu_uuids=q['gpu_uuids'], allow_external=q['allow_external'],
                          paused=q['paused']) for q in _queue_views(base)
                     if q['inventory_id'] == inventory and set(q['gpu_uuids']) <= visible]
        return dict(gpus=cards, inventory_id=inventory, confirmed_queues=confirmed)
    if action == 'create_queue':
        if request.get('selection_confirmed') is not True:
            raise ValueError('explicit user GPU selection confirmation is required')
        cards = snapshot(root)['gpus']
        inventory = _inventory(cards)
        selected = request.get('gpu_uuids')
        if (not isinstance(selected, list) or not selected or any(not isinstance(v, str) for v in selected)
                or len(set(selected)) != len(selected) or not set(selected).issubset({g['uuid'] for g in cards})
                or request.get('inventory_id') != inventory or type(request.get('allow_external', True)) is not bool):
            raise ValueError('invalid selection or changed hardware inventory')
        queue = dict(version=1, queue_id=_id(request['queue_id']), gpu_uuids=sorted(selected),
                     inventory_id=inventory, allow_external=request.get('allow_external', True))
        _write(base / 'queues' / (queue['queue_id'] + '.json'), queue, exclusive=True)
        return dict(queue=queue)
    if action == 'plan':
        return _plan_queue(root, base, request)
    if action == 'submit':
        queue = _queue(base, request['queue_id'])
        job = validate_job(request['job'], root, queue)
        directory = _path(base / 'jobs' / job['job_id'], root)
        if directory.exists():
            raise FileExistsError('job ID already exists. Inspect it with gpu_status.')
        _set_submission_estimate(base, job)
        _set_host_estimate(base, job)
        if prepare_release is not None:
            release_dir = prepare_release()
        release = _path(release_dir or Path(__file__).resolve().parent, directory=True)
        source = _path(release / 'worker.py')
        if not source.is_file():
            raise ValueError('missing pinned worker release')
        launch_boot_id = _boot_id()
        launch_monotonic_seconds = time.monotonic()
        directory.mkdir(exist_ok=False)
        request_id = checkpoint.request_identity(job)
        _write(directory / 'request.json', job, exclusive=True)
        _write(directory / 'identity.json', dict(request_id=request_id), exclusive=True)
        with (directory / 'task.lock').open('xb'):
            pass
        with (directory / 'worker.lock').open('xb'):
            pass
        initial = dict(job_id=job['job_id'], queue_id=queue['queue_id'], status='launching', attempt=0,
                       request_id=request_id, launch_boot_id=launch_boot_id, launch_monotonic_seconds=launch_monotonic_seconds)
        if release.parent == base / 'releases' and re.fullmatch(r'[0-9a-f]{64}', release.name):
            initial['launch_release_id'] = release.name
        if ESTIMATE_FIELD in job:
            initial['gpu_memory'] = dict(job[ESTIMATE_FIELD], limit_mib=job['memory_mib'], observed_peak_mib=0)
        if HOST_ESTIMATE_FIELD in job:
            initial['host_memory'] = _host_memory_state(job)
        _write(directory / 'status.json', initial, exclusive=True)
        try:
            with (directory / 'worker.log').open('xb') as log:
                child = subprocess.Popen([sys.executable, '-B', str(source), 'run', str(root), job['job_id']],
                                         cwd=str(release), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True, close_fds=True)
        except OSError as error:
            _write(directory / 'status.json', dict(initial, status='failed', reason='worker_spawn_failed', detail=str(error)))
            _write(directory / 'launch-receipt.json', dict(started=False, error=str(error)), exclusive=True)
            raise
        _write(directory / 'launch-receipt.json', dict(started=True, worker_pid=child.pid), exclusive=True)
        result = dict(job_id=job['job_id'], status='queued', worker_pid=child.pid)
        for field in ('gpu_memory', 'host_memory'):
            if field in initial:
                result[field] = initial[field]
        return result
    if action == 'recover':
        return _recover(root, base, request, release_dir, prepare_release)
    if action == 'status':
        compact = request.get('compact', False)
        if type(compact) is not bool:
            raise ValueError('compact must be a boolean')
        queues, jobs = [], []
        if not base.exists():
            return dict(queues=queues, jobs=jobs)
        queue_id = _id(request['queue_id']) if 'queue_id' in request else None
        job_id = _id(request['job_id']) if 'job_id' in request else None
        active = _active(base)
        disk_status = _disk_status(root, active=active)
        queues = _queue_views(base, queue_id)
        directories = ([base / 'jobs' / job_id] if job_id else
                       sorted((base / 'jobs').iterdir()) if (base / 'jobs').exists() else [])
        for directory in directories:
            try:
                value = _read(directory / 'status.json')
            except FileNotFoundError:
                if not directory.is_dir():
                    continue
                value = dict(job_id=directory.name, status='needs_verification', reason='submission_record_incomplete')
                try:
                    saved = _read(directory / 'request.json')
                    identity = {'request_id': checkpoint.request_identity(saved)}
                    if saved.get('job_id') == directory.name and _read(directory / 'identity.json') == identity:
                        value.update(identity, queue_id=saved['queue_id'])
                except (AttributeError, KeyError, OSError, ValueError):
                    pass
                if not queue_id or value.get('queue_id') == queue_id:
                    jobs.append(value)
                continue
            if queue_id and value['queue_id'] != queue_id:
                continue
            if value['status'] not in TERMINAL:
                if not (directory / 'STARTED').exists():
                    try:
                        boot = value['launch_boot_id']
                        if (not isinstance(boot, str)
                                or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', boot)):
                            raise ValueError('invalid launch boot identity')
                        launch_time = _number(value['launch_monotonic_seconds'])
                        if boot != _boot_id():
                            value = dict(value, recorded_status=value['status'], status='needs_verification',
                                         reason='host_boot_changed_before_worker_start')
                        elif _number(time.monotonic() - launch_time) < STARTUP_TIMEOUT_SECONDS:
                            value = dict(value, status='launching', reason='worker_start_not_acknowledged')
                        else:
                            lease = _lock(directory / 'worker.lock', shared=True, existing=True)
                            if lease is not None:
                                try:
                                    value = _read(directory / 'status.json')
                                    if value['status'] not in TERMINAL:
                                        value = dict(value, recorded_status=value['status'], status='needs_verification',
                                                     reason='worker_start_timeout')
                                finally:
                                    lease.close()
                    except (KeyError, OSError, TypeError, ValueError):
                        value = dict(value, recorded_status=value['status'], status='needs_verification',
                                     reason='invalid_launch_identity_or_time')
                else:
                    lease = _lock(directory / 'worker.lock', shared=True, existing=True)
                    if lease is not None:
                        try:
                            # Completion can publish between our first read and the probe.
                            value = _read(directory / 'status.json')
                            if value['status'] not in TERMINAL:
                                value = dict(value, recorded_status=value['status'], status='needs_verification',
                                             reason='worker_or_host_stopped')
                        finally:
                            lease.close()
            if compact:
                fields = ('job_id', 'queue_id', 'request_id', 'attempt', 'status', 'recorded_status', 'reason',
                          'runtime_seconds', 'gpu_uuids', 'worker_release_id', 'launch_release_id')
                value = {key: value[key] for key in fields if key in value}
            else:
                live = next((r for r in active if r['job_id'] == directory.name), None)
                if live is not None:
                    value = dict(value, disk=dict(disk_status, effective=_disk_view(live['disk'])))
            jobs.append(value)
        return dict(queues=queues, jobs=jobs, disk=disk_status)
    if action == 'cancel':
        directory = _path(base / 'jobs' / _id(request['job_id']), root, directory=True)
        job = _read(directory / 'request.json')
        if (not isinstance(job, dict) or job.get('job_id') != request['job_id']
                or _read(directory / 'identity.json') != {'request_id': checkpoint.request_identity(job)}):
            raise ValueError('invalid cancellation request identity')
        queue = _queue(base, job.get('queue_id'))
        if any(job.get(key) != queue[key] for key in ('queue_id', 'gpu_uuids', 'inventory_id', 'allow_external')):
            raise ValueError('invalid cancellation queue ownership')
        if not (directory / 'CANCEL').exists():
            _write(directory / 'CANCEL', dict(cancelled=True), exclusive=True)
        return dict(job_id=request['job_id'], cancel_requested=True)
    if action == 'queue_control':
        queue = _queue(base, request['queue_id'])
        if type(request.get('paused')) is not bool:
            raise ValueError('paused must be a boolean')
        _write(base / 'state/queue-control' / (queue['queue_id'] + '.json'), dict(paused=request['paused']))
        return dict(queue_id=queue['queue_id'], paused=request['paused'])
    raise ValueError('unknown worker action')


if __name__ == '__main__':
    try:
        if len(sys.argv) == 4 and sys.argv[1] == 'run':
            run_job(sys.argv[2], sys.argv[3])
        elif len(sys.argv) == 7 and sys.argv[1] == 'recover':
            run_job(sys.argv[2], sys.argv[3], recovery_attempt=int(sys.argv[4]), lease_fds=tuple(map(int, sys.argv[5:])))
        else:
            raise ValueError('invalid worker invocation')
    except Exception as error:
        print(json.dumps(dict(error=str(error))), file=sys.stderr)
        sys.exit(1)
