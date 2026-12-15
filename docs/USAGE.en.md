# UXUCode Usage Guide

[Back to README](../README.md)

## 1. Positioning and Use Cases

UXUCode gives Claude Code and Codex the same software-engineering workflow, connecting requirement clarification, planning, implementation, debugging, testing, review, simplification, and release gates into a verifiable process. The hosts use different command prefixes, but each task has the same meaning and outcome.

UXUCode is useful when:

- a new feature, cross-module change, or acceptance criteria still need definition;
- the request is clear and needs a dependency-ordered implementation plan;
- an observed failure must be reproduced before it is fixed;
- quality, security, compatibility, and rollback readiness need review before merge or release;
- verified behavior should be kept while complexity is safely reduced.

If you also use OpenClaw, you can apply UXUCode's execution and output policies to a selected workspace. Install it separately from the Claude Code and Codex plugins.

## 2. Quick Start

1. Choose and install a host in section 3.
2. Run the shortest verification command in section 4.
3. In Claude Code or Codex, describe the task and its limits. Use a command from section 5 when you want a specific workflow.

At session start, UXUCode tells the model to handle simple requests directly and otherwise select the skill that fits the current request. Ordinary messages add no routing prompt or classifier call. Choosing a workflow grants no permission to act.

- “Review this change only” calls for findings and leaves the files untouched.
- “Fix this bug and add a test” calls for reproduction, a minimal fix and verification.
- “Design the smallest experiment to test this hypothesis. Hold off on running it” calls for a baseline, controls and a rejection criterion. Execution requires separate authorization.

Claude Code uses `/uxu-code:<command>` and Codex uses `@<command>`. For example:

```text
/uxu-code:plan
@plan
```

Except for `mode` and `clean`, put a public command entry and any optional inline arguments on the first line; every following line is the same command's task body. Routing preserves line breaks inside the task body and removes only meaningless leading and trailing whitespace.

Claude Code example:

```text
/uxu-code:audit inspect gates
Focus on state lifecycle,
and do not modify files.
```

Codex example:

```text
@audit inspect gates
Focus on state lifecycle,
and do not modify files.
```

`mode` remains strictly single-line and must contain exactly one `auto|standard|lite|full|ultra|off` argument. `clean` also remains strictly single-line: no argument is a zero-write preview, while exact `apply` executes only after review; neither command accepts a multiline task body.

`ship` only returns a merge or release-readiness decision. It does not commit, push, or deploy by itself.

## 3. Install by Host

In a system terminal, clone the repository and enter it:

```bash
git clone https://github.com/uxudjs/UXUCode.git
cd UXUCode
```

### 3.1 Claude Code

In a system terminal, from the UXUCode repository root, run:

```bash
claude
```

After entering the Claude Code session, run:

```text
/plugin marketplace add ./Claude
/plugin install uxu-code@uxu-code-claude
/reload-plugins
```

The local Marketplace entry references the cloned directory, so keep that directory available.

### 3.2 Codex CLI

In a system terminal, from the UXUCode repository root, run:

```text
codex plugin marketplace add ./Codex
codex plugin add uxu-code@uxu-code-codex
```

Restart Codex after installation. The local Marketplace entry references the cloned directory, so keep that directory available.

### 3.3 OpenClaw

In a system terminal, from the UXUCode repository root, replace the quoted placeholder with the absolute path to the target workspace, then preview and install:

```text
node OpenClaw/scripts/install-profile.js --workspace "<replace-with-absolute-openclaw-workspace-path>" --dry-run
node OpenClaw/scripts/install-profile.js --workspace "<replace-with-absolute-openclaw-workspace-path>"
```

Start a new OpenClaw session after installation so it reloads the workspace files.

## 4. First Use

**GPUBackfill (Codex / Claude Code)**

The plugins bundle a local stdio MCP without adding a public command. The client uses existing Node.js 20+ and OpenSSH. Tasks execute on Linux with NVIDIA GPUs through an existing absolute Python 3.8+ interpreter specified by the user; only the standard library is used, with no dependency installation. Each call takes `target: {host?, root, python}`: `host` is a configured SSH target, or omit it for local Linux; `root` is an existing absolute project directory and `python` is the absolute interpreter path. SSH host-key verification stays enabled. This MCP is not integrated with OpenClaw.

