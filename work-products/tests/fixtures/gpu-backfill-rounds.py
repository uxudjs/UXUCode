"""Synthetic whole-round workload for the GPUBackfill quickstart."""

import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, os.environ['GPU_BACKFILL_HELPER_DIR'])
from checkpoint import Checkpoint


output = Path(sys.argv[1])
rounds = int(sys.argv[2])
seconds_per_part = float(sys.argv[3])
checkpoint = Checkpoint.from_environment()
stored = checkpoint.load_bytes() if checkpoint.resume else None
completed = json.loads(stored[0])['completed'] if stored else 0


def save_round():
    checkpoint.save_bytes(json.dumps({'completed': completed}).encode(), {'step': completed})


with (output / 'work.jsonl').open('a', encoding='utf-8') as ledger:
    for round_number in range(completed + 1, rounds + 1):
        for part in range(1, 5):
            checkpoint.exit_if_requested(save_round)
            time.sleep(seconds_per_part)
            ledger.write(json.dumps({'attempt': checkpoint.attempt, 'round': round_number, 'part': part}) + '\n')
            ledger.flush()
            os.fsync(ledger.fileno())
            checkpoint.exit_if_requested(save_round)
        completed = round_number
        save_round()

checkpoint.exit_if_requested(save_round)
with (output / 'result.json').open('x', encoding='utf-8') as result:
    json.dump({'completed': completed}, result)
    result.flush()
    os.fsync(result.fileno())
