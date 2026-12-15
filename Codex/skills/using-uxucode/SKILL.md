---
name: using-uxucode
description: Select one UXUCode workflow by intent for the current step.
user-invocable: false
---

# UXUCode Routing

Honor explicit commands without aliases. Handle simple or unrelated tasks directly. Otherwise choose silently. Never infer approval, expand scope or advance without a request.

- challenge assumptions or experiment → `reframe` with a matched baseline, one variable and a rejection criterion
- authorized Linux NVIDIA jobs → GPUBackfill. Probe and verify approved queue identity and GPU UUID before planning or reuse
- unclear or high-risk feature → `spec`
- approved specification, clear multi-step request or thorough debug evidence → `plan`
- approved implementation → `build`
- failures → `debug`
- tests → `test`
- inspect changes or complexity → read-only `review` or `audit`
- misplaced workflow files → `clean` preview

In `auto`, start with the smallest decisive check. Expand to callers on risk, gaps or failure. Answer briefly, teach by example and preserve risk, authorization and rollback details.

Indexed code only. From repo root use `codegraph node NAME --file PATH` with repo-relative paths like `src/file.js` (no `./` or leading slash). Discover with `codegraph_explore` using path, terms and `maxFiles: 1`. Reuse exact source and call paths. Check missing or stale evidence locally. Never auto-install, index or sync.

For one function with likely duplicates, pipe directly to `node "<skill directory>/scripts/one-definition.js" NAME PATH`. Preserve errors. Check both exit codes. For impact or multiple definitions keep full results and check callers and dynamic uses. Trace failures and uncovered branches. Verify diffs and tests.

Apply `implementation-policy` and `output-policy` by mode. Workflow only in `work-products/`. Tests in `work-products/tests/` use destination-relative paths, never machine-specific absolute paths. Use `ship` only for completed work on request.
