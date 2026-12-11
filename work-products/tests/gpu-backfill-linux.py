"""Isolated Linux contracts; run with the repository .venv Python, no GPU required."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SOURCE = Path(__file__).resolve().parents[2] / 'Codex' / 'mcp' / 'GPUBackfill'
sys.path.insert(0, str(SOURCE))
import worker
import checkpoint


def gpu(identifier='GPU-a', model='NVIDIA RTX 4090', total=24000, free=20000):
    return dict(index=0, uuid=identifier, name=model, memory_total_mib=total,
                memory_free_mib=free, utilization=0, processes=[])


def sample(cards=None):
    return dict(gpus=cards if cards is not None else [gpu()],
                host_memory_mib=64000, disk_free_mib=64000)


class Contracts(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).resolve().parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=str(scratch))
        self.root = Path(self.tmp.name)
        filesystem = mock.patch.object(worker.disk, 'filesystem', return_value=worker.disk.filesystem(self.root))
        filesystem.start()
        self.addCleanup(filesystem.stop)
        self.telemetry = mock.patch.object(worker, 'snapshot', return_value=sample())
        self.telemetry.start()
        self.addCleanup(self.telemetry.stop)
        self.addCleanup(self.tmp.cleanup)

    def request(self, **extra):
        output = self.root / ('output-' + extra.get('job_id', 'job').replace('/', '_'))
        output.mkdir(exist_ok=True)
        result = dict(disk=dict(paths=[str(output)], growth_mib=8, checkpoint_mib=2, safety_mib=1),
                      job_id='job', command=[sys.executable, '-c', 'pass'],
                      cwd=str(self.root), memory_mib=2000, max_runtime_seconds=10)
        result.update(extra)
        return result

    def queue(self, cards=None, **extra):
        if cards is not None:
            worker.snapshot.return_value = sample(cards)
        inventory = worker.dispatch(dict(action='probe', root=str(self.root)))
        values = dict(action='create_queue', root=str(self.root), queue_id='queue',
                      gpu_uuids=[g['uuid'] for g in inventory['gpus']],
                      inventory_id=inventory['inventory_id'], selection_confirmed=True)
        values.update(extra)
        return worker.dispatch(values)

    def submit(self, job=None):
        with mock.patch.object(worker.subprocess, 'Popen') as launch:
            launch.return_value.pid = 99999999
            result = worker.dispatch(dict(action='submit', root=str(self.root),
                                          queue_id='queue', job=job or self.request()))
        return result

    def test_probe_zero_one_mixed_and_read_only(self):
        for cards in ([], [gpu()], [gpu(), gpu('GPU-b', 'NVIDIA A100', 80000, 60000)]):
            worker.snapshot.return_value = sample(cards)
            answer = worker.dispatch(dict(action='probe', root=str(self.root)))
            self.assertEqual(len(answer['gpus']), len(cards))
            self.assertFalse((self.root / '.gpubackfill').exists())
        worker.dispatch(dict(action='status', root=str(self.root)))
        self.assertFalse((self.root / '.gpubackfill').exists())

    def test_prepare_only_status_is_empty_and_read_only(self):
        base = self.root / '.gpubackfill'
        (base / 'releases').mkdir(parents=True)
        (base / 'product.json').write_text('{"product":"GPUBackfill","state_version":2}')
        before = sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*'))
        self.assertEqual(worker.dispatch(dict(action='status', root=str(self.root)))['jobs'], [])
        self.assertEqual(before, sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*')))

    def test_inventory_ignores_index_usage_but_binds_hardware(self):
        before = worker.dispatch(dict(action='probe', root=str(self.root)))['inventory_id']
        worker.snapshot.return_value['gpus'][0].update(index=7, memory_free_mib=100)
        after = worker.dispatch(dict(action='probe', root=str(self.root)))['inventory_id']
        self.assertEqual(before, after)
        worker.snapshot.return_value['gpus'][0]['name'] = 'NVIDIA A100'
        self.assertNotEqual(after, worker.dispatch(dict(action='probe', root=str(self.root)))['inventory_id'])

    def test_selection_required_default_external_and_immutable(self):
        self.queue()
        queue = worker._read(self.root / '.gpubackfill' / 'queues' / 'queue.json')
        self.assertTrue(queue['allow_external'])
        with self.assertRaises((ValueError, FileExistsError)):
            self.queue()
        with self.assertRaises(ValueError):
            self.queue(selection_confirmed=False, queue_id='other')
        with self.assertRaises(ValueError):
            self.queue(inventory_id='invalid', queue_id='other')
        with self.assertRaises(ValueError):
            self.queue(gpu_uuids=['GPU-unknown'], queue_id='other')

    def test_request_validation_and_no_automatic_multicard(self):
        self.queue()
        self.submit()
        with self.assertRaises((ValueError, FileExistsError)):
            self.submit()
        for change in ({'job_id': '../bad'}, {'command': 'echo unsafe'},
                       {'command': ['python', '-c', 'pass']},
                       {'max_runtime_seconds': 0}, {'memory_mib': float('nan')},
                       {'cwd': '/'}, {'unknown': True}):
            with self.assertRaises(ValueError):
                self.submit(self.request(**dict({'job_id': 'invalid'}, **change)))
        with self.assertRaises(ValueError):
            self.submit(self.request(job_id='big', memory_mib=30000))

    def test_queue_pause_cancel_and_status(self):
        self.queue()
        self.submit()
        worker.dispatch(dict(action='queue_control', root=str(self.root), queue_id='queue', paused=True))
        status = worker.dispatch(dict(action='status', root=str(self.root), queue_id='queue'))
        self.assertTrue(status['queues'][0]['paused'])
        worker.dispatch(dict(action='cancel', root=str(self.root), job_id='job'))
        self.assertTrue((self.root / '.gpubackfill' / 'jobs' / 'job' / 'CANCEL').is_file())

    def test_opaque_checkpoint_identity_tamper_and_no_fallback(self):
        directory = self.root / 'state'
        cp = checkpoint.Checkpoint(directory, 'job', 'a' * 64, 'attempt-0001')
        cp.save_bytes(b'first', {'step': 1})
        cp.save_bytes(b'second', {'step': 2})
        self.assertEqual(cp.load_bytes()[0], b'second')
        with self.assertRaises(ValueError):
            checkpoint.validate_checkpoint(directory, 'job', 'b' * 64)
        manifest = json.loads((directory / 'latest.json').read_text())
        (directory / manifest['file']).write_bytes(b'broken')
        with self.assertRaises(ValueError):
            cp.load_bytes()

    def test_uncheckpointed_task_is_exclusive_and_does_not_share_external(self):
        self.queue()
        request = worker.validate_job(self.request(), self.root, worker._read(self.root / '.gpubackfill/queues/queue.json'))
        worker.snapshot.return_value['gpus'][0]['processes'] = [dict(pid=os.getpid(), used_mib=100)]
        worker.snapshot.return_value['gpus'][0]['utilization'] = 1
        self.assertIsNone(worker.acquire(self.root, request, 'attempt-0001'))
        worker.snapshot.return_value = sample()
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        self.assertIsNotNone(reservation)
        try:
            self.assertIsNone(worker.acquire(self.root, dict(request, job_id='another'), 'attempt-0001'))
        finally:
            reservation.close()

    def test_reservation_headroom_and_external_default(self):
        self.queue()
        request = worker.validate_job(self.request(resume={'enabled': True, 'max_restarts': 2}), self.root,
                                      worker._read(self.root / '.gpubackfill/queues/queue.json'))
        worker.snapshot.return_value['gpus'][0]['processes'] = [dict(pid=os.getpid(), used_mib=100)]
        worker.snapshot.return_value['gpus'][0]['utilization'] = 50
        first = worker.acquire(self.root, request, 'attempt-0001')
        self.assertIsNotNone(first)
        try:
            worker.snapshot.return_value['gpus'][0]['memory_free_mib'] = 4000
            self.assertIsNone(worker.acquire(self.root, dict(request, job_id='other'), 'attempt-0001'))
        finally:
            first.close()

    def test_multicard_requires_sharding_and_acquires_all_or_none(self):
        self.queue([gpu(), gpu('GPU-b')])
        mult = dict(sharding_supported=True, gpu_count=2, memory_mib_per_gpu=[16000, 16000],
                    compatible_models=['NVIDIA RTX 4090'])
        request = worker.validate_job(self.request(memory_mib=30000, multi_gpu=mult), self.root,
                                      worker._read(self.root / '.gpubackfill/queues/queue.json'))
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        self.assertEqual(set(reservation.uuids), {'GPU-a', 'GPU-b'})
        reservation.close()
        worker.snapshot.return_value['gpus'][1]['memory_free_mib'] = 100
        self.assertIsNone(worker.acquire(self.root, request, 'attempt-0002'))
        worker.snapshot.return_value['gpus'][1]['memory_free_mib'] = 20000
        smaller = worker.validate_job(self.request(job_id='small'), self.root,
                                      worker._read(self.root / '.gpubackfill/queues/queue.json'))
        single = worker.acquire(self.root, smaller, 'attempt-0001')
        self.assertIsNotNone(single)
        single.close()
        with self.assertRaises(ValueError):
            worker.validate_job(self.request(memory_mib=30000, multi_gpu=dict(mult, sharding_supported=False)), self.root,
                                worker._read(self.root / '.gpubackfill/queues/queue.json'))

    def test_heterogeneous_multicard_preserves_rank_budget_order(self):
        self.queue([gpu(total=8000, free=7000), gpu('GPU-b', 'NVIDIA A100', 14000, 13000)])
        multi = dict(sharding_supported=True, gpu_count=2, memory_mib_per_gpu=[4000, 10000],
                     compatible_models=['NVIDIA RTX 4090', 'NVIDIA A100'])
        request = worker.validate_job(self.request(memory_mib=20000, multi_gpu=multi), self.root,
                                      worker._read(self.root / '.gpubackfill/queues/queue.json'))
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        try:
            self.assertEqual(reservation.uuids, ['GPU-a', 'GPU-b'])
            self.assertEqual([g['memory_mib'] for g in reservation.record['gpus']], [4000, 10000])
        finally:
            reservation.close()

    def test_real_target_inherits_task_and_GPU_leases(self):
        self.queue()
        self.submit(self.request(resume={'enabled': True}))
        job = self.root / '.gpubackfill/jobs/job'
        request = worker._read(job / 'request.json')
        task = worker._lock(job / 'task.lock', existing=True)
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'],
                                 start_new_session=True, pass_fds=(task.fileno(), *reservation.fds))
        try:
            task.close()
            reservation.close()
            self.assertIsNone(worker._lock(job / 'task.lock', existing=True))
            self.assertFalse(reservation.released())
            self.assertEqual(len(worker._active(worker._base(self.root))), 1)
        finally:
            os.killpg(child.pid, signal.SIGTERM)
            child.wait(timeout=3)
        self.assertTrue(reservation.released())

    def test_dead_worker_is_reported_even_when_target_keeps_task_lease(self):
        self.queue()
        self.submit()
        job = self.root / '.gpubackfill/jobs/job'
        task = worker._lock(job / 'task.lock', existing=True)
        try:
            worker._write(job / 'STARTED', {'pid': 99999999}, exclusive=True)
            status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))
            self.assertEqual(status['jobs'][0]['status'], 'needs_verification')
            self.assertIsNone(worker._lock(job / 'task.lock', existing=True))
        finally:
            task.close()

    def test_status_rereads_terminal_after_acquiring_monitor_probe(self):
        self.queue()
        self.submit()
        job = self.root / '.gpubackfill/jobs/job'
        running = dict(job_id='job', queue_id='queue', status='running')
        worker._write(job / 'status.json', running)
        worker._write(job / 'STARTED', {'pid': 99999999}, exclusive=True)
        real_lock = worker._lock

        def finish_before_probe(path, **options):
            if Path(path).name == 'worker.lock':
                worker._write(job / 'status.json', dict(running, status='completed'))
            return real_lock(path, **options)

        with mock.patch.object(worker, '_lock', side_effect=finish_before_probe):
            status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))
        self.assertEqual(status['jobs'][0]['status'], 'completed')

    def test_launching_status_does_not_contend_with_worker_start(self):
        self.queue()
        self.submit()
        with mock.patch.object(worker, '_lock', side_effect=AssertionError('must not probe before STARTED')):
            status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))
        self.assertEqual(status['jobs'][0]['status'], 'launching')

    def test_inactive_reservation_read_probes_coexist(self):
        self.queue()
        request = worker.validate_job(self.request(), self.root,
                                      worker._read(self.root / '.gpubackfill/queues/queue.json'))
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        reservation.close()
        reader = worker._lock(reservation.path.with_suffix('.lock'), shared=True, existing=True)
        try:
            self.assertTrue(reservation.released())
            self.assertEqual(worker._active(worker._base(self.root)), [])
        finally:
            reader.close()

    def test_spawn_failure_is_terminal(self):
        self.queue()
        with mock.patch.object(worker.subprocess, 'Popen', side_effect=OSError('spawn failed')):
            with self.assertRaises(OSError):
                worker.dispatch(dict(action='submit', root=str(self.root), queue_id='queue', job=self.request()))
        status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))
        self.assertEqual(status['jobs'][0]['status'], 'failed')
        self.assertEqual(status['jobs'][0]['reason'], 'worker_spawn_failed')

    def test_reaped_leader_with_detached_descendant_never_signals_old_group(self):
        self.queue()
        code = ("import subprocess,sys; from pathlib import Path; "
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(10)'],"
                "start_new_session=True,close_fds=False); Path('descendant.pid').write_text(str(p.pid))")
        self.submit(self.request(command=[sys.executable, '-c', code]))
        try:
            with mock.patch.object(worker, '_signal') as send:
                worker.run_job(self.root, 'job', poll_interval=0.01)
                send.assert_not_called()
            status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))['jobs'][0]
            self.assertEqual(status['status'], 'needs_verification')
            self.assertEqual(status['reason'], 'unmanaged_descendants_hold_leases')
        finally:
            child_pid = int((self.root / 'descendant.pid').read_text())
            os.kill(child_pid, signal.SIGTERM)

    def test_full_opaque_checkpoint_exit75_resumes_and_code_error_does_not(self):
        self.queue()
        code = ("import os,sys; sys.path.insert(0,os.environ['GPU_BACKFILL_HELPER_DIR']); "
                "from checkpoint import Checkpoint; cp=Checkpoint.from_environment(); "
                "restored=cp.load_bytes(); "
                "assert restored is None or restored==(b'complete',{'step':1}); "
                "cp.save_bytes(b'complete',{'step':2 if restored else 1}); "
                "sys.exit(0 if restored else 75)")
        self.submit(self.request(command=[sys.executable, '-c', code], max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': 1, 'grace_seconds': 1}))
        worker.run_job(self.root, 'job', poll_interval=0.01)
        status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))['jobs'][0]
        self.assertEqual((status['status'], status['attempt']), ('completed', 2))
        self.submit(self.request(job_id='error', command=[sys.executable, '-c', code.replace('75)', '2)')],
                                 max_runtime_seconds=None, resume={'enabled': True, 'max_restarts': 2}))
        worker.run_job(self.root, 'error', poll_interval=0.01)
        status = worker.dispatch(dict(action='status', root=str(self.root), job_id='error'))['jobs'][0]
        self.assertEqual((status['status'], status['attempt']), ('failed', 1))

    def test_changed_disk_releases_lease_and_preserves_exit_receipt(self):
        self.queue()
        script = '''
import os
import sys
import time
from pathlib import Path
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
checkpoint = Checkpoint.from_environment()
stop = Path(os.environ['GPU_BACKFILL_STOP_FILE'])
while not stop.exists():
    time.sleep(0.01)
checkpoint.save_bytes(b'complete', {'step': 1})
sys.exit(75)
'''
        self.submit(self.request(job_id='changed-disk', command=[sys.executable, '-c', script], max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': 1, 'grace_seconds': 2}))

        def changed_disk(root, request, reservation):
            if reservation.record['pgid'] is not None:
                return 'disk_write_directory_changed'

        with mock.patch.object(worker, '_pressure', side_effect=changed_disk):
            worker.run_job(self.root, 'changed-disk', poll_interval=0.1)
        status = worker.dispatch(dict(action='status', root=str(self.root), job_id='changed-disk'))['jobs'][0]
        self.assertEqual((status['status'], status['attempt']), ('needs_verification', 1))
        self.assertEqual(status['last_attempt']['returncode'], 75)
        self.assertFalse(worker._active(worker._base(self.root)))

    def run_pressure_case(self, inspect):
        script = '''
import os
from pathlib import Path
import sys
import time

stop = Path(os.environ['GPU_BACKFILL_STOP_FILE'])
for _ in range(500):
    if stop.exists():
        sys.exit(75)
    if Path('inspection-complete').exists():
        sys.exit(0)
    time.sleep(0.01)
sys.exit(1)
'''
        self.submit(self.request(command=[sys.executable, '-c', script], max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': 0, 'grace_seconds': 1}))
        with mock.patch.object(worker, '_pressure', side_effect=inspect):
            worker.run_job(self.root, 'job', poll_interval=0.02)
        return worker._read(self.root / '.gpubackfill/jobs/job/attempts/attempt-0001/receipt.json')

    def check_peer_exit_during_inspection(self, release_lease):
        queue = self.queue(allow_external=False)['queue']
        request = worker.validate_job(self.request(job_id='peer', resume={'enabled': True}), self.root, queue)
        lease = worker.acquire(self.root, request, 'attempt-0001')
        self.addCleanup(lease.close)
        pressure = worker._pressure

        with subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                              stdin=subprocess.PIPE, start_new_session=True, pass_fds=lease.fds) as peer:
            lease.set_process(peer.pid)
            if release_lease:
                lease.close()
            self.assertFalse(lease.released())

            def snapshot(root):
                if peer.returncode is None:
                    stale = sample([dict(gpu(), processes=[dict(pid=peer.pid, used_mib=500)])])
                    peer.communicate(timeout=10)
                    self.assertEqual(lease.released(), release_lease)
                    return stale
                return sample()

            def inspect(root, request, reservation):
                if reservation.record['pgid'] is None:
                    return pressure(root, request, reservation)
                with mock.patch.object(worker, 'snapshot', side_effect=snapshot):
                    reason = pressure(root, request, reservation)
                if reason is None:
                    (root / 'inspection-complete').touch()
                return reason

            receipt = self.run_pressure_case(inspect)
        self.assertEqual(peer.returncode, 0)
        self.assertEqual((receipt['returncode'], receipt['reason']), (0, None))

    def test_running_inspection_rechecks_after_peer_releases_sampled_lease(self):
        self.check_peer_exit_during_inspection(release_lease=True)

    def test_running_inspection_rechecks_when_sampled_process_exits_before_lease_release(self):
        self.check_peer_exit_during_inspection(release_lease=False)

    def test_running_inspection_retries_busy_gate_then_detects_over_budget_gpu(self):
        self.queue()
        pressure = worker._pressure
        checks = []

        def inspect(root, request, reservation):
            pid = reservation.record['pgid']
            if pid is None:
                return pressure(root, request, reservation)
            checks.append(pid)
            high_usage = sample([dict(gpu(), processes=[dict(pid=pid, used_mib=2001)])])
            with mock.patch.object(worker, 'snapshot', return_value=high_usage):
                if len(checks) == 1:
                    with worker._lock(reservation.base / 'locks/admission.lock', existing=True):
                        return pressure(root, request, reservation)
                return pressure(root, request, reservation)

        receipt = self.run_pressure_case(inspect)
        self.assertEqual(len(checks), 2)
        self.assertEqual((receipt['returncode'], receipt['reason']), (75, 'GPU_memory_budget_exceeded'))

    def test_running_inspection_stops_after_continuous_gate_contention(self):
        self.queue()
        pressure = worker._pressure
        writer = None
        checks = []

        def inspect(root, request, reservation):
            nonlocal writer
            if reservation.record['pgid'] is not None:
                checks.append(reservation.record['pgid'])
                if writer is None:
                    writer = worker._lock(reservation.base / 'locks/admission.lock', existing=True)
                    self.addCleanup(writer.close)
            return pressure(root, request, reservation)

        with mock.patch.object(worker, 'PRESSURE_INSPECTION_TIMEOUT_SECONDS', 0.12, create=True):
            receipt = self.run_pressure_case(inspect)
        self.assertGreater(len(checks), 1)
        self.assertEqual(receipt['returncode'], 75)
        self.assertIn('admission gate busy during inspection', receipt['reason'])

    def test_inspection_shares_ledger_reads_and_releases_gate_before_sampling(self):
        queue = self.queue()['queue']
        request = worker.validate_job(self.request(), self.root, queue)
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        self.addCleanup(reservation.close)
        gate = reservation.base / 'locks/admission.lock'
        read_active = worker._active

        def check_reader(base):
            writer = worker._lock(gate, existing=True)
            if writer is not None:
                writer.close()
            self.assertIsNone(writer)
            with worker._lock(gate, shared=True, existing=True):
                return read_active(base)

        def snapshot(root):
            with worker._lock(gate, existing=True):
                return sample()

        with mock.patch.object(worker, '_active', side_effect=check_reader) as read, \
                mock.patch.object(worker, 'snapshot', side_effect=snapshot):
            self.assertIsNone(worker._pressure(self.root, request, reservation))
        self.assertEqual(read.call_count, 2)

    def test_running_inspection_stops_immediately_for_corrupt_live_ledger(self):
        self.queue()
        pressure = worker._pressure
        checks = []

        def inspect(root, request, reservation):
            if reservation.record['pgid'] is not None:
                checks.append(reservation.record['pgid'])
                worker._write(reservation.path, {})
            return pressure(root, request, reservation)

        receipt = self.run_pressure_case(inspect)
        self.assertEqual(len(checks), 1)
        self.assertEqual((receipt['returncode'], receipt['reason']),
                         (75, 'resource_or_ledger_unavailable: invalid reservation ledger'))

    def test_detached_submission_and_worker_complete(self):
        self.queue()
        with mock.patch.object(worker.subprocess, 'Popen') as launch:
            launch.return_value.pid = 99999999
            worker.dispatch(dict(action='submit', root=str(self.root), queue_id='queue', job=self.request()))
            self.assertTrue(launch.call_args.kwargs['start_new_session'])
        worker.run_job(self.root, 'job', poll_interval=0.01)
        status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))
        self.assertEqual(status['jobs'][0]['status'], 'completed')

    def settle_pressure(self, *, exceeded=False, max_restarts=0, inspection_stop=False):
        self.queue([gpu(total=24000.0)])
        script = '''
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
from disk import DiskBudget
cp = Checkpoint.from_environment()
if cp.resume:
    assert cp.load_bytes() == (b'opaque', {'step': 5})
    Path('resumed').write_text(os.environ['GPU_BACKFILL_ATTEMPT'])
    sys.exit(0)
DiskBudget.from_environment().reserve(9, 2, {'step': 1})
deadline = time.monotonic() + 10
while time.monotonic() < deadline and not cp.stopping:
    time.sleep(0.01)
cp.exit_if_requested(lambda: cp.save_bytes(b'opaque', {'step': 5}))
sys.exit(17)
'''
        self.submit(self.request(command=[sys.executable, '-c', script], max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': max_restarts, 'grace_seconds': 3}))
        pressure = worker._pressure

        def inspect(root, request, reservation):
            pid = reservation.record['pgid']
            if (pid is None or reservation.record['attempt'] != 'attempt-0001'
                    or reservation.record['disk']['sequence'] == 0):
                return pressure(root, request, reservation)
            if inspection_stop:
                return 'resource_or_ledger_unavailable: admission gate busy during inspection'
            # Source receipts from older v2 workers can contain this retired stop reason.
            if not exceeded:
                return 'GPU_memory_headroom'
            card = dict(gpu(total=24000.0), processes=[dict(pid=pid, used_mib=2001)])
            with mock.patch.object(worker, 'snapshot', return_value=sample([card])):
                return pressure(root, request, reservation)

        with mock.patch.object(worker, '_pressure', side_effect=inspect):
            worker.run_job(self.root, 'job', poll_interval=0.02)
        job = self.root / '.gpubackfill/jobs/job'
        return job, worker._read(job / 'status.json')

    def test_true_gpu_budget_overrun_does_not_restart_or_accept_recovery(self):
        job, state = self.settle_pressure(exceeded=True, max_restarts=1)
        self.assertEqual((state['status'], state['attempt']), ('failed', 1))
        self.assertEqual(state['last_attempt']['reason'], 'GPU_memory_budget_exceeded')
        self.assertEqual(state['last_attempt']['returncode'], 75)
        with self.assertRaisesRegex(ValueError, 'not eligible'):
            worker.dispatch(dict(action='recover', root=str(self.root), job_id='job', request_id=state['request_id'],
                                 attempt=1, recovery_confirmed=True))
        self.assertFalse((job / 'attempts/attempt-0002').exists())

    def test_authorized_headroom_recovery_waits_and_consumes_receipt_once(self):
        job, state = self.settle_pressure()
        self.assertEqual((state['status'], state['attempt']), ('failed', 1))
        self.assertEqual(state['last_attempt']['reason'], 'GPU_memory_headroom')
        first = job / 'attempts/attempt-0001'
        disk_state = worker._read(first / 'disk-response.json')['disk']
        self.assertEqual((disk_state['sequence'], disk_state['growth_mib']), (1, 9))
        preserved = {p: p.read_bytes() for p in (job / 'request.json', job / 'STARTED', first / 'STOP',
                                                  first / 'receipt.json')}

        def wait_for(predicate):
            deadline = time.monotonic() + 18
            while time.monotonic() < deadline:
                current = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))['jobs'][0]
                if predicate(current):
                    return current
                time.sleep(0.05)
            self.fail('recovery did not reach expected state: ' + repr(current))

        bins = self.root / 'bin'
        bins.mkdir()
        free = self.root / 'memory-free'
        free.write_text('512\n')
        smi = bins / 'nvidia-smi'
        smi.write_text('#!/bin/sh\ncase "$*" in\n'
                       '  *--query-gpu=*) printf "0, GPU-a, NVIDIA RTX 4090, 24000, %s, 0\\n" "$(cat "$UXU_TEST_GPU_FREE")";;\n'
                       '  *--query-compute-apps=*) exit 0;;\n'
                       '  *) exit 2;;\nesac\n')
        smi.chmod(0o700)
        control = dict(action='recover', root=str(self.root), job_id='job', request_id=state['request_id'],
                       attempt=1, recovery_confirmed=True)
        popen = subprocess.Popen
        spawned = []

        def launch(*args, **kwargs):
            self.assertTrue(worker.dispatch(control)['duplicate'])
            child = popen(*args, **kwargs)
            spawned.append(child)
            return child

        with mock.patch.dict(os.environ, PATH=str(bins) + os.pathsep + os.environ['PATH'], UXU_TEST_GPU_FREE=str(free)), \
                mock.patch.object(worker.subprocess, 'Popen', side_effect=launch):
            accepted = worker.dispatch(control)
        try:
            self.assertFalse(accepted['duplicate'])
            waiting = wait_for(lambda value: value['status'] == 'waiting_resume'
                               and value['reason'] == 'no_admitted_GPU')
            self.assertEqual(waiting['runtime_seconds'], state['runtime_seconds'])
            self.assertNotIn('returncode', waiting)
            self.assertEqual(waiting['last_attempt'], state['last_attempt'])
            self.assertTrue(worker.dispatch(control)['duplicate'])
            self.assertFalse((job / 'attempts/attempt-0002').exists())
            restored = self.root / 'restored-free'
            restored.write_text('20000\n')
            restored.replace(free)
            done = wait_for(lambda value: value['status'] in worker.TERMINAL)
            self.assertEqual((done['status'], done['attempt']), ('completed', 2))
            self.assertGreater(done['runtime_seconds'], state['runtime_seconds'])
            self.assertEqual((self.root / 'resumed').read_text(), 'attempt-0002')
            resumed_disk = worker._read(job / 'attempts/attempt-0002/disk-response.json')['disk']
            self.assertEqual(resumed_disk, dict(disk_state, sequence=0))
            duplicate = worker.dispatch(control)
            self.assertTrue(duplicate['duplicate'])
            self.assertEqual(duplicate['next_attempt'], 2)
            self.assertEqual({p: p.read_bytes() for p in preserved}, preserved)
            self.assertFalse((job / 'attempts/attempt-0003').exists())
        finally:
            worker.dispatch(dict(action='cancel', root=str(self.root), job_id='job'))
            wait_for(lambda value: value['status'] in worker.TERMINAL)
            self.assertEqual([child.wait(timeout=10) for child in spawned], [0])

    def test_recovery_accepts_settled_inspection_gate_timeout(self):
        job, state = self.settle_pressure(inspection_stop=True)
        control = dict(action='recover', root=str(self.root), job_id='job', request_id=state['request_id'],
                       attempt=1, recovery_confirmed=True)
        with mock.patch.object(worker.subprocess, 'Popen') as launch:
            approved = worker.dispatch(control)
            launch.assert_called_once()
        self.assertEqual(approved['reason'], 'resource_or_ledger_unavailable: admission gate busy during inspection')
        self.assertEqual(approved['next_attempt'], 2)
        self.assertEqual(worker._read(job / 'status.json'), state)

    def test_recovery_rejects_unsettled_or_changed_evidence(self):
        job, state = self.settle_pressure()
        control = dict(action='recover', root=str(self.root), job_id='job', request_id=state['request_id'],
                       attempt=1, recovery_confirmed=True)
        attempt = job / 'attempts/attempt-0001'
        with self.assertRaisesRegex(ValueError, 'request identity'):
            worker.dispatch(dict(control, request_id='f' * 64))
        with worker._lock(job / 'task.lock', existing=True):
            with self.assertRaisesRegex(ValueError, 'holds its lease'):
                worker.dispatch(control)
        stop_file = attempt / 'STOP'
        stop = stop_file.read_bytes()
        worker._write(stop_file, {'reason': 'runtime_budget'})
        with self.assertRaisesRegex(ValueError, 'not eligible'):
            worker.dispatch(control)
        stop_file.write_bytes(stop)
        manifest = worker._read(job / 'checkpoints/latest.json')
        payload = job / 'checkpoints' / manifest['file']
        payload.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'checkpoint bytes'):
            worker.dispatch(control)
        payload.write_bytes(b'opaque')
        approval = attempt / 'recovery.json'
        self.assertFalse(approval.exists())
        with mock.patch.object(worker.subprocess, 'Popen', side_effect=OSError('script spawn failed')):
            with self.assertRaisesRegex(OSError, 'script spawn failed'):
                worker.dispatch(control)
        self.assertIsNone(worker._read(approval)['worker_pid'])
        cp = checkpoint.Checkpoint(job / 'checkpoints', 'job', state['request_id'], 'attempt-0001')
        cp.save_bytes(b'different', {'step': 6})
        with mock.patch.object(worker.subprocess, 'Popen') as launch:
            with self.assertRaisesRegex(ValueError, 'evidence changed'):
                worker.dispatch(control)
            launch.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'authorization no longer matches'):
            worker.run_job(self.root, 'job', poll_interval=0.02, recovery_attempt=1)
        self.assertEqual(worker._read(job / 'status.json'), state)

    def test_recovery_bootstrap_deploys_only_for_a_new_valid_handoff(self):
        import bootstrap

        job, state = self.settle_pressure()
        files = {name: (SOURCE / name).read_bytes().decode('utf-8') for name in bootstrap.FILES}
        earlier = {**files, 'worker.py': files['worker.py'] + '\n# Existing release fixture\n'}
        control = dict(action='recover', root=str(self.root), job_id='job', request_id=state['request_id'],
                       attempt=1, recovery_confirmed=True)
        current = self.root / '.gpubackfill/current.json'

        def rpc(request, bundle=files):
            envelope = dict(request=request, files=bundle, release_id=bootstrap.identity(bundle))
            result = subprocess.run([sys.executable, '-I', '-B', str(SOURCE / 'bootstrap.py')],
                                    input=json.dumps(envelope), text=True, capture_output=True, check=True, timeout=20)
            return json.loads(result.stdout)

        def wait_status(expected):
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                latest = worker._read(job / 'status.json')
                if latest['status'] == expected:
                    return latest
                time.sleep(0.05)
            self.fail('recovery did not reach expected state: ' + repr(latest))

        previous = rpc(dict(action='prepare', root=str(self.root)), earlier)
        self.assertEqual(previous['release_id'], bootstrap.identity(earlier))
        before = current.read_bytes()
        denied = rpc(dict(control, request_id='f' * 64))
        self.assertIn('request identity changed', denied['error'])
        self.assertEqual(current.read_bytes(), before)
        self.assertFalse((self.root / '.gpubackfill' / 'releases' / bootstrap.identity(files)).exists())

        queue_path = self.root / '.gpubackfill/queues/queue.json'
        queue = worker._read(queue_path)
        worker._write(queue_path, dict(queue, allow_external=False))
        denied = rpc(control)
        self.assertIn('immutable queue changed', denied['error'])
        self.assertEqual(current.read_bytes(), before)
        worker._write(queue_path, queue)
        worker.dispatch(dict(action='queue_control', root=str(self.root), queue_id='queue', paused=True))
        accepted = rpc(control)
        self.assertFalse(accepted['duplicate'])
        try:
            running = wait_status('waiting_resume')
            release_id = bootstrap.identity(files)
            self.assertEqual(worker._read(current)['release_id'], release_id)
            command = Path('/proc', str(running['worker_pid']), 'cmdline').read_bytes().split(b'\0')
            self.assertEqual(command[2].decode(), str(self.root / '.gpubackfill/releases' / release_id / 'worker.py'))
            repeated = rpc(control, earlier)
            self.assertTrue(repeated['duplicate'])
            self.assertEqual(repeated['next_attempt'], 2)
            self.assertEqual(worker._read(current)['release_id'], release_id)
            self.assertFalse((job / 'attempts/attempt-0002').exists())
        finally:
            worker.dispatch(dict(action='cancel', root=str(self.root), job_id='job'))
            wait_status('cancelled')

    def test_later_gpu_budget_overrun_takes_priority_over_headroom(self):
        cards = [gpu(), gpu('GPU-b')]
        queue = self.queue(cards)['queue']
        request = worker.validate_job(self.request(memory_mib=25000, resume={'enabled': True}, multi_gpu={
            'sharding_supported': True, 'gpu_count': 2, 'memory_mib_per_gpu': [2000, 2000],
            'compatible_models': ['NVIDIA RTX 4090']
        }), self.root, queue)
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        self.addCleanup(reservation.close)
        with subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                              stdin=subprocess.PIPE, start_new_session=True) as peer:
            reservation.set_process(peer.pid)
            cards[0]['memory_free_mib'] = 512
            cards[1]['processes'] = [dict(pid=peer.pid, used_mib=2001)]
            self.assertEqual(worker._pressure(self.root, request, reservation), 'GPU_memory_budget_exceeded')

    def test_running_job_keeps_its_lease_when_external_gpu_usage_rises(self):
        self.queue(allow_external=False)
        pressure = worker._pressure
        verified = []
        with subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE) as peer:
            def inspect(root, request, reservation):
                pid = reservation.record['pgid']
                if pid is None:
                    return pressure(root, request, reservation)
                # The second free-memory sample predates the external allocation.
                free = 512 if not verified else 20000
                card = dict(gpu(free=free), processes=[dict(pid=pid, used_mib=500), dict(pid=peer.pid, used_mib=22000)])
                with mock.patch.object(worker, 'snapshot', return_value=sample([card])):
                    reason = pressure(root, request, reservation)
                if reason is None:
                    self.assertFalse(reservation.released())
                    verified.append(free)
                    if len(verified) == 2:
                        (root / 'inspection-complete').touch()
                return reason

            try:
                receipt = self.run_pressure_case(inspect)
            finally:
                peer.communicate(timeout=10)
        self.assertEqual((receipt['returncode'], receipt['reason']), (0, None))
        self.assertGreaterEqual(len(verified), 2)
        self.assertFalse((self.root / '.gpubackfill/jobs/job/attempts/attempt-0001/STOP').exists())

    def test_admission_fills_the_tightest_safe_gap_and_tries_other_leases(self):
        cards = [gpu(), gpu('GPU-b', free=5000)]
        queue = self.queue(cards)['queue']
        request = worker.validate_job(self.request(resume={'enabled': True}), self.root, queue)
        first = worker.acquire(self.root, request, 'attempt-0001')
        with self.subTest('tightest gap'):
            self.assertEqual(first.uuids, ['GPU-b'])
        first.close()
        with worker._lock(first.base / 'locks/GPU-b.lock'):
            second = worker.acquire(self.root, request, 'attempt-0001')
            self.assertIsNotNone(second)
            with self.subTest('busy preferred GPU'):
                self.assertEqual(second.uuids, ['GPU-a'])
            second.close()

    def test_memory_pool_opt_in_is_bounded_and_passed_only_to_the_target(self):
        queue = self.queue()['queue']
        with self.assertRaisesRegex(ValueError, 'pool'):
            worker.validate_job(self.request(gpu_memory_pool_mib_per_gpu=[2001]), self.root, queue)
        with self.assertRaisesRegex(ValueError, 'pool'):
            worker.validate_job(self.request(gpu_memory_pool_mib_per_gpu=[1, 2]), self.root, queue)
        code = ('import os; from pathlib import Path; '
                'Path("pool").write_text(os.environ["GPU_BACKFILL_GPU_MEMORY_POOL_MIB_PER_GPU"])')
        self.submit(self.request(gpu_memory_pool_mib_per_gpu=[438], command=[sys.executable, '-c', code]))
        worker.run_job(self.root, 'job', poll_interval=0.02)
        self.assertEqual(json.loads((self.root / 'pool').read_text()), [438])


if __name__ == '__main__':
    unittest.main(verbosity=2)