`gpu_probe` lists the index, UUID, model, total and free memory, utilization and processes for every GPU. The AI shows the inventory and can reuse a specific queue only if you authorized it, it appears in `confirmed_queues` and it is unpaused. Ask if authorization or the queue is unclear. On first use or after hardware changes, you select some or all cards. All means exactly the UUIDs displayed. Only after confirmation may the AI call `gpu_create_queue` with `gpu_uuids`, `inventory_id` and `selection_confirmed: true`. Busy cards can wait for capacity. Queues sharing GPUs must use the same server coordination root.

After the host loads an updated MCP, the next call to an existing project verifies the runtime and switches its `.gpubackfill/` release atomically. Running workers keep their original release. `gpu_status` or `gpu_probe` can continue previously authorized jobs in a native private coordination root when the target provably never started, or when a matching STOP, clean exit 75, checkpoint from that attempt, and remaining budget are available. Probe and status stay read-only on undeployed projects. Use `gpu_prepare` to prepare a release independently. Routine calls need no separate `gpu_prepare`. Both `gpu_probe` and `gpu_status` return `active_release_id` on existing deployments. SSH requests compression and retains host key verification.

Use `gpu_submit` with `queue_id`, `job_id`, the `command` argument array, `cwd`, `memory_mib`, `host_memory_mib`, `max_runtime_seconds`, `resume` and `disk`. Shared admission is the default within the approved cards' resource budgets. Before declaring `resume.stop_protocol: checkpoint_exit_75`, verify that the command handles STOP, saves complete state and exits 75. Use `resume.enabled: false` for an explicitly exclusive idle GPU. The submission is rejected when this choice or the shared protocol is missing. `allow_external: false` limits sharing to cooperating jobs. Multi-GPU requires existing sharding and a declared card count, per-card budget and compatible models.

For multiple jobs, confirm dependencies, shared outputs and resources with the AI. Call `gpu_plan` on the confirmed `queue_id` with each `job` and its `depends_on` list. Use `[]` for independent jobs. `ready` gives a suggested concurrent group with GPU and memory placements. `waiting` gives reasons to wait. Submit the authorized ready jobs first. Once they are running, other authorized independent jobs can queue for capacity and use resources as they free up. Replan dependent jobs after their prerequisites succeed. Workers check live resources and leases again before launch.

Planning tries constrained jobs first, small jobs first and a bounded set of orders that defer larger jobs. It prefers more jobs, breaking ties by total GPU memory requested. The suggestion reserves no resources, submits no new jobs and may miss the global optimum.

For routine progress, call `gpu_status` with `compact: true`. The summary retains job identity, status, attempt, reason and available GPU and release details. For diagnosis or recovery, filter by `job_id` and omit `compact` to get the full record.

In `gpu_status`, `active_release_id` identifies the project's current server release and `worker_release_id` identifies the release used by each worker. Status also includes the original `job_id`, `request_id`, `attempt`, and the stop and exit receipts. With explicit approval, `gpu_recover` can use `attempt: 0` for a verified unstarted submission. Some settled legacy resource stops require manual confirmation of the matching STOP, clean exit 75, same-attempt checkpoint and remaining time. Repeat confirmation returns the original recovery receipt. Unknown failures and hard-cap breaches require investigation.

The optional `job.gpu_memory_pool_mib_per_gpu` field supplies positive integer MiB in allocated device order, capped by the declared peak for each GPU. Supply one value for a single GPU. After admission, a cooperating training program can read the JSON array from `GPU_BACKFILL_GPU_MEMORY_POOL_MIB_PER_GPU` to warm and reuse allocations inside the training process. Actual use counts toward the existing reservation. The shared ledger uses the existing format.

