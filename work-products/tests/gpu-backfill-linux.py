"""Isolated Linux contracts; run with the repository .venv Python, no GPU required."""
from contextlib import nullcontext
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
                      cwd=str(self.root), memory_mib=2000, host_memory_mib=128, max_runtime_seconds=10,
                      resume={'enabled': False})
        result.update(extra)
        if result['resume'].get('enabled') is True:
            result['resume'] = {'stop_protocol': 'checkpoint_exit_75', **result['resume']}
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

    def test_plan_fills_both_gpus_with_the_larger_parallel_group(self):
        self.queue([gpu(free=10000), gpu('GPU-b', free=4200)])
        jobs = [dict(job=self.request(job_id=name, memory_mib=memory, max_runtime_seconds=None,
                                      resume={'enabled': True}), depends_on=after)
                for name, memory, after in [('large', 8000, []), ('small', 3000, []), ('medium-a', 4300, []),
                                           ('medium-b', 4300, []), ('dependent', 1024, ['medium-a'])]]
        base = self.root / '.gpubackfill'
        before = sorted(base.rglob('*'))
        answer = worker.dispatch(dict(action='plan', root=str(self.root), queue_id='queue', jobs=jobs))
        placements = {item['job_id']: item['gpus'] for item in answer['ready']}
        self.assertEqual(placements, {'small': [{'uuid': 'GPU-b', 'memory_mib': 3000}],
                                      'medium-a': [{'uuid': 'GPU-a', 'memory_mib': 4300}],
                                      'medium-b': [{'uuid': 'GPU-a', 'memory_mib': 4300}]})
        reasons = {item['job_id']: item['reason'] for item in answer['waiting']}
        self.assertEqual(reasons, {'dependent': 'dependencies_pending', 'large': 'GPU_memory_headroom'})
        self.assertEqual(sorted(base.rglob('*')), before)

    def test_plan_defers_large_blockers_without_overbooking(self):
        self.queue([gpu(free=11024), gpu('GPU-b', free=11024)])
        jobs = [dict(job=self.request(job_id=name, memory_mib=memory, max_runtime_seconds=None,
                                      resume={'enabled': True}), depends_on=[])
                for name, memory in [('large', 10000), ('medium-a', 7000), ('medium-b', 7000),
                                     ('small-a', 3000), ('small-b', 3000)]]
        request = dict(action='plan', root=str(self.root), queue_id='queue', jobs=jobs)
        answer = worker.dispatch(request)
        self.assertEqual({row['job_id'] for row in answer['ready']}, {'medium-a', 'medium-b', 'small-a', 'small-b'})
        self.assertEqual(answer['waiting'], [dict(job_id='large', reason='GPU_memory_headroom')])
        for uuid in ('GPU-a', 'GPU-b'):
            self.assertEqual(sorted(card['memory_mib'] for item in answer['ready']
                                    for card in item['gpus'] if card['uuid'] == uuid), [3000, 7000])
        self.assertEqual(worker.dispatch(dict(request, jobs=jobs[::-1])), answer)
        self.assertFalse(list((self.root / '.gpubackfill/jobs').iterdir()))

    def test_plan_can_defer_just_one_of_two_equally_large_jobs(self):
        self.queue([gpu(free=13024), gpu('GPU-b', free=5024), gpu('GPU-c', free=10024)])
        jobs = [dict(job=self.request(job_id='j' + str(i), memory_mib=memory, max_runtime_seconds=None,
                                      resume={'enabled': True}), depends_on=[])
                for i, memory in enumerate([9000, 5000, 1000, 9000, 6000])]
        result = worker.dispatch(dict(action='plan', root=str(self.root), queue_id='queue', jobs=jobs))
        self.assertEqual(sorted(g['memory_mib'] for job in result['ready'] for g in job['gpus']),
                         [1000, 5000, 6000, 9000])

    def test_plan_reuses_only_same_snapshot_path_comparisons(self):
        self.queue([gpu(free=11024), gpu('GPU-b', free=11024)])
        jobs = [dict(job=self.request(job_id='j' + str(i), memory_mib=memory, max_runtime_seconds=None,
                                      resume={'enabled': True}), depends_on=[])
                for i, memory in enumerate([10000, 7000, 7000, 3000, 3000, 2000])]
        request = dict(action='plan', root=str(self.root), queue_id='queue', jobs=jobs)
        with mock.patch.object(worker.disk, 'conflicts', wraps=worker.disk.conflicts) as conflicts:
            self.assertEqual(len(worker.dispatch(request)['ready']), 4)
            pairs = [(tuple(call.args[0]), tuple(call.args[1])) for call in conflicts.call_args_list]
            self.assertGreater(len(pairs), 0)
            self.assertEqual(len(pairs), len(set(pairs)))
        for item in jobs:
            item['job']['disk'] = jobs[0]['job']['disk']
        self.assertEqual(len(worker.dispatch(request)['ready']), 1)

    def test_probe_lists_only_matching_confirmed_queues_and_preserves_pause(self):
        cards = [gpu(), gpu('GPU-b')]
        self.queue(cards, gpu_uuids=['GPU-b'], allow_external=False)
        worker.dispatch(dict(action='queue_control', root=str(self.root), queue_id='queue', paused=True))
        probe = dict(action='probe', root=str(self.root))
        first = worker.dispatch(probe)
        self.assertEqual(first['confirmed_queues'], [
            dict(queue_id='queue', gpu_uuids=['GPU-b'], allow_external=False, paused=True)])
        cards[0]['index'] = 9
        self.assertEqual(worker.dispatch(probe)['confirmed_queues'], first['confirmed_queues'])
        cards[0]['name'] = 'changed device'
        self.assertEqual(worker.dispatch(probe)['confirmed_queues'], [])
        self.assertTrue(worker._paused(self.root / '.gpubackfill', 'queue'))

    def test_compact_status_preserves_actionable_fields_and_full_evidence(self):
        self.queue()
        self.submit()
        self.submit(self.request(job_id='other'))
        path = self.root / '.gpubackfill/jobs/job/status.json'
        full = worker._read(path)
        full.update(status='needs_verification', recorded_status='waiting_resume', attempt=2,
                    reason='worker_or_host_stopped', worker_release_id='b' * 64, runtime_seconds=41,
                    gpu_uuids=['GPU-a'], last_admission_sample={'sampled_at': 123},
                    last_attempt={'attempt': 2, 'returncode': 75, 'reason': 'GPU_memory_headroom'})
        worker._write(path, full)
        saved = path.read_bytes()
        query = dict(action='status', root=str(self.root), job_id='job')
        brief = worker.dispatch(dict(query, compact=True))
        self.assertEqual(len(brief['jobs']), 1)
        row = brief['jobs'][0]
        for key in ('job_id', 'queue_id', 'attempt', 'request_id', 'worker_release_id', 'gpu_uuids',
                    'status', 'recorded_status', 'reason', 'runtime_seconds'):
            self.assertEqual(row[key], full[key])
        self.assertNotIn('last_admission_sample', row)
        self.assertEqual(worker.dispatch(query)['jobs'], [full])
        self.assertEqual(path.read_bytes(), saved)
        with self.assertRaises(ValueError):
            worker.dispatch(dict(query, compact='yes'))

    def test_plan_checks_completed_dependencies_and_conflicting_write_paths(self):
        self.queue()
        self.submit(self.request(job_id='prerequisite'))
        worker.run_job(self.root, 'prerequisite', poll_interval=.02)
        one = self.request(job_id='a', resume={'enabled': True}, max_runtime_seconds=None)
        two = self.request(job_id='b', resume={'enabled': True}, disk=one['disk'], max_runtime_seconds=None)
        jobs = [dict(job=one, depends_on=['prerequisite']), dict(job=two, depends_on=[])]
        request = dict(action='plan', root=str(self.root), queue_id='queue', jobs=jobs)
        view = worker.dispatch(request)
        self.assertEqual([item['job_id'] for item in view['ready']], ['a'])
        self.assertEqual(view['waiting'], [{'job_id': 'b', 'reason': 'disk_write_path_reserved'}])
        jobs[0]['depends_on'] = ['b']
        jobs[1]['depends_on'] = ['a']
        with self.assertRaisesRegex(ValueError, 'dependency cycle'):
            worker.dispatch(request)

    def test_submit_rejects_unverified_resume_before_creating_a_job(self):
        self.queue()
        base = self.root / '.gpubackfill'
        for resume in (None, {'enabled': True}, {'stop_protocol': 'manual_checkpoint'},
                       {'enabled': False, 'stop_protocol': 'checkpoint_exit_75'}):
            with self.subTest(resume=resume):
                request = self.request()
                if resume is None:
                    request.pop('resume', None)
                else:
                    request['resume'] = resume
                with self.assertRaisesRegex(ValueError, 'checkpoint_exit_75.*exclusive'):
                    self.submit(request)
                self.assertFalse((base / 'jobs/job').exists())
        self.submit(self.request(resume={'stop_protocol': 'checkpoint_exit_75'}))
        saved = worker._read(base / 'jobs/job/request.json')
        self.assertTrue(saved['resume']['enabled'])
        self.assertEqual(saved['resume']['stop_protocol'], 'checkpoint_exit_75')
        self.submit(self.request(job_id='exclusive', resume={'enabled': False}))
        self.assertFalse(worker._read(base / 'jobs/exclusive/request.json')['resume']['enabled'])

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

    def test_host_available_drop_blocks_new_admission_without_stopping_live_groups(self):
        queue = self.queue()['queue']
        request = worker.validate_job(self.request(host_memory_mib=16000,
                                      resume={'stop_protocol': 'checkpoint_exit_75'}), self.root, queue)
        another = worker.validate_job(self.request(job_id='peer', host_memory_mib=16000,
                                      resume={'stop_protocol': 'checkpoint_exit_75'}), self.root, queue)
        with subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE,
                              start_new_session=True) as first, \
                subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE,
                                 start_new_session=True) as second:
            leases = [worker.acquire(self.root, item, 'attempt-0001') for item in (request, another)]
            try:
                for lease, process in zip(leases, (first, second)):
                    self.assertIsNotNone(lease)
                    lease.set_process(process.pid)
                available = dict(sample(), host_memory_mib=18000)
                with mock.patch.object(worker, 'snapshot', return_value=available):
                    self.assertIsNone(worker.acquire(self.root, dict(request, job_id='waiting'), 'attempt-0001'))
                    self.assertEqual([worker._pressure(self.root, item, lease)
                                      for item, lease in zip((request, another), leases)], [None, None])

                clock = [100]
                with mock.patch.object(worker.time, 'monotonic', side_effect=lambda: clock[0]):
                    available['host_memory_mib'] = 100
                    with mock.patch.object(worker, 'snapshot', return_value=available):
                        self.assertIsNone(worker._pressure(self.root, request, leases[0]))
                        clock[0] += 5
                        available['host_memory_mib'] = 18000
                        self.assertIsNone(worker._pressure(self.root, request, leases[0]))
                        clock[0] += 60
                        available['host_memory_mib'] = 100
                        self.assertIsNone(worker._pressure(self.root, request, leases[0]))
                        clock[0] += 20
                        self.assertEqual(worker._pressure(self.root, request, leases[0]), 'host_memory_critical')
            finally:
                for lease in leases:
                    if lease is not None:
                        lease.close()
                first.stdin.close()
                second.stdin.close()

    def test_host_admission_credits_only_verified_resident_anonymous_memory(self):
        queue = self.queue()['queue']
        shared = {'stop_protocol': 'checkpoint_exit_75'}
        existing = worker.validate_job(self.request(host_memory_mib=768, resume=shared), self.root, queue)
        pending = worker.validate_job(self.request(job_id='waiting', host_memory_mib=512, resume=shared), self.root, queue)
        resident = worker.acquire(self.root, existing, 'attempt-0001')
        self.addCleanup(resident.close)
        script = ('import sys; block=bytearray(64*1024*1024); block[::4096]=b"x"*16384; '
                  'print("ready", flush=True); sys.stdin.read()')
        with subprocess.Popen([sys.executable, '-c', script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              start_new_session=True, pass_fds=resident.fds) as target:
            try:
                self.assertEqual(target.stdout.readline(), b'ready\n')
                resident.set_process(target.pid)
                available = 1230

                def observe(_root):
                    return dict(sample(), host_memory_mib=available, host_observed_at=time.monotonic())

                def admit():
                    return worker.acquire(self.root, pending, 'attempt-0001')

                with mock.patch.object(worker, 'snapshot', side_effect=observe), \
                        mock.patch.object(worker, '_host_available_mib', side_effect=lambda: available, create=True):
                    admitted = admit()
                    self.assertIsNotNone(admitted)
                    try:
                        self.assertIsNone(worker._pressure(self.root, pending, admitted))
                        self.assertGreaterEqual(admitted.host_sample['resident_credit_mib'], 64)
                        self.assertEqual(admitted.record['host_memory_mib'], 512)
                    finally:
                        admitted.close()
                    available = 900
                    self.assertIsNone(admit())
                    available = 1230
                    with mock.patch.object(worker, '_leader_anon_mib', side_effect=PermissionError('unreadable')):
                        self.assertIsNone(admit())
                    sidecar = resident.path.with_suffix('.host-identity')
                    proof = worker._read(sidecar)
                    worker._write(sidecar, dict(proof, start_ticks=proof['start_ticks'] + 1))
                    self.assertIsNone(admit())
                    sidecar.unlink()
                    self.assertIsNone(admit())
            finally:
                target.stdin.close()

    def test_status_separates_capacity_waits_lock_contention_and_target_exit(self):
        self.queue()
        self.submit()
        base = self.root / '.gpubackfill'
        worker.snapshot.return_value = dict(sample(), host_memory_mib=64)
        control = dict(action='status', root=str(self.root), job_id='job')
        real_sleep = time.sleep
        recorded = []
        gate = None

        def check_wait(seconds):
            nonlocal gate
            state = worker.dispatch(control)['jobs'][0]
            if state['status'] == 'waiting' and len(recorded) < 3:
                recorded.append(state)
                if len(recorded) == 1:
                    worker.snapshot.return_value = sample([gpu(free=3000)])
                elif len(recorded) == 2:
                    gate = worker._lock(base / 'locks/admission.lock', existing=True)
                else:
                    gate.close()
                    worker.snapshot.return_value = sample()
            real_sleep(seconds)

        try:
            with mock.patch.object(worker.time, 'sleep', side_effect=check_wait):
                worker.run_job(self.root, 'job', poll_interval=.02)
        finally:
            if gate is not None:
                gate.close()
        self.assertEqual([state['reason'] for state in recorded],
                         ['host_memory_mib_headroom', 'GPU_memory_headroom', 'admission_gate_busy'])
        self.assertEqual(recorded[0]['last_admission_sample']['host_memory']['available_mib'], 64)
        self.assertEqual(recorded[0]['last_admission_sample']['gpus'][0]['memory_free_mib'], 20000)
        prior = recorded[1]['last_admission_sample']
        self.assertEqual(prior, recorded[2]['last_admission_sample'])
        self.assertEqual(prior['reason'], 'GPU_memory_headroom')
        self.assertGreater(prior['sampled_at'], 0)
        final = worker.dispatch(control)['jobs'][0]
        self.assertEqual((final['status'], final['last_attempt']['returncode']), ('completed', 0))

    def calibrate_host(self, name='calibration', *, step=1, cap=1024, sampled_pss=None):
        code = '''
import os, sys, time
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from disk import DiskBudget
block = bytearray(64 * 1024 * 1024)
block[::4096] = b'x' * 16384
DiskBudget.from_environment().reserve(8, 2, {'step': int(sys.argv[1])})
time.sleep(0.8)
'''
        estimate = {'workload_key': 'a' * 64, 'calibration': True}
        initial = self.submit(self.request(job_id=name, command=[sys.executable, '-c', code, str(step)],
                                           host_memory_mib=cap, host_memory_estimate=estimate,
                                           max_runtime_seconds=None, resume={'enabled': True}))
        self.assertEqual(initial['host_memory']['estimate_mib'], cap)
        telemetry = nullcontext() if sampled_pss is None else mock.patch.object(worker, '_host_usage_mib', return_value=sampled_pss)
        with telemetry:
            worker.run_job(self.root, name, poll_interval=.02)
        job = self.root / '.gpubackfill' / 'jobs' / name
        self.assertEqual(worker._read(job / 'status.json')['status'], 'completed')
        return job

    def test_host_estimate_uses_measured_same_workload_and_positive_progress(self):
        self.queue()
        self.calibrate_host('no-progress', step=0)
        request = self.request(job_id='next', host_memory_mib=1024, max_runtime_seconds=None,
                               host_memory_estimate={'workload_key': 'a' * 64}, resume={'enabled': True})
        plan = dict(action='plan', root=str(self.root), queue_id='queue', jobs=[dict(job=request, depends_on=[])])
        with mock.patch.object(worker, 'snapshot', return_value=dict(sample(), host_memory_mib=700)):
            self.assertEqual(worker.dispatch(plan)['waiting'][0]['reason'], 'host_memory_mib_headroom')
        job = self.calibrate_host()
        with mock.patch.object(worker, 'snapshot', return_value=dict(sample(), host_memory_mib=700)):
            planned = worker.dispatch(plan)['ready'][0]['host_memory']
        queued = self.submit(request)['host_memory']
        self.assertEqual((planned['estimate_mib'], queued['estimate_mib'], queued['limit_mib']), (512, 512, 1024))
        self.assertGreaterEqual(queued['basis_peak_mib'], 64)
        unrelated = dict(request, job_id='unrelated', host_memory_estimate={'workload_key': 'b' * 64})
        self.assertEqual(self.submit(unrelated)['host_memory']['estimate_mib'], 1024)
        wrong_progress = job / 'attempts/attempt-0001/disk-response.json'
        response = worker._read(wrong_progress)
        worker._write(wrong_progress, dict(response, report_id='0' * 64))
        self.assertEqual(self.submit(dict(request, job_id='after-tamper'))['host_memory']['estimate_mib'], 1024)

    def test_host_estimate_admits_within_headroom_and_keeps_the_native_hard_lease(self):
        self.queue()
        self.calibrate_host(cap=8192, sampled_pss=3200)
        job = self.request(job_id='planned', host_memory_mib=8192, max_runtime_seconds=None,
                           host_memory_estimate={'workload_key': 'a' * 64}, resume={'enabled': True})
        plan = dict(action='plan', root=str(self.root), queue_id='queue', jobs=[dict(job=job, depends_on=[])])
        base = self.root / '.gpubackfill'
        with mock.patch.object(worker, 'snapshot', return_value=dict(sample(), host_memory_mib=6144)):
            self.assertEqual(worker.dispatch(plan)['ready'][0]['host_memory']['estimate_mib'], 4096)
            self.assertEqual(self.submit(job)['host_memory']['estimate_mib'], 4096)
            single_try = dict(job, job_id='single-try', resume=dict(job['resume'], max_restarts=0))
            view = worker.dispatch(dict(plan, jobs=[dict(job=single_try, depends_on=[])]))
            self.assertEqual(view['waiting'][0]['reason'], 'host_memory_mib_headroom')
            self.assertEqual(self.submit(single_try)['host_memory']['estimate_mib'], 8192)
            saved, request_id = worker._job_request(base / 'jobs/planned', 'planned')
            self.assertIsNone(worker.acquire(self.root, saved, 'attempt-0001'))
            allocation = dict(saved, host_admission_mib=4096, host_request_id=request_id)
            reservation = worker.acquire(self.root, allocation, 'attempt-0001')
            self.assertIsNotNone(reservation)
            self.addCleanup(reservation.close)
            self.assertEqual(worker._read(reservation.path)['host_memory_mib'], 8192)
            self.assertIsNone(worker._pressure(self.root, allocation, reservation))
            active = worker._active(base)
            self.assertEqual(reservation.host_sample['remaining_reserved_mib'], 4096)
            observed = dict(sample(), host_memory_mib=6144, host_resident_mib={active[0]['reservation_id']: 5000})
            with mock.patch.object(worker, '_sample_for_admission', return_value=observed):
                budget = worker._host_reservations(*worker._admission_inputs(self.root, base))
            self.assertEqual((budget['resident_credit_mib'], budget['remaining_reserved_mib']), (4096, 0))
            reservation.path.with_suffix('.host-budget').unlink()
            self.assertEqual(worker._pressure(self.root, allocation, reservation), 'host_memory_mib_headroom')

    def test_host_estimate_fallback_requires_controlled_exit_and_survives_recovery(self):
        self.queue()
        self.calibrate_host()
        code = '''
import os, sys, time
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
cp = Checkpoint.from_environment()
if cp.resume:
    assert cp.load_bytes() == (b'progress', {'step': 2})
    time.sleep(0.6)
    assert not cp.stopping
    sys.exit(0)
if sys.argv[1] == 'no-retry':
    time.sleep(0.6)
    assert not cp.stopping
    sys.exit(0)
deadline = time.monotonic() + 12
while not cp.stopping and time.monotonic() < deadline:
    time.sleep(0.02)
if not cp.stopping:
    sys.exit(8)
if sys.argv[1] == 'missing':
    sys.exit(75)
if sys.argv[1] == 'hard':
    time.sleep(0.4)
cp.exit_if_requested(lambda: cp.save_bytes(b'progress', {'step': 2}))
'''
        base = self.root / '.gpubackfill'
        inspect = worker._pressure
        for mode in ('verified', 'last-attempt', 'missing', 'hard', 'no-retry'):
            with self.subTest(mode=mode):
                job = base / 'jobs' / mode
                payload = self.request(job_id=mode, command=[sys.executable, '-c', code, mode], host_memory_mib=1024,
                                       host_memory_estimate={'workload_key': 'a' * 64}, max_runtime_seconds=None,
                                       resume={'enabled': True, 'max_restarts': int(mode != 'no-retry'), 'grace_seconds': 5})
                self.assertEqual(self.submit(payload)['host_memory']['estimate_mib'], 1024 if mode == 'no-retry' else 512)
                attempt = job / 'attempts/attempt-0001'

                def pss(_pid):
                    if mode == 'last-attempt' and not (job / 'attempts/attempt-0002').exists():
                        return 128
                    return 1200 if mode == 'hard' and (attempt / 'STOP').exists() else 768

                def pressure(root, request, reservation):
                    reason = inspect(root, request, reservation)
                    if mode == 'last-attempt' and reservation.record['pgid'] and reservation.record['attempt'] == attempt.name:
                        return reason or 'host_memory_critical'
                    return reason

                if mode in ('verified', 'last-attempt'):
                    real_sleep = time.sleep

                    def park_after_settlement(seconds):
                        if worker._read(job / 'status.json')['status'] == 'waiting_resume':
                            os._exit(0)
                        real_sleep(seconds)

                    pid = os.fork()
                    if pid == 0:
                        try:
                            with mock.patch.object(worker.time, 'sleep', side_effect=park_after_settlement), \
                                    mock.patch.object(worker, '_pressure', side_effect=pressure), \
                                    mock.patch.object(worker, '_host_usage_mib', side_effect=pss):
                                worker.run_job(self.root, mode, poll_interval=.02)
                        finally:
                            os._exit(1)
                    self.assertEqual(os.waitpid(pid, 0)[1], 0)
                    prior = worker._read(job / 'status.json')
                    self.assertEqual(prior['host_memory']['estimate_mib'], 1024)
                    receipt = (attempt / 'receipt.json').read_bytes()
                    control = dict(action='recover', root=str(self.root), job_id=mode, attempt=1,
                                   request_id=prior['request_id'], recovery_confirmed=True)
                    with mock.patch.object(worker.subprocess, 'Popen') as launch:
                        self.assertEqual(worker.dispatch(control)['next_attempt'], 2)
                        launch.assert_called_once()
                    with mock.patch.object(worker, '_host_usage_mib', side_effect=pss):
                        worker.run_job(self.root, mode, poll_interval=.02, recovery_attempt=1)
                    state = worker._read(job / 'status.json')
                    self.assertEqual((state['status'], state['attempt'], state['request_id']),
                                     ('completed', 2, prior['request_id']))
                    self.assertEqual(state['host_memory']['source'],
                                     'hard_cap_after_overrun' if mode == 'verified' else 'hard_cap_without_retry')
                    self.assertEqual(state['last_host_sample']['estimate_mib'], 1024)
                    self.assertEqual((attempt / 'receipt.json').read_bytes(), receipt)
                else:
                    with mock.patch.object(worker, '_host_usage_mib', side_effect=pss):
                        worker.run_job(self.root, mode, poll_interval=.02)
                    state = worker._read(job / 'status.json')
                    expected = {'missing': ('needs_verification', 'checkpoint_stop_unverified'),
                                'hard': ('failed', 'host_memory_budget_exceeded'),
                                'no-retry': ('completed', None)}
                    self.assertEqual((state['status'], state['reason']), expected[mode])
                    if mode == 'no-retry':
                        self.assertFalse((attempt / 'STOP').exists())
                    self.assertFalse((job / 'attempts/attempt-0002').exists())

    def test_host_memory_budget_uses_the_live_process_group(self):
        queue = self.queue()['queue']
        request = worker.validate_job(self.request(host_memory_mib=8,
                                      resume={'stop_protocol': 'checkpoint_exit_75'}), self.root, queue)
        reservation = worker.acquire(self.root, request, 'attempt-0001')
        self.addCleanup(reservation.close)
        code = "import sys; data=b'x' * (32 * 1024 * 1024); print('ready', flush=True); sys.stdin.read()"
        with subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              start_new_session=True) as target:
            try:
                self.assertEqual(target.stdout.readline(), b'ready\n')
                reservation.set_process(target.pid)
                self.assertEqual(worker._pressure(self.root, request, reservation), 'host_memory_budget_exceeded')
            finally:
                target.stdin.close()

    def test_host_critical_sigterm_keeps_the_previous_checkpoint_for_review(self):
        self.queue()
        code = '''
import os, sys, time
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
cp = Checkpoint.from_environment()
if cp.resume:
    while True:
        time.sleep(.01)
while not cp.stopping:
    time.sleep(.01)
cp.exit_if_requested(lambda: cp.save_bytes(b'round', {'step': 1}))
'''
        self.submit(self.request(command=[sys.executable, '-c', code], max_runtime_seconds=None,
                                 resume={'stop_protocol': 'checkpoint_exit_75', 'max_restarts': 2, 'grace_seconds': 5}))

        def critical_after_start(_root, _job, reservation):
            if reservation.record['pgid'] is not None:
                return 'host_memory_critical'

        with mock.patch.object(worker, '_pressure', side_effect=critical_after_start):
            worker.run_job(self.root, 'job', poll_interval=.02)
        job = self.root / '.gpubackfill/jobs/job'
        state = worker._read(job / 'status.json')
        self.assertEqual((state['status'], state['reason'], state['attempt']),
                         ('needs_verification', 'checkpoint_stop_unverified', 2))
        self.assertEqual((state['last_attempt']['reason'], state['last_attempt']['returncode']),
                         ('host_memory_critical', -signal.SIGTERM))
        self.assertEqual(checkpoint.validate_checkpoint(job / 'checkpoints', 'job', state['request_id'])['attempt'],
                         'attempt-0001')
        self.assertFalse((job / 'attempts/attempt-0003').exists())
        with self.assertRaisesRegex(ValueError, 'eligible for settled resource recovery'):
            worker.dispatch(dict(action='recover', root=str(self.root), job_id='job', request_id=state['request_id'],
                                 attempt=2, recovery_confirmed=True))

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

    def test_expired_never_started_submission_recovers_as_attempt_one(self):
        self.queue()
        monotonic = time.monotonic
        with mock.patch.object(worker.time, 'monotonic', return_value=10):
            self.submit(self.request(resume={'enabled': False}, max_runtime_seconds=None))
        base = self.root / '.gpubackfill'
        job = base / 'jobs/job'
        original = (job / 'request.json').read_bytes()
        control = dict(action='recover', root=str(self.root), job_id='job', attempt=0,
                       request_id=worker._read(job / 'identity.json')['request_id'], recovery_confirmed=True)
        with mock.patch.object(worker, '_boot_id', return_value='different-boot'):
            with self.assertRaisesRegex(ValueError, 'current boot'):
                worker.dispatch(control)
        with mock.patch.object(worker.time, 'monotonic', side_effect=lambda: monotonic() + 200):
            status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))['jobs'][0]
            self.assertEqual((status['status'], status['recorded_status'], status['attempt']),
                             ('needs_verification', 'launching', 0))
            with mock.patch.object(worker.subprocess, 'Popen') as launch:
                accepted = worker.dispatch(control)
                launch.assert_called_once()
            self.assertEqual((accepted['attempt'], accepted['next_attempt']), (0, 1))
            worker.run_job(self.root, 'job', poll_interval=.02, recovery_attempt=0)
        final = worker._read(job / 'status.json')
        self.assertEqual((final['status'], final['attempt']), ('completed', 1))
        self.assertEqual((job / 'request.json').read_bytes(), original)
        with mock.patch.object(worker.subprocess, 'Popen') as launch:
            self.assertTrue(worker.dispatch(control)['duplicate'])
            launch.assert_not_called()

    def park_settled_job(self):
        self.queue([gpu(total=24000.0)])
        code = '''
import os, sys, time
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
cp = Checkpoint.from_environment()
if cp.resume:
    assert cp.load_bytes() == (b'round', {'step': 1})
    sys.exit(0)
while not cp.stopping:
    time.sleep(.01)
cp.exit_if_requested(lambda: cp.save_bytes(b'round', {'step': 1}))
'''
        self.submit(self.request(command=[sys.executable, '-c', code], max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': 1, 'grace_seconds': 10}))
        job = self.root / '.gpubackfill/jobs/job'
        sleep = time.sleep

        def stop_then_wait(_root, _request, reservation):
            if reservation.record['pgid'] is not None:
                return 'host_memory_mib_headroom'

        def exit_after_wait(seconds):
            if worker._read(job / 'status.json')['status'] == 'waiting_resume':
                status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))['jobs'][0]
                self.assertEqual((status['status'], status['last_attempt']['returncode']), ('waiting_resume', 75))
                os._exit(0)
            sleep(seconds)

        pid = os.fork()
        if pid == 0:
            try:
                with mock.patch.object(worker, '_pressure', side_effect=stop_then_wait), \
                        mock.patch.object(worker.time, 'sleep', side_effect=exit_after_wait):
                    worker.run_job(self.root, 'job', poll_interval=.02)
            finally:
                os._exit(1)
        self.assertEqual(os.waitpid(pid, 0)[1], 0)
        return job

    def test_waiting_resume_with_settled_stop_preserves_the_next_attempt(self):
        job = self.park_settled_job()
        original = worker._read(job / 'status.json')
        receipt_path = job / 'attempts/attempt-0001/receipt.json'
        receipt = receipt_path.read_bytes()
        control = dict(action='recover', root=str(self.root), job_id='job', attempt=1,
                       request_id=original['request_id'], recovery_confirmed=True)
        with mock.patch.object(worker.subprocess, 'Popen') as launch:
            accepted = worker.dispatch(control)
            launch.assert_called_once()
        self.assertEqual(accepted['next_attempt'], 2)
        worker.run_job(self.root, 'job', poll_interval=.02, recovery_attempt=1)
        final = worker._read(job / 'status.json')
        self.assertEqual((final['status'], final['attempt'], final['request_id']), ('completed', 2, original['request_id']))
        self.assertEqual(receipt_path.read_bytes(), receipt)

    def test_upgrade_rechecks_admission_after_an_exclusive_writer_releases(self):
        self.queue()
        self.submit()
        base = self.root / '.gpubackfill'
        base.chmod(0o700)
        job = base / 'jobs/job'
        status = worker._read(job / 'status.json')
        worker._write(job / 'STARTED', {'pid': 99999999}, exclusive=True)
        worker._write(job / 'status.json', dict(status, status='waiting', worker_pid=99999999))
        release = base / 'releases' / ('c' * 64)
        release.mkdir(parents=True)
        (release / 'worker.py').write_text('# detached worker fixture\n')
        inspect = worker._inspection_active

        with worker._lock(base / 'locks/admission.lock') as writer:
            def sample_after_writer(*args, **kwargs):
                try:
                    return inspect(*args, **kwargs)
                except worker._InspectionPending:
                    writer.close()
                    raise

            with mock.patch.object(worker, '_inspection_active', side_effect=sample_after_writer) as inspect_again, \
                    mock.patch.object(worker.subprocess, 'Popen') as launch:
                worker.resume_interrupted(self.root, release)
                self.assertEqual(inspect_again.call_count, 2)
                launch.assert_called_once()

    def test_next_status_upgrades_and_continues_verified_previous_progress_once(self):
        import bootstrap

        base = self.root / '.gpubackfill'
        files = {name: (SOURCE / name).read_bytes().decode('utf-8') for name in bootstrap.FILES}
        previous_source = os.environ.get('UXUCODE_GPU_BACKFILL_BASELINE')
        earlier = ({name: (Path(previous_source) / name).read_text(encoding='utf-8') for name in bootstrap.FILES}
                   if previous_source else {**files, 'worker.py': files['worker.py'] + '\n# Previous release\n'})
        previous = bootstrap.identity(earlier)
        current = bootstrap.identity(files)
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        smi = bin_dir / 'nvidia-smi'
        smi.write_text('#!/bin/sh\ncase "$1" in\n'
                       '--query-gpu=*) echo "0, GPU-a, NVIDIA RTX 4090, 24000, 20000, 0";;\n'
                       '--query-compute-apps=*) :;;\nesac\n')
        smi.chmod(0o700)
        env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ['PATH'])

        def rpc(action, bundle=files):
            envelope = dict(request=dict(action=action, root=str(self.root)), files=bundle,
                            release_id=bootstrap.identity(bundle))
            output = subprocess.run([sys.executable, '-I', '-B', str(SOURCE / 'bootstrap.py')],
                                    input=json.dumps(envelope), text=True, capture_output=True, check=True,
                                    env=env, timeout=20)
            answer = json.loads(output.stdout)
            self.assertNotIn('error', answer, answer)
            return answer

        self.assertEqual(rpc('prepare', earlier)['release_id'], previous)
        job = self.park_settled_job()
        status = worker._read(job / 'status.json')
        worker._write(job / 'status.json', dict(status, worker_release_id=previous))
        receipt_path = job / 'attempts/attempt-0001/receipt.json'
        receipt = receipt_path.read_bytes()
        request = (job / 'request.json').read_bytes()
        self.submit(self.request(job_id='unknown'))
        unknown = base / 'jobs/unknown'
        unknown_state = worker._read(unknown / 'status.json')
        worker._write(unknown / 'status.json', dict(unknown_state, status='waiting_resume', attempt=1,
                                                   worker_release_id=previous))
        self.submit(self.request(job_id='unstarted'))
        unstarted = base / 'jobs/unstarted'
        queued = worker._read(unstarted / 'status.json')
        worker._write(unstarted / 'STARTED', dict(pid=99999999), exclusive=True)
        worker._write(unstarted / 'status.json', dict(queued, status='waiting', worker_pid=99999999,
                                                     worker_release_id=previous, runtime_seconds=0))

        # The release can switch while another worker still owns this job.
        with worker._lock(job / 'task.lock', existing=True):
            view = rpc('status')
            self.assertEqual(view['active_release_id'], current)
            self.assertEqual(worker._read(base / 'current.json')['release_id'], current)
            self.assertFalse((job / 'attempts/attempt-0001/recovery.json').exists())

        rpc('status')
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            updated = worker._read(job / 'status.json')
            queued_result = worker._read(unstarted / 'status.json')
            if updated['status'] == 'completed' and queued_result['status'] == 'completed':
                break
            time.sleep(.05)
        else:
            worker.dispatch(dict(action='cancel', root=str(self.root), job_id='job'))
            self.fail('verified continuation did not finish: ' + repr((updated, queued_result)))
        self.assertEqual((updated['attempt'], updated['worker_release_id'], updated['request_id']),
                         (2, current, status['request_id']))
        self.assertEqual((queued_result['attempt'], queued_result['worker_release_id'], queued_result['request_id']),
                         (1, current, queued['request_id']))
        self.assertEqual(receipt_path.read_bytes(), receipt)
        self.assertEqual((job / 'request.json').read_bytes(), request)
        mark = job / 'attempts/attempt-0001/recovery.json'
        approval = mark.read_bytes()
        self.assertEqual(json.loads(approval)['authorization'], 'upgrade')
        rpc('status')
        self.assertEqual(mark.read_bytes(), approval)
        self.assertFalse((job / 'attempts/attempt-0003').exists())
        self.assertFalse((unstarted / 'attempts/attempt-0002').exists())
        self.assertFalse((unknown / 'attempts').exists())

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
        code = '''
import os, sys, time
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
cp = Checkpoint.from_environment()
if cp.resume:
    assert cp.load_bytes() == (b'complete', {'step': 1})
    cp.save_bytes(b'complete', {'step': 2})
    sys.exit(0)
while not cp.stopping:
    time.sleep(.01)
if len(sys.argv) > 1:
    sys.exit(2)
cp.exit_if_requested(lambda: cp.save_bytes(b'complete', {'step': 1}))
'''

        def inspect(_root, _request, reservation):
            if reservation.record['pgid'] is not None and reservation.record['attempt'] == 'attempt-0001':
                return 'host_memory_mib_headroom'

        self.submit(self.request(command=[sys.executable, '-c', code], max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': 1, 'grace_seconds': 10}))
        with mock.patch.object(worker, '_pressure', side_effect=inspect):
            worker.run_job(self.root, 'job', poll_interval=.02)
        status = worker.dispatch(dict(action='status', root=str(self.root), job_id='job'))['jobs'][0]
        self.assertEqual((status['status'], status['attempt']), ('completed', 2))
        self.submit(self.request(job_id='error', command=[sys.executable, '-c', code, 'fail'],
                                 max_runtime_seconds=None, resume={'enabled': True, 'max_restarts': 2}))
        with mock.patch.object(worker, '_pressure', side_effect=inspect):
            worker.run_job(self.root, 'error', poll_interval=.02)
        status = worker.dispatch(dict(action='status', root=str(self.root), job_id='error'))['jobs'][0]
        self.assertEqual((status['status'], status['attempt']), ('failed', 1))

    def test_adaptive_peak_growth_waits_then_resumes_and_informs_matching_jobs(self):
        self.queue()
        signature = 'a' * 64
        script = """
import os, sys, time
from pathlib import Path
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
cp = Checkpoint.from_environment()
for _ in range(400):
    cp.exit_if_requested(lambda: cp.save_bytes(b'complete', {'step': 1}))
    if cp.resume and Path('measured').is_file():
        assert cp.load_bytes() == (b'complete', {'step': 1})
        cp.save_bytes(b'done', {'step': 2})
        sys.exit(0)
    time.sleep(.01)
sys.exit(2)
"""
        result = self.submit(self.request(command=[sys.executable, '-c', script], memory_mib=4096,
                             resume={'enabled': True, 'max_restarts': 1}, max_runtime_seconds=None,
                             memory_estimate={'workload_key': signature, 'observed_peak_mib': 1000}))
        self.assertEqual(result['gpu_memory']['estimate_mib'], 1280)
        pressure, acquire = worker._pressure, worker.acquire
        job = self.root / '.gpubackfill/jobs/job'
        budgets, waiting = {}, []

        def inspect(root, request, reservation):
            pid = reservation.record['pgid']
            attempt = reservation.record['attempt']
            budgets[attempt] = reservation.record['gpus'][0]['memory_mib']
            if pid is None:
                return pressure(root, request, reservation)
            card = dict(gpu(), processes=[dict(pid=pid, used_mib=1800)])
            with mock.patch.object(worker, 'snapshot', return_value=sample([card])):
                reason = pressure(root, request, reservation)
            if attempt == 'attempt-0002':
                (self.root / 'measured').touch()
            return reason

        def admission(root, request, attempt, *args, **kwargs):
            if attempt == 'attempt-0002' and len(waiting) < 2:
                waiting.append(worker._read(job / 'status.json')['status'])
                if len(waiting) == 1:
                    with mock.patch.object(worker, 'snapshot', return_value=sample([gpu(free=3000)])):
                        self.assertIsNone(acquire(root, request, attempt, *args, **kwargs))
                    return None
            return acquire(root, request, attempt, *args, **kwargs)

        with mock.patch.object(worker, '_pressure', side_effect=inspect), mock.patch.object(worker, 'acquire', side_effect=admission):
            worker.run_job(self.root, 'job', poll_interval=.02)
        state = worker._read(job / 'status.json')
        self.assertEqual((state['status'], state['attempt']), ('completed', 2))
        self.assertEqual(waiting, ['waiting_resume', 'waiting_resume'])
        self.assertEqual(budgets, {'attempt-0001': 1280, 'attempt-0002': 2304})
        self.assertEqual(worker._read(job / 'request.json')['memory_mib'], 4096)
        manifest = checkpoint.validate_checkpoint(job / 'checkpoints', 'job', state['request_id'])
        self.assertEqual((manifest['attempt'], manifest['progress']['step']), ('attempt-0002', 2))
        self.assertEqual(worker._read(job / 'attempts/attempt-0001/receipt.json')['reason'], worker.ESTIMATE_STOP)
        self.assertEqual(state['gpu_memory']['observed_peak_mib'], 1800)
        original = worker._read(job / 'request.json')
        self.assertEqual(worker._historical_gpu_peak(worker._base(self.root),
                                                    dict(original, inventory_id='f' * 64)), 0)
        for label, profile, expected in [('same', signature, 2304), ('different', 'b' * 64, 4096)]:
            later = self.submit(self.request(job_id=label, memory_mib=4096, resume={'enabled': True},
                                memory_estimate={'workload_key': profile}))
            self.assertEqual(later['gpu_memory']['estimate_mib'], expected)
        with self.assertRaisesRegex(ValueError, 'observed GPU memory peak exceeds'):
            self.submit(self.request(job_id='capped', memory_mib=1600, resume={'enabled': True},
                                     memory_estimate={'workload_key': signature}))

    def test_adaptive_growth_requires_this_attempt_checkpoint_and_respects_hard_cap(self):
        self.queue()
        script = """
import os, sys, time
from pathlib import Path
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
if os.environ['GPU_BACKFILL_ATTEMPT'] != 'attempt-0001':
    sys.exit(0)
stop = Path(os.environ['GPU_BACKFILL_STOP_FILE'])
for _ in range(400):
    if stop.exists():
        if sys.argv[1] == 'over-cap-during-save':
            end = time.monotonic() + 3
            while time.monotonic() < end and not Path('cap-sampled').exists():
                time.sleep(.01)
        if sys.argv[1] != 'missing':
            Checkpoint.from_environment().save_bytes(b'complete', {'step': 1})
        sys.exit(75)
    time.sleep(.01)
sys.exit(2)
"""
        pressure = worker._pressure
        spawn = subprocess.Popen
        monotonic = time.monotonic
        for job_id, peak, restarts, reason in [('missing', 1800, 2, worker.ESTIMATE_STOP),
                                               ('over-cap', 3200, 2, 'GPU_memory_budget_exceeded'),
                                               ('over-cap-during-save', 1800, 2, 'GPU_memory_budget_exceeded'),
                                               ('retries-exhausted', 1800, 0, worker.ESTIMATE_STOP),
                                               ('runtime-exhausted', 1800, 2, worker.ESTIMATE_STOP)]:
            with self.subTest(job=job_id):
                limit = 30 if job_id == 'runtime-exhausted' else None
                grace = 10
                self.submit(self.request(job_id=job_id, command=[sys.executable, '-c', script, job_id],
                                         memory_mib=3072, max_runtime_seconds=limit,
                                         resume={'enabled': True, 'max_restarts': restarts, 'grace_seconds': grace},
                                         memory_estimate={'workload_key': 'a' * 64, 'observed_peak_mib': 1000}))
                job = self.root / '.gpubackfill/jobs' / job_id
                attempt = job / 'attempts/attempt-0001'
                targets = []

                def launch(*args, **kwargs):
                    child = spawn(*args, **kwargs)
                    targets.append(child)
                    return child

                def settled_clock():
                    settled = limit is not None and targets and targets[0].returncode is not None
                    return monotonic() + (limit - grace - 4 if settled else 0)

                def inspect(root, request, reservation):
                    pid = reservation.record['pgid']
                    if pid is None:
                        return pressure(root, request, reservation)
                    during_save = job_id == 'over-cap-during-save' and (attempt / 'STOP').is_file()
                    card = dict(gpu(), processes=[dict(pid=pid, used_mib=3200 if during_save else peak)])
                    with mock.patch.object(worker, 'snapshot', return_value=sample([card])):
                        result = pressure(root, request, reservation)
                    if during_save:
                        (root / 'cap-sampled').touch()
                    return result

                with mock.patch.object(worker, '_pressure', side_effect=inspect), \
                        mock.patch.object(worker.subprocess, 'Popen', side_effect=launch), \
                        mock.patch.object(worker.time, 'monotonic', side_effect=settled_clock):
                    worker.run_job(self.root, job_id, poll_interval=.02)
                state = worker._read(job / 'status.json')
                expected = ('needs_verification', 'checkpoint_stop_unverified') if job_id == 'missing' else ('failed', reason)
                self.assertEqual((state['status'], state['reason'], state['attempt']), (*expected, 1))
                self.assertFalse((job / 'attempts/attempt-0002').exists())
                self.assertEqual((job / 'checkpoints/latest.json').is_file(), job_id != 'missing')
                self.assertEqual(worker._read(attempt / 'STOP')['reason'], reason)
                receipt = worker._read(attempt / 'receipt.json')
                self.assertEqual((receipt['reason'], receipt['returncode']), (reason, 75))

    def test_adaptive_estimation_rejects_mixed_hardware_or_an_uncapped_observation(self):
        normal = self.queue()['queue']
        estimate = {'workload_key': 'b' * 64, 'observed_peak_mib': 2100}
        with self.assertRaisesRegex(ValueError, 'authorized cap'):
            worker.validate_job(self.request(resume={'enabled': True}, memory_estimate=estimate), self.root, normal)
        with self.assertRaisesRegex(ValueError, 'checkpoint job'):
            worker.validate_job(self.request(memory_estimate=estimate), self.root, normal)
        worker.snapshot.return_value = sample([gpu(), gpu('GPU-b', model='NVIDIA A100')])
        mixed = dict(normal, inventory_id=worker._inventory(worker.snapshot.return_value['gpus']),
                     gpu_uuids=['GPU-a', 'GPU-b'])
        with self.assertRaisesRegex(ValueError, 'homogeneous'):
            worker.validate_job(self.request(resume={'enabled': True}, memory_estimate=estimate), self.root, mixed)

    def test_adaptive_cold_trial_supplies_a_peak_after_an_uninterrupted_exit(self):
        self.queue()
        estimate = {'workload_key': 'c' * 64}
        script = """
import os, sys, time
from pathlib import Path
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
stop = Path(os.environ['GPU_BACKFILL_STOP_FILE'])
measured = Path('trial-measured')
end = time.monotonic() + 10
while time.monotonic() < end:
    if stop.exists():
        sys.exit(0)
    if measured.exists():
        Checkpoint.from_environment().save_bytes(b'complete', {'step': 1})
        sys.exit(0)
    time.sleep(.01)
sys.exit(1)
"""
        pressure = worker._pressure
        for label, peak in [('interrupted', 1600), ('trial', 1000)]:
            submitted = self.submit(self.request(job_id=label, command=[sys.executable, '-c', script],
                                    memory_mib=4096, max_runtime_seconds=60,
                                    resume={'enabled': True, 'max_restarts': 0, 'grace_seconds': 10},
                                    memory_estimate=estimate))
            self.assertEqual((submitted['gpu_memory']['estimate_mib'], submitted['gpu_memory']['source']),
                             (4096, 'authorized_cap'))

            def inspect(root, request, reservation):
                pid = reservation.record['pgid']
                if pid is None:
                    return pressure(root, request, reservation)
                card = dict(gpu(), processes=[dict(pid=pid, used_mib=peak)])
                telemetry = sample([card])
                if label == 'interrupted':
                    telemetry['host_memory_mib'] = 0
                with mock.patch.object(worker, 'snapshot', return_value=telemetry):
                    reason = pressure(root, request, reservation)
                if label == 'trial':
                    (root / 'trial-measured').touch()
                return reason

            with mock.patch.object(worker, '_pressure', side_effect=inspect):
                worker.run_job(self.root, label, poll_interval=.02)
            result = worker.dispatch(dict(action='status', root=str(self.root), job_id=label))['jobs'][0]
            self.assertEqual((result['status'], result['gpu_memory']['observed_peak_mib']), ('completed', peak))
            expected_reason = 'host_memory_critical' if label == 'interrupted' else None
            self.assertEqual(result['last_attempt']['reason'], expected_reason)

        observed = result['gpu_memory']['observed_peak_mib']
        recorded = self.submit(self.request(job_id='formal', memory_mib=4096, resume={'enabled': True},
                               memory_estimate=dict(estimate, observed_peak_mib=observed)))
        reused = self.submit(self.request(job_id='matching', memory_mib=4096, resume={'enabled': True},
                             memory_estimate=estimate))
        self.assertEqual(recorded['gpu_memory']['estimate_mib'], 1280)
        self.assertEqual((reused['gpu_memory']['basis_peak_mib'], reused['gpu_memory']['source']),
                         (observed, 'matching_completed_jobs'))

    def test_adaptive_unverified_target_exit_does_not_restart(self):
        self.queue()
        script = """
import os, signal, sys
sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint
cp = Checkpoint.from_environment()
if not cp.resume:
    cp.save_bytes(b'complete', {'step': 1})
    os.kill(os.getpid(), signal.SIGKILL)
"""
        self.submit(self.request(command=[sys.executable, '-c', script], memory_mib=4096, max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': 1},
                                 memory_estimate={'workload_key': 'c' * 64}))
        worker.run_job(self.root, 'job', poll_interval=.02)
        job = self.root / '.gpubackfill/jobs/job'
        state = worker._read(job / 'status.json')
        self.assertEqual((state['status'], state['reason'], state['attempt'], state.get('returncode')),
                         ('needs_verification', 'checkpoint_stop_unverified', 1, -signal.SIGKILL))
        self.assertFalse((job / 'attempts/attempt-0002').exists())
        self.assertIsNotNone(checkpoint.validate_checkpoint(job / 'checkpoints', 'job', state['request_id']))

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
                                 resume={'enabled': True, 'max_restarts': 1, 'grace_seconds': 10}))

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
                                 resume={'enabled': True, 'max_restarts': 0, 'grace_seconds': 10}))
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

    def settle_pressure(self, *, exceeded=False, max_restarts=0, inspection_stop=False, adaptive=False):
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
        estimate = {'memory_estimate': {'workload_key': 'a' * 64, 'observed_peak_mib': 1000}} if adaptive else {}
        self.submit(self.request(command=[sys.executable, '-c', script], max_runtime_seconds=None,
                                 resume={'enabled': True, 'max_restarts': max_restarts, 'grace_seconds': 3}, **estimate))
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
                               and value['reason'] == 'GPU_memory_headroom')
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

        job, state = self.settle_pressure(inspection_stop=True, adaptive=True)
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

        status_path = job / 'status.json'
        worker._write(status_path, dict(state, gpu_memory=dict(state['gpu_memory'], estimate_mib=1)))
        denied = rpc(control)
        self.assertIn('invalid adaptive GPU memory state', denied.get('error', ''), denied)
        self.assertEqual(current.read_bytes(), before)
        self.assertFalse((job / 'attempts/attempt-0001/recovery.json').exists())
        worker._write(status_path, state)

        worker.dispatch(dict(action='queue_control', root=str(self.root), queue_id='queue', paused=True))
        accepted = rpc(control)
        self.assertNotIn('error', accepted, accepted)
        self.assertFalse(accepted['duplicate'])
        try:
            running = wait_status('waiting_resume')
            release_id = bootstrap.identity(files)
            self.assertEqual(worker._read(current)['release_id'], release_id)
            self.assertEqual(running['worker_release_id'], release_id)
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
