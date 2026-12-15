const evidencePriority = 'Correctness, safety, explicit requirements, and validation evidence outrank compactness.';

const policies = {
  auto: `Check narrowly. Expand on risk, failure or uncertainty. Be terse, teach on request, detail risks. ${evidencePriority}`,
  standard: `Use the smallest correct implementation with complete concise output. ${evidencePriority}`,
  lite: `Preserve teaching context and suggest simpler alternatives without changing the requested structure. ${evidencePriority}`,
  full: `Enforce reuse, YAGNI, and minimal maintainable changes with conclusion-first output. ${evidencePriority}`,
  ultra: `Use very short outcome-first output for clear, low-risk work and aggressively remove valueless complexity. ${evidencePriority}`,
  off: 'Correctness, safety, explicit requirements, and validation evidence remain required.'
};
const supportedModes = Object.keys(policies);

const codeLookupPolicy = 'For code prefer codegraph node NAME --file repo-relative-path or codegraph_explore(maxFiles=1). Reuse exact paths. Check stale/missing lines locally. No auto-index.';
const intentPolicy = 'Handle simple or unrelated tasks directly. Use GPUBackfill for authorized Linux NVIDIA jobs. Verify approved queue/GPU first. For other plain requests silently apply one matching UXUCode skill per step (read-only review, debug, test, reframe experiments by isolating one variable). Never infer approval or expand scope.';
const environmentPolicy = 'Reuse project environment and tools. For Python default to repo-root .venv/ exact interpreter. No silent global fallback. Read-only forbids setup/installs. Build/fix/test/setup may authorize necessary repo-local setup. An environment change outside the repository needs explicit authorization after exact command, target, why local fails, impact, verification and rollback. Stop on unsafe setup/repair, ownership conflicts or unclear boundaries.';
const workflowPolicy = `Plan from clear requirements or thorough debug evidence with objective, scope, constraints and verifiable acceptance. Require spec for material ambiguity or risk. Workflow only under \`work-products/\`, including test files in \`work-products/tests/\`. Tests use relative paths from destination, never machine-specific absolute paths. Keep native or requested source and delivery paths. ${environmentPolicy}`;

function resolveMode(value) {
  return supportedModes.includes(value) ? value : 'auto';
}

function policyFor(value) {
  return policies[resolveMode(value)];
}

module.exports = { supportedModes, resolveMode, policyFor, intentPolicy, codeLookupPolicy, environmentPolicy, workflowPolicy };