Single-GPU checkpoint jobs on a queue of GPUs with the same model and capacity can opt into measurement-based admission with `job.memory_estimate: {workload_key, observed_peak_mib?}`. The workload key should cover the model, batch size, precision, data shape and runtime. The optional peak is measured GPU memory for the whole job process group. MCP also reuses completed measurements for the same workload and selected hardware. It adds the larger of 25% or 256 MiB, rounds up to 256 MiB and caps the result at `memory_mib`. Without measurements it uses the authorized cap. When measured use exceeds the estimate, the worker requests a checkpoint and keeps checking the hard cap during the save. Within the hard cap, a valid exit-75 checkpoint from the same attempt, a remaining retry and sufficient runtime allow a larger reservation and automatic readmission. `gpu_status` reports the estimate, its basis and measured peak.

For a workload without a verified peak, use a separately authorized trial through the existing tools.

1. Check `gpu_status` for reliable completed evidence from the same workload key and selected GPU hardware. If it is missing, have the user approve the exact trial command, GPU selection, run time and memory, host and disk budgets. Use the production model, batch size, precision, runtime and largest input shape. The trial command must run through the first optimizer step and other peak-memory phases before reporting success.
2. Call `gpu_submit` with a distinct `job_id`, the approved trial `command`, exclusive trial outputs and checkpoints, `resume: {stop_protocol: "checkpoint_exit_75", max_restarts: 0}`, and `memory_estimate: {workload_key}`. A cold trial reserves the full approved `memory_mib` cap.
3. Check that `gpu_status` reports `completed`, `last_attempt.returncode` is `0`, `last_attempt.reason` is `null`, and the trial covered the intended phases. Read the positive `gpu_memory.observed_peak_mib`. It comes from the peak sum of NVIDIA GPU memory for the task's Linux process group on the selected card. For phases shorter than the worker's default five-second sample interval, verify the peak separately using repeated `nvidia-smi --query-compute-apps=gpu_uuid,pid,used_gpu_memory --format=csv,noheader,nounits` samples. Use the running job's `target_pid` and `ps -o pgid= -p <pid>` to count only processes in its group.
4. Submit the production job with the same workload key and verified peak as `job.memory_estimate.observed_peak_mib`. The estimate uses the normal margin and hard cap. Omit the peak field when measurements or phase coverage are unverified. With no matching verified history, the job reserves the approved cap. Adaptive jobs retry only from a clean `exit 75` with a valid checkpoint from that attempt and remaining time and retry capacity.

Admission picks the smallest safe GPU capacity that fits and tries other approved cards when a UUID lease is busy. Multi-GPU jobs acquire every lease and pass a fresh sample before launch. Free GPU memory governs admission. Running tasks keep their leases as external usage rises, and the worker compares their own GPU usage with their budgets. Running workers read the reservation ledger under a shared lock before and after resource sampling. A busy lock, a changed ledger, or a sampled process that just exited triggers a fresh check on the next poll. After 120 seconds of consecutive unverified checks, the worker stops its attempt through the STOP protocol. A damaged ledger or confirmed resource pressure triggers that protocol immediately. Admission and disk budget updates use exclusive locks.

Disk requires `job.disk`, for example `{paths: ["/project/run-output"], growth_mib: 512, checkpoint_mib: 256, safety_mib: 128}`: the additional free-space requirement is their sum, 896 MiB. Estimate from the actual task, complete checkpoint generations/temporary copies, result/log/cache growth and stop grace period. Existing files are not additional growth. There is no universal 12 GiB or omitted-field 1 MiB default. `paths` are existing, exclusive, non-overlapping task write directories; the scheduler manages its coordination directory. This first version requires one verifiable ext2/ext3/ext4/tmpfs filesystem and existing `findmnt`; quotas, links and nested mounts are unsupported.

Dynamic adapters load `disk.py` from `GPU_BACKFILL_HELPER_DIR` and call `DiskBudget.from_environment().reserve(growth_mib, checkpoint_mib, {"step": n, "files": [absolute_output_paths]})`, waiting for acknowledgement before writes exceeding the old allowance. `files` supplies the cumulative, still-existing materialized output receipts. Only verified allocated blocks reduce reservations; sparse logical lengths, hard links and outside files never earn credit. The checkpoint helper checks and requests save capacity before writing a new payload. Denial/timeout forbids that write; adapters must handle denial and save/yield through STOP. Checkpoint capacity cannot shrink without proof of a smaller future state. Unadapted tasks retain their own declared peak; they do not claim automatic shrinking. Status exposes effective components, basis summary, sequence, free space and total reservations. Version 5.2.0 uses a new state version and rejects old fields/coordination roots. Upgrades require a separate verified handoff of all consumers and complete checkpoints, without hot-patching or adopting old workers.

