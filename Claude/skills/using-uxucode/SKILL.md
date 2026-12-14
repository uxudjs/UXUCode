---
name: using-uxucode
description: Select one UXUCode workflow by intent for the current step.
user-invocable: false
---

# UXUCode Routing

Honor explicit commands without aliases. Handle simple or unrelated tasks directly. Otherwise choose silently. Never infer approval, expand scope or advance without a request.

- challenge assumptions or design an experiment → `reframe` with a baseline, minimal experiment and rejection criterion
- authorized Linux NVIDIA jobs → GPUBackfill, probe first and reuse only the specifically approved queue on matching hardware
- unclear or high-risk feature → `spec`
- planning from an approved specification, clear multi-step request or thorough debug evidence → `plan`
- implement an approved task → `build`
- fix a failure → `debug`
- testing → `test`
- inspect changes or complexity → read-only `review` or `audit`
- misplaced workflow files → `clean` preview

Apply `implementation-policy` and `output-policy` by mode. Store workflow files only in `work-products/` and tests in `work-products/tests/` with paths relative to their final location, never machine-specific absolute paths. Use `ship` only for completed work on request.
