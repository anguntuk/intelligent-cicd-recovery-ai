# Recovery approval integration policy

## Workflow responsibilities

- `debug-frontend.yml` detects/classifies the failed Frontend CI run and keeps the current generic classifier and AI investigation read-only. It is also the caller/entry point for the future recovery approval path, but only after a real recovery-validation job succeeds and emits `approval_required=true`.
- `recovery-approval-integration.yml` orchestrates the two approval stages and the recovery execution/patch-review/publisher positions between and after them.
- `recovery-approval-gate.yml` is the reusable enforcement workflow for each human approval.

The read-only classifier/AI path must not call the approval workflow. Unknown failures remain read-only.

## Current implementation status

The uploaded project does not yet contain a recovery-candidate generator, isolated recovery-validation job, recovery execution/patch-review implementation, or controlled publisher. The `recovery-validation` job in `debug-frontend.yml` is therefore deliberately disabled (`if: ${{ false }}`). The patch-review and publisher jobs in the integration workflow fail closed until their implementations are added. These are explicit integration points, not working remediation implementations.

Do not remove the disabled condition or replace the fail-closed steps until the corresponding capability and its tests are implemented.

## Execution sequence

1. `frontend-ci.yml` runs the application CI.
2. `debug-frontend.yml` finds the matching failed run and runs generic classification, triage and read-only AI investigation.
3. A future `recovery-validation` implementation may create a recovery candidate in an isolated workspace, run build/tests, and upload the validated evidence artifact. It must explicitly emit `approval_required=true` and the artifact name.
4. `debug-frontend.yml` calls `recovery-approval-integration.yml` only when recovery validation succeeds and those outputs are present.
5. `recovery-approval-integration.yml` calls the first gate (`remediation`).
6. Recovery execution and patch review must happen after the first approval and produce the reviewed context artifact.
7. The integration workflow calls the second gate (`commit`) only after patch review succeeds.
8. The controlled publisher runs only after the second gate succeeds.
9. Post-recovery CI must be dispatched and the exact resulting run verified. Knowledge promotion is outside these approval jobs and must occur only after successful post-recovery CI and policy checks.

## Workflow inputs

`debug-frontend.yml` passes these values to `recovery-approval-integration.yml`:

- `repository`: `${{ github.repository }}`
- `source_run_id`: `needs.diagnose.outputs.source_run_id`
- `source_sha`: `needs.diagnose.outputs.source_sha`
- `source_branch`: `needs.diagnose.outputs.source_branch`
- `validated_context_artifact`: output from the future `recovery-validation` job

The integration workflow forwards the source values and the appropriate artifact name to `recovery-approval-gate.yml`. Do not reference `needs.diagnose` from inside the nested reusable workflow; use its `inputs.*` values.

## Approval environments

Create GitHub Environments with required reviewers:

- `remediation-approval`
- `remediation-commit-approval`

The first authorizes the remediation stage after successful validation. The second authorizes commit/publishing after patch review. Approval does not itself execute a fix or publish code.

## Approval evidence artifact contract

Both approval-context artifacts must contain these files at the artifact root:

```text
approval-context.json
patch.diff
validation-report.json
review-report.json       # required for the commit stage
```

`approval-context.json` must use schema version 1 and include:

```json
{
  "schema_version": 1,
  "source": {
    "repository": "owner/repository",
    "run_id": "123456789",
    "sha": "40-character-source-commit-sha",
    "branch": "feature/example"
  },
  "candidate": { "id": "recovery-candidate-id" },
  "patch": { "sha256": "sha256-of-patch.diff" },
  "validation": {
    "status": "passed",
    "report_sha256": "sha256-of-validation-report.json"
  },
  "review": {
    "status": "approved",
    "report_sha256": "sha256-of-review-report.json"
  }
}
```

For the first gate, `review` may be absent. For the second gate, it is required. The gate compares the source repository/run/SHA/branch and calculates the actual SHA-256 of `patch.diff`, `validation-report.json`, and (for the commit stage) `review-report.json`. The expected hashes in the manifest must match the downloaded files.

The validated artifact name is supplied by the `recovery-validation` output. The reviewed artifact name is `reviewed-recovery-context-${source_run_id}` and must be uploaded by the future patch-review job.

## Permissions

- Diagnosis, classification, triage and AI investigation: `contents: read`, `actions: read`.
- Both approval-gate callers: `contents: read`, `actions: write` (the watchdog may cancel the workflow on rejection, timeout or unverifiable approval).
- Recovery validation and patch review: read-only permissions.
- Controlled publisher: `contents: write` only in its own job, after the second approval.

The outer reusable-workflow caller grants the maximum permission envelope required by its child jobs. The integration workflow must explicitly narrow permissions on each job. Do not expose a write-scoped token to validation, approval or patch-review jobs.

## Important trigger behaviour

`recovery-approval-integration.yml` uses `workflow_call`; it does not run by itself. `debug-frontend.yml` calls it through the `recovery-approval-integration` job. The call is currently unreachable because `recovery-validation` is intentionally disabled. Once a real validation implementation replaces that placeholder and emits the required outputs/artifact, the call becomes active automatically after successful validation.