Host memory admission checks `MemAvailable` against the new job budget, outstanding reservations and a 256 MiB emergency floor. An existing reservation receives credit only for anonymous resident memory verified across two samples of its original process-group leader. Older workers and unverified or file-backed memory retain the full reservation. Inspect `gpu_plan.host_memory` and `last_admission_sample.host_memory` for the admission accounting. Running jobs remain subject to the original hard limit using process-group proportional resident memory (PSS), recorded in `last_host_sample`. Exhausted availability or sustained readings below 256 MiB for 15 seconds trigger a separate critical host stop. Force termination or a previous attempt's checkpoint is insufficient for an automatic retry.

A shared job can set `job.host_memory_estimate: {workload_key, calibration?}`. The key should cover the model, shapes, runtime and parallelism. Set `calibration: true` for a separately approved trial at the hard cap. Use `DiskBudget.reserve` to report positive progress during representative work and allow the worker to sample after that receipt is recorded. Reuse requires a first attempt of the same workload on the selected hardware with a measured process-group PSS peak, matching progress receipt and clean completion.

The estimate adds the larger of 25% or 256 MiB to the verified peak, rounds up to 256 MiB and caps it at `host_memory_mib`. Missing evidence, zero retries and the final attempt use the hard cap. In `gpu_status`, `host_memory` shows the estimate, its basis and the observed peak. Use `last_admission_sample` for the resident credit. Hard caps remain enforced while saving after `host_memory_estimate_exceeded`. Readmission at the original hard cap requires the same attempt's STOP, valid checkpoint, exit code 75 and remaining budgets.

Resumable jobs cooperate through a STOP file, checkpoint directory, request/attempt identity, and resume path, then exit with code 75 after a complete save to yield capacity. Multi-GPU tasks must save all ranks consistently; content integrity does not establish semantic completeness of training state. Use `gpu_status` to inspect state, `gpu_cancel` to cancel only a specified owned job, and `gpu_queue_control` to pause/resume admission. Pausing prevents new launches; external jobs are never stopped. Queues, logs, and checkpoints persist, and execution continues after closing the chat or losing SSH. A hard-killed worker or server reboot requires verification, without silently retraining from scratch.

`command[0]` must be the absolute path of an existing executable. Python tasks use their existing project interpreter. The task adapts its workload with `Checkpoint.from_environment()`, `load_bytes()`, `save_bytes(payload, {"step": n})` and `exit_if_requested(save_callback)` from `GPU_BACKFILL_HELPER_DIR`. The task owns serialization and restoration of all model, optimizer, cursor and other state. The shared `resume` declaration accepts optional `grace_seconds` (1–600) and `max_restarts`. Multi-GPU uses a nonempty `multi_gpu.compatible_models` list of unique full model names from the inventory.

Report repository static contracts, isolated Linux tests, real host loading, and real GPU behavior separately. Passing the first two does not verify the last two.

### 4.1 Claude Code

Inside the Claude Code session, run:

```text
/uxu-code:help
```

If the command catalog and English guide path appear, the plugin entry is available.

### 4.2 Codex CLI

In Codex, run:

```text
@help
```

If the command catalog and English guide path appear, the plugin entry is available.

### 4.3 OpenClaw

Start a new OpenClaw session and confirm that the target workspace loaded the installed `AGENTS.md`, `SOUL.md`, and `IDENTITY.md` files. If they were not loaded, first confirm the workspace path used during installation.

## 5. Recommended Workflow

Run `spec` first when the scope or acceptance criteria still need definition. When the request is already clear, go directly to `plan`:

```text
[run spec first when needed] → plan → build → review → simplify → ship
```

