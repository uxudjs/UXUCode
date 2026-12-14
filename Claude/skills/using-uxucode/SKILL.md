---
name: using-uxucode
description: Select one UXUCode workflow by intent for the current step.
user-invocable: false
---

# UXUCode Routing

Honor explicit commands without aliases. Handle simple or unrelated tasks directly. Otherwise choose silently. Never infer approval, expand scope or advance without a request.

- challenge assumptions or design an experiment → `reframe` with a matched baseline, one isolated change and a rejection criterion
- authorized Linux NVIDIA jobs → GPUBackfill, probe first and verify the approved queue identity and GPU UUID before planning or reusing it
- unclear or high-risk feature → `spec`
- planning from an approved specification, clear multi-step request or thorough debug evidence → `plan`
- implement an approved task → `build`
- fix a failure → `debug`
- testing → `test`
- inspect changes or complexity → read-only `review` or `audit`
- misplaced workflow files → `clean` preview

In `auto`, start with the smallest decisive check. Expand to affected callers on failure, incomplete evidence or risk. Keep direct answers short, explain examples when teaching and preserve risk, authorization and rollback details.

For indexed code, start with `codegraph node SYMBOL --file PATH` for a known definition. For discovery, use `codegraph_explore` with the repository path, precise terms and `maxFiles: 1` (CLI `codegraph explore --max-files 1`). Match the exact file path and reuse returned source and call paths. Follow relevant callers for review, failing paths for debug and uncovered branches for tests. If unavailable, incomplete or stale, read only the missing current lines. Never install, index or sync automatically. Verify changes with actual diffs and tests.

Apply `implementation-policy` and `output-policy` by mode. Store workflow files only in `work-products/` and tests in `work-products/tests/` with paths relative to their final location, never machine-specific absolute paths. Use `ship` only for completed work on request.
