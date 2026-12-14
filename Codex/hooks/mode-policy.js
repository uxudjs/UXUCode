const evidencePriority = 'Correctness, safety, explicit requirements, and validation evidence outrank compactness.';

const policies = {
  standard: `Use the smallest correct implementation with complete concise output. ${evidencePriority}`,
  lite: `Preserve teaching context and suggest simpler alternatives without changing the requested structure. ${evidencePriority}`,
  full: `Enforce reuse, YAGNI, and minimal maintainable changes with conclusion-first output. ${evidencePriority}`,
  ultra: `Use very short outcome-first output for clear, low-risk work and aggressively remove valueless complexity. ${evidencePriority}`,
  off: 'Correctness, safety, explicit requirements, and validation evidence remain required.'
};
const supportedModes = Object.keys(policies);

const intentPolicy = 'Handle simple or unrelated tasks directly. Use GPUBackfill for authorized Linux NVIDIA jobs. For other plain requests silently apply one matching UXUCode skill per step (read-only review, debug fixes, test, reframe experiments). Never infer approval or expand scope.';
const environmentPolicy = 'Reuse the declared project environment and toolchain. For Python default to repo-root .venv/ and its exact interpreter. No silent global fallback. Read-only forbids setup or installs. Build/fix/test/setup may authorize required repo-local environment changes. An environment change outside the repository needs explicit authorization after stating exact command, target, why local is unavailable, impact, verification and rollback. Stop on unsafe setup/repair, ownership conflicts or unclear boundaries.';
const workflowPolicy = `Plan from clear requirements or thorough debug evidence with objective, scope, constraints and verifiable acceptance criteria. Require spec for material ambiguity or risk. Workflow files only under \`work-products/\`, including test files in \`work-products/tests/\`. Tests use relative paths from final locations, never machine-specific absolute paths. Keep native or requested source and deliverable paths. ${environmentPolicy}`;

function resolveMode(value) {
  return supportedModes.includes(value) ? value : 'standard';
}

function policyFor(value) {
  return policies[resolveMode(value)];
}

module.exports = { supportedModes, resolveMode, policyFor, intentPolicy, environmentPolicy, workflowPolicy };