The brackets describe an optional stage; they are not part of a command. Common choices:

| Task | Recommended flow |
|---|---|
| New feature or high-impact change | `spec → plan → build → review → simplify → ship` |
| Clear request and acceptance criteria | `plan → build → review → simplify → ship` |
| Observed failure | `debug → review → ship` |
| Independent check of existing changes | `review` or `test` |

For an ordinary plan or one with execution strategy `serial`, one `build` run completes only the next task by default, which keeps review and rollback manageable. Use `/uxu-code:build auto` or `@build auto` only when the plan is stable, acceptance criteria are clear, automated tests are reliable, the user explicitly allows continuous execution, and every task can be rolled back independently.

`plan fast` enables safe parallel planning only when `fast` is the exact lowercase first argument; it neither forces parallelism nor bypasses specification-sufficiency or approval gates.

After approval, `work-products/plan.md` stays immutable and `work-products/todo.md` is the only atomic execution-state ledger.

Partial-wave reentry never reruns completed tasks; default `build` executes only the next safe wave, while only `build auto` may continue across waves.

There is no `build fast`.

An ordinary specification or plan needs only clear natural-language approval of the one current, presented candidate, for example “approve the current plan”; the user does not need to view, copy, or repeat any internal identifier.

The system stores the current file's exact raw bytes and stream-compares them byte for byte; on drift, target conflict, or multiple candidates it shows a human-readable difference and asks for ordinary natural-language approval again.

Ordinary approval does not run the next command automatically or authorize `build auto`, commit, push, network access, payment, training, external writes, release, or deployment.

Only a high-risk `action_id` directly enumerated by an approved project specification may retain its exact-set authorization; ordinary approval can neither replace it nor widen its scope.

## 6. Command Reference

### 6.1 Core Workflow

| Purpose | Claude Code | Codex | What you get |
|---|---|---|---|
| Define a specification | `/uxu-code:spec <request>` | `@spec <request>` | Goals, scope, constraints, risks, and acceptance criteria |
| Create a plan | `/uxu-code:plan` | `@plan` | Dependency-ordered, independently verifiable tasks |
| Implement a task | `/uxu-code:build` | `@build` | The next complete slice and its test evidence |
| Fix a failure | `/uxu-code:debug <problem>` | `@debug <problem>` | Reproduction, root cause, minimal fix, and regression evidence |
| Design or run tests | `/uxu-code:test` | `@test` | Test scope, results, and evidence boundaries |
| Review changes | `/uxu-code:review` | `@review` | Severity-ordered findings and recommendations |
| Reduce complexity | `/uxu-code:simplify` | `@simplify` | Behavior-preserving simplification and validation |
| Check release readiness | `/uxu-code:ship` | `@ship` | Blocker, Recommended, Acknowledged, and GO/NO-GO |

### 6.2 Supporting Commands

| Purpose | Claude Code | Codex | What you get |
|---|---|---|---|
| Show help | `/uxu-code:help` | `@help` | Command catalog, workflow, and guide path |
| Select a mode | `/uxu-code:mode full` | `@mode full` | Current implementation and output policy |
| Reframe a problem | `/uxu-code:reframe` | `@reframe` | A rebuilt objective, constraints, solution space, and an experiment that could disprove the model |
| Audit complexity | `/uxu-code:audit` | `@audit` | Candidates to remove, reuse, or replace |
| Inventory debt | `/uxu-code:debt` | `@debt` | Debt boundaries and upgrade conditions |
| Draft a commit message | `/uxu-code:commit` | `@commit` | A suggestion based on the observed diff |
| Compress a context file | `/uxu-code:compress <file>` | `@compress <file>` | A recoverable reduction that preserves technical tokens |
| Show verifiable metrics | `/uxu-code:stats` | `@stats` | Sources, scope, and derivable metrics |
| Show current status | `/uxu-code:status` | `@status` | Mode, task progress, validation, and gate state |
| Organize misplaced process files | `/uxu-code:clean` | `@clean` | A zero-write preview plus move, reference, and ignore changes |

In Codex, send the UXUCode `status` skill on its own from the picker or type `@status`. Both read the same snapshot. If the project has no valid progress record, the mode still appears and the other fields show `unknown`. If the entire status is unavailable, check that the plugin’s `UserPromptSubmit` hook is enabled and trusted. Start a new session and select the skill from the current version.

`clean` is not a delete command. Calling it without arguments produces only a zero-write preview; after reviewing the complete mapping, references, and repository `.gitignore` changes, only `/uxu-code:clean apply` or `@clean apply` executes them. Test naming is only for cross-language candidate discovery and does not prove ownership; project-native tests without a fixed legacy mapping or an exact entry in `work-products/clean-migration.json` remain in place. Every entry in this version 1 manifest must explicitly declare `source`, `target`, `tracking`, and `rewritePolicy`.
Scanning skips dependency, version-control, and `__pycache__` directories at any depth.

The `tracked` or `local` value of `tracking` controls whether the target remains trackable or locally ignored. The `references`, `preserve-content`, and `mutable-patch` values of `rewritePolicy` respectively permit safe reference rewriting, require byte-for-byte content preservation, or permit unified-diff path rewriting only for an explicitly authorized `.patch` or `.diff`. Recognized checksum manifests protect bound content and stop incompatible policies or mismatches. Nested `<prefix>/work-products/tests/<rest>` paths are normalized to root-level `work-products/tests/<prefix>/<rest>`, and only non-root ignore-rule families exactly matching the root contract are removed; adjacent comments, partial matches, and other rules remain unchanged.

Root `tasks/` is fully reconciled first; any unmapped entry returns `BLOCKED` and preserves the directory. Duplicate targets, linked or escaping target ancestors, bare strings without path-structure evidence, or unsafe rewrites also return `BLOCKED` before any write. The `version: 2` report distinguishes preserved, unclassified, integrity-protected, and satisfied or inactive manifest entries through `preservedProductFiles`, `unclassifiedLegacyFiles`, `integrityProtectedFiles`, and `inactiveManifestEntries`; a compliant workspace returns `NO_CHANGES`.

## 7. Choose a Mode

| Mode | Behavior | Suggested use |
|---|---|---|
| `auto` | Start with focused checks, expand for risk, failure or uncertainty, and teach on request | Default for new users |
| `standard` | Smallest correct implementation with complete, concise output | Consistent concise style |
| `lite` | More teaching context and suggestions for simpler options | New repositories, teaching, discussion |
| `full` | Stronger reuse, scope, and maintainability discipline | Routine work in a familiar project |
| `ultra` | More aggressive removal of valueless complexity and shorter output | Clear, low-risk, small tasks |
| `off` | Disables global simplification and compression policies | Isolating policy effects or special tasks |

Claude Code and Codex load the selected mode at startup. Missing or invalid settings use `auto`. The five fixed modes keep their explicit settings. Use `@mode auto` or `/uxu-code:mode auto` to switch. Ordinary requests need no command. Simple questions get direct answers. Teaching requests keep steps and examples. Changing modes never starts `build auto`, switches models, grants permission or adds a classifier call.

We recommend installing the [CodeGraph](https://github.com/colbymchenry/codegraph) plugin. In projects with an existing `.codegraph/` index, prefer `codegraph node SYMBOL --file PATH` for a known symbol and file. For exploration, start with `codegraph_explore` and `maxFiles: 1`. Check paths when definitions share a name and reuse returned source. Read the relevant source directly if tools, indexes or evidence are missing or stale. UXUCode never creates or syncs an index automatically. Conversation needs no lookup. Savings vary by task.

From the repository root, use a relative path such as `src/file.js` without `./` or a leading slash. If you expect duplicates and need one function, pipe the first response through the bundled filter. It keeps the exact match with its call details and reports the original definition count. Ambiguous paths, warnings and unknown formats pass through unchanged. For impact analysis or all definitions, skip filtering and check callbacks and dynamic calls.

In an indexed Git clone of UXUCode, try this Bash example. Check both exit codes and the returned path.

```bash
codegraph node readConfig --file Codex/hooks/hook-state.js |
  node Codex/skills/using-uxucode/scripts/one-definition.js readConfig Codex/hooks/hook-state.js
printf '%s\n' "${PIPESTATUS[@]}"
```

Correctness and safety always take priority. Deletion, migration, authentication, payment, permissions, deployment, architecture, and rollback restore full detail in every mode.

## 8. Generated File Locations

UXUCode keeps the process artifacts it creates in these locations:

| Content | Default location |
|---|---|
| Specification | `work-products/SPEC.md` |
| Implementation plan | `work-products/plan.md` |
| Task list | `work-products/todo.md` |
| Debug records | `work-products/debug/` |
| Review reports | `work-products/reviews/` |
| Release-gate reports | `work-products/ship/` |
| New tests, test data, and reports | `work-products/tests/` |

Under `work-products/`, formal specifications, implementation plans, task lists, and tests are formal project facts that can be tracked in version control; debug records, review reports, release-gate reports, and other undeclared process files remain local by default. Passing repository static validation does not mean the installed plugin cache has reloaded these changes.

Before development, testing, dependency installation, or tool configuration, read the project contract, lock files, and wrappers, then prefer the project environment. When Python has no other declared contract, use the repository-root `.venv/` and run dependency commands through its exact interpreter; never hide a missing environment with bare `pip` or a global fallback. A build, fix, test, or setup request may authorize a required repository-local environment change; a read-only request must not create an environment or install dependencies. Any environment change outside the repository requires the exact command, target, reason a project-local option is unavailable, impact, verification, and rollback before explicit authorization; stop when safe creation or repair is impossible, ownership conflicts, or the boundary is unclear. This policy is a behavioral contract, not an operating-system sandbox or mandatory command interceptor.

`clean apply` minimally synchronizes the repository's own `.gitignore`: formal facts remain trackable, other local process artifacts stay ignored by default, and no old root-path rule is retained. User-level `core.excludesFile` and repository `.git/info/exclude` effects are reported but never modified.

Product source and final deliverables remain in project-native locations. Every operation that creates a test or related test artifact must place it under `work-products/tests/`. Tests must reference repository files with relative paths from their final location, never machine-specific absolute paths. Explicit old paths in test-framework, CI, or packaging rules must be updated with the migration.

## 9. Update, Remove, and Troubleshoot

### 9.1 Updating

First update the local repository in a system terminal:

```bash
cd UXUCode
git pull --ff-only
```

#### Claude Code

After entering the Claude Code session, run:

```text
/plugin marketplace update uxu-code-claude
/plugin update uxu-code@uxu-code-claude
/reload-plugins
```

#### Codex CLI

After updating the local repository, run `codex plugin add uxu-code@uxu-code-codex` in a terminal and start a new session. Verify the installed version with `codex plugin list --marketplace uxu-code-codex --json`.

If Codex marks hooks as modified, review this plugin’s SessionStart, UserPromptSubmit and SubagentStart in Settings → Hooks. Trust the reviewed definitions and start a fresh session. [Codex hook trust](https://learn.chatgpt.com/docs/hooks)

#### OpenClaw

In a system terminal, rerun `OpenClaw/scripts/install-profile.js` for each target workspace: preview with `--dry-run`, install with that workspace's selected mode, then start a new session.

### 9.2 Removal and Rollback

For Claude Code and Codex, use the host's plugin-management entry to remove the plugin. Do not only delete a repository directory that the local Marketplace still references.

For OpenClaw removal, back up `AGENTS.md`, then delete only the paired boundaries marked by UXUCode and the content between them. To roll back an update, inspect and restore the matching workspace's `AGENTS.md.uxucode-backup-*`. Stop and use the dedicated guide if the boundaries are missing, duplicated, nested, or out of order.

### 9.3 Troubleshooting

- Claude Code: confirm that `/plugin ...` commands run inside a Claude Code session, then run `/reload-plugins` after installation or update.
- Codex: confirm that commands run from the repository root, the cloned directory still exists, and Codex was restarted after installation or update.
- OpenClaw: confirm that `--workspace` is an absolute path, inspect `--dry-run` first, then start a new session.
- Clean: retry only for a structured permission error when the host offers approval, using the same arguments at most once; a preview is never upgraded to `apply`. Other Git or ignore errors remain `BLOCKED`.
- If a command entry is unavailable, repeat the `help` check in section 4 before inspecting the host's plugin status.

## 10. Advanced Configuration

### 10.1 Claude Code and Codex Configuration

Default configuration:

```json
{
  "mode": "auto",
  "language": "auto",
  "compactReview": true,
  "contextCompression": false,
  "mcpDescriptionCompression": false
}
```

Claude Code and Codex use `%APPDATA%\uxucode\config.json` on Windows and `~/.config/uxucode/config.json` on macOS/Linux. Project-level state is stored in `.uxucode-state.json`. OpenClaw does not read this shared configuration or state.

### 10.2 Session State and Output

At session start, Codex prints `UXUCODE:<MODE>` and Claude Code prints `UXUCode is active in <mode> mode.` These messages only confirm the current policy mode; they do not mean a task is complete or its tests passed. Use `status` for task and gate state.

**Compare the cost of paired tasks**

Supply `@stats` or `/uxu-code:stats` with a UTF-8 JSON file. Each `id` identifies the same task and repetition in both runs. Match the host, model, reasoning effort, tools, task order, cache conditions and acceptance criteria. The following example shows the file format.

```json
{
  "pairs": [{
    "id": "review-01",
    "baseline": {
      "accepted": true, "costUsd": 0.04,
      "host": "codex/demo", "model": "model-A", "effort": "medium",
      "tools": "review-set", "cache": "cold", "workload": "suite-A/order-1"
    },
    "candidate": {
      "accepted": true, "costUsd": 0.03,
      "host": "codex/demo", "model": "model-A", "effort": "medium",
      "tools": "review-set", "cache": "cold", "workload": "suite-A/order-1"
    }
  }]
}
```

Each run requires a boolean `accepted`. Record observed string identifiers for `host` (including version), `model`, `effort`, `tools`, `cache`, and `workload` (fixtures, order and acceptance criteria). Missing or different conditions appear in `unmatchedConditions` and suppress the reduction. Use the observed USD charge for the whole task in `costUsd`, including retries, subagents and controller calls. Optional disjoint counters are `freshInputTokens`, `cacheReadTokens`, `cacheWriteTokens`, and `outputTokens`. Omit unknown values or use `null`. Each side’s total cost divided by its accepted task count gives cost per accepted task. The reduction is `null` when fees are missing, a denominator is zero, or a previously accepted task fails.

## 11. OpenClaw

### 11.1 User Value

The OpenClaw installation applies UXUCode's scope control, execution discipline, output style, and high-risk information safeguards to a selected workspace. New installs use `auto`. Omit `--mode` on update to keep the selected mode or pass `--mode auto` to switch. Each workspace can use a different mode.

### 11.2 File Protection and Native Controls

The installer only updates one UXUCode-marked section of `AGENTS.md` and creates a backup first. If `SOUL.md` or `IDENTITY.md` is missing, it creates the file from a template; an existing file with the same name is never read, edited, or overwritten.

Continue using OpenClaw's native `/usage`, `/compact`, `/verbose`, `/reasoning`, `/think`, and `/model` controls. UXUCode does not duplicate them.

### 11.3 Detailed Documentation

- Installation, file protection, updates, removal, and rollback: [OpenClaw/README.md](../OpenClaw/README.md)
- Independent evaluation process and evidence requirements: [OpenClaw/evaluation/README.md](../OpenClaw/evaluation/README.md)

## 12. Validation Appendix for Project Maintainers

### 12.1 Unified Validation Entry

From the repository root, run:

```text
node scripts/validate-all.js
```

The entry stops on the first failure and identifies the failing step. Run the reported individual validator or test only when further diagnosis is needed. Before committing, also run the diff, formatting, and platform checks required by the project.

### 12.2 Evidence Boundary

The unified entry provides repository static-validation and local-test evidence; it does not prove a live Marketplace installation, actual Hook loading, or OpenClaw Gateway runtime behavior. A merge or release decision must state which checks ran and which live-host validations remain incomplete.
