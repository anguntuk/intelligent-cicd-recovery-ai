# Intelligent CI/CD Failure Recovery

A reusable CI/CD failure analysis and bounded recovery platform. The implementation provides a **language-independent generic failure classifier**, a **read-only AI investigation** for unknown/unsupported failures, and one separately allowlisted frontend title-mismatch recovery recipe with validation, two human approvals, controlled publishing and post-recovery CI verification. A repository Knowledge Manager and shared recovery playbooks are not yet implemented.

## 1. Current objectives

The platform is designed to be copied into different application repositories and classify failures across languages, frameworks, build tools and infrastructure technologies.

The current stage provides:

- Generic failure categories that are independent of a specific programming language.
- A common signal-normalization layer that recognizes different technology-specific error spellings.
- A YAML catalog containing classification signals and category rules only.
- A GitHub Actions integration that classifies failed jobs, checks the exact recovery recipe registry, and selects the next route.
- A read-only repository agent that investigates only when the recovery resolver finds no applicable trusted recipe.

The generic classifier does **not** select or authorize remediation. After classification, the Recovery Controller checks its exact-signature recipe registry. A matching `frontend_title_mismatch_v2` recipe is prepared and validated, then proceeds through two human approvals and controlled publishing. The AI investigator runs only when no applicable recipe is found, and remains read-only. A matched recipe that fails validation stops fail-closed; it does not silently fall back to AI or bypass approval. The platform does not retry arbitrary CI failures.

## 2. Architecture

```text
Application CI/CD workflow
          |
          v
Failure evidence collection
(logs, failed step, job and source SHA)
          |
          v
Sanitization and normalization
          |
          v
Generic Failure Classification Controller
          |
          v
Normalized category + signals + evidence
          |
          v
Recovery Controller / exact recipe resolver
          |
          +--------------------------+
          |                          |
          v                          v
Applicable recipe found       No applicable recipe
          |                          |
          v                          v
Isolated fix validation       Read-only Agentic AI investigation
          |                          |
          v                          v
Two human approvals           Advisory diagnosis for engineering review
          |
          v
Controlled publishing + post-recovery CI
```

The classifier answers **what kind of failure signal was observed**. It does not claim to have proven the root cause and does not select or authorize a fix.

### Component responsibilities

| Component | Responsibility |
|---|---|
| `classification/normalizer.py` | Maps different log/error spellings into shared technology-neutral signals. |
| `classification/rule_loader.py` | Loads and validates the generic classification catalog. |
| `classification/classifier.py` | Matches normalized signals to the highest-priority applicable category. |
| `classification/models.py` | Defines the shared category, signal, evidence and result contracts. |
| `analyzer.py` | Redacts logs, runs classification, and marks the report as awaiting recovery resolution rather than directly routing it to AI. |
| `integrations/github/` | Reads GitHub Actions run, job and log information. |
| `recovery/lifecycle.py` | Resolves the exact allowlisted recipe, prepares and validates a candidate, emits approval evidence and performs post-approval patch review. |
| `agent_framework/` | Provides the read-only LLM orchestration, provider integration, tools, temporary evidence store and context manager. |
| `scripts/run_repository_agent.py` | Starts read-only investigation only from a triage report carrying an explicit `no_applicable_recipe` resolver decision. |

## 3. Generic classification model

### Pipeline

```text
Raw CI/CD log and job context
             |
             v
Technology-specific error signatures
             |
             v
Shared normalized signals
             |
             v
Generic classification rules
             |
             v
Common failure category
```

Technology-specific signatures are allowed in the normalizer because runtimes and tools report errors differently. They map to shared signals; they do not create separate Node.js, Java, Python, Go or .NET classification engines.

For example:

| Technology/runtime | Raw error | Normalized signal | Generic category |
|---|---|---|---|
| Node.js | `ENOENT` | `resource.not_found` | `missing_required_resource` |
| Python | `FileNotFoundError` | `resource.not_found` | `missing_required_resource` |
| Java | `FileNotFoundException` | `resource.not_found` | `missing_required_resource` |
| Go | `no such file or directory` | `resource.not_found` | `missing_required_resource` |
| .NET | `System.IO.FileNotFoundException` | `resource.not_found` | `missing_required_resource` |

A missing configuration file may receive the more specific `configuration_failure` category when the corresponding configuration signal is also present.

### Current generic categories

The initial taxonomy includes:

- `missing_required_resource`
- `configuration_failure`
- `dependency_resolution_failure`
- `authentication_failure`
- `authorization_failure`
- `network_connectivity_failure`
- `compilation_failure`
- `build_failure`
- `test_failure`
- `lint_or_quality_gate_failure`
- `security_gate_failure`
- `resource_exhaustion`
- `artifact_transfer_failure`
- `deployment_failure`
- `infrastructure_failure`
- `runner_interruption`
- `timeout_failure`
- `unknown_failure`

The catalog is intentionally extensible. If no generic rule matches, the classifier returns `unknown_failure`; it does not guess.

### Classification configuration

The only active classification catalog is:

```text
config/generic-classification-rules.yaml
```

It contains:

- `signals`: raw log patterns mapped to normalized signal IDs.
- `rules`: normalized signal combinations mapped to generic failure categories.

It must not contain remediation commands, retry settings, approval flags, validation commands, target branches, or repository-specific recovery procedures.

To add support for a new technology signature:

1. Add a raw signature under the appropriate existing normalized signal, or define a new technology-neutral signal if the existing ones do not describe it.
2. Add a category rule only when a new generic category mapping is actually required.
3. Add sanitized regression fixtures from the relevant technologies.
4. Verify that equivalent failures from different technologies map to the same generic category.
5. Keep unrecognized or ambiguous cases as `unknown_failure` rather than broadening a pattern until it produces false matches.

## 4. Classification result contract

Each failed job receives a `classification` object similar to:

```json
{
  "schema_version": 1,
  "status": "classified",
  "category": "missing_required_resource",
  "title": "Required file or resource was not found",
  "confidence": "high",
  "matched_rule_ids": ["generic_missing_required_resource"],
  "signals": [
    {
      "signal_id": "resource.not_found",
      "strength": "high",
      "evidence": ["FileNotFoundError: settings.yaml"]
    }
  ],
  "job_name": "Build application",
  "failed_steps": ["Build"],
  "reason": null
}
```

`confidence` is the configured rule confidence (`high`, `medium`, or `low`), not a statistically calibrated probability. The classification result contains no remediation authorization.

## 5. Recovery and investigation behavior

The generic classifier remains descriptive: it reports common failure categories and normalized signals, but does not select or authorize a fix. The Recovery Controller runs immediately after classification and checks the exact recipe registry before any AI investigation is started.

The controller currently supports one exact demonstration recipe: `frontend_title_mismatch_v2`. It only considers a single failed `Frontend CI` analysis on a `feature/*` branch when the generic report identifies `test_failure` / `generic_test_failure` / `test.execution_failed`, the failed step is `Run tests`, and the sanitized log excerpt contains the exact title-mismatch signature. If the exact recipe matches and isolated validation passes, the workflow skips AI and proceeds to approval. If no recipe applies, the workflow records `no_applicable_recipe` and starts read-only AI investigation. If a matched recipe fails validation, the job fails closed; it does not start AI and does not request approval.

For a matching failure, the resolver:

- Checks out and verifies the exact failed source SHA in a disposable workspace.
- Changes only `frontend/src/index.html`, `frontend/test/app.test.js`, and `frontend/test/known-issue-demo.test.js`.
- Runs `npm test` and `npm run build` before requesting the first approval.
- Produces a patch, validation report and hash-linked approval context as a short-lived artifact.
- Does not commit, push, retry CI or persist investigation state.

After the first human approval, the integration workflow reapplies the exact patch in a fresh workspace, checks the patch and file allowlist, reruns tests/build and produces patch-review evidence. A second human approval is required before the isolated controlled publisher can commit and push. The publisher verifies the source branch has not advanced, rechecks the reviewed patch and report hashes, and then explicitly dispatches and verifies post-recovery `frontend-ci.yml` for the new commit.

This is one fixed demonstration recipe, not a general-purpose recovery engine. Generic classification rules are not remediation rules. A future repository Knowledge Manager and shared recovery playbooks remain separate work; this implementation does not promote evidence into persistent knowledge.

The read-only AI investigation runs only after the resolver records `no_applicable_recipe`. It:

- Receives the failed job context, sanitized log excerpt, generic category, normalized signals and explicit no-recipe decision.
- Checks out the exact failed source commit without persisted Git credentials.
- Uses read-only repository tools to list files, search source and inspect files.
- Keeps its Evidence Store and Context Manager temporary and in-memory for that investigation.
- Produces an advisory diagnosis and recommended engineering steps.
- Cannot modify files, execute shell remediation, request recovery approval, commit, push or retry CI.

The `agent-investigation` GitHub Environment is a separate data-sharing gate for exposing repository evidence to the external LLM provider. It is not approval to remediate the application.

## 6. Repository layout

```text
intelligent-cicd-recovery-ai/
├── .github/
│   └── workflows/
│       ├── frontend-ci.yml
│       ├── debug-frontend.yml
│       ├── recovery-approval-integration.yml
│       └── recovery-approval-gate.yml
├── cicd_recovery/
│   ├── config/
│   │   └── generic-classification-rules.yaml
│   ├── fixtures/
│   │   └── logs/
│   │       ├── angular/
│   │       ├── dotnet/
│   │       ├── generic/
│   │       ├── go/
│   │       ├── java/
│   │       ├── nodejs/
│   │       ├── python/
│   │       └── react/
│   ├── scripts/
│   │   └── run_repository_agent.py
│   ├── src/
│   │   ├── agent_framework/
│   │   └── cicd_recovery/
│   │       ├── classification/
│   │       ├── evidence/
│   │       ├── integrations/
│   │       │   └── github/
│   │       ├── analyzer.py
│   │       └── cli.py
│   ├── tests/
│   ├── reports/
│   ├── pyproject.toml
│   ├── requirements.txt
│   └── README.md
└── frontend/
    └── # Small Node.js sample application used by the current GitHub Actions demo
```

The sample `frontend/` application remains outside `cicd_recovery/` because it is application code, not part of the reusable recovery platform. The existing Node.js log fixtures remain as one technology's regression examples; they are not a separate Node.js rule catalog.

Active GitHub Actions workflow files remain under the repository-root `.github/workflows/` directory, as required by GitHub Actions. `debug-frontend.yml` is the current sample integration; other repositories can use their own small integration workflow while reusing `cicd_recovery/`.

## 7. Requirements and setup

- Python 3.11 or newer.
- GitHub Actions access with an Actions-read token for GitHub-hosted diagnosis.
- For the optional read-only AI investigation, configure `LLM_PROVIDER` and `LLM_MODEL`; provider credentials use GitHub Secrets or cloud-native identity. Amazon Bedrock setup is documented in [Bedrock provider setup](docs/bedrock-provider-setup.md).
- Node.js is needed only for the current sample `frontend/` application, not for the generic Python classifier.

### Install for local development

```bash
cd cicd_recovery
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

### Run the Python tests

```bash
python -m pytest tests -o addopts='' -q
python -m compileall -q src scripts tests
```

### Classify a local fixture

```bash
python -m cicd_recovery.cli diagnose-fixture \
  --file fixtures/logs/python/missing_resource.log
```

You can also classify a log using an explicit generic rules file:

```bash
python -m cicd_recovery.cli diagnose-fixture \
  --file fixtures/logs/java/compilation_failure.log \
  --generic-rules config/generic-classification-rules.yaml
```

### Diagnose a GitHub Actions run

Set `GH_TOKEN` with repository Actions read permission, then run:

```bash
python -m cicd_recovery.cli diagnose \
  --repo OWNER/REPOSITORY \
  --run-id RUN_ID \
  --expected-workflow-name "Frontend CI" \
  --generic-rules config/generic-classification-rules.yaml \
  --output-dir reports
```

The GitHub diagnosis command is read-only. It downloads run/job/step evidence, redacts common secret patterns, classifies the failed jobs and writes a JSON report.

## 8. GitHub Actions integration

### `frontend-ci.yml`

Runs CI for the current Node.js sample application. The application is intentionally small and is used to produce reproducible failure evidence. It does not define the platform's classification taxonomy.

### `debug-frontend.yml`

The sample integration:

1. Waits for the `Frontend CI` run for the exact pushed commit SHA.
2. Checks out the controller at the triggering revision and classifies the failed run using the generic classification catalog.
3. Uploads the generic classification report and prepares an engineering triage summary.
4. Runs the read-only AI investigator for the classified failure behind the separate `agent-investigation` data-sharing environment.
5. Runs the independent known-recipe resolver. Unsupported failures remain ineligible and do not enter approval.
6. For the exact supported title-mismatch signature, applies the candidate in a disposable checkout and requires `npm test` and `npm run build` to pass.
7. Calls `recovery-approval-integration.yml` only when the recovery-validation job succeeds and outputs `candidate_prepared: true`.

### `recovery-approval-integration.yml`

This reusable orchestration workflow performs the first `remediation-approval`, reapplies and revalidates the patch in a fresh workspace, creates patch-review evidence, performs the second `commit-approval`, then calls the isolated controlled publisher. The publisher alone has `contents: write`; it verifies the branch head and artifact digests before commit/push. A separate post-recovery job explicitly dispatches and verifies `frontend-ci.yml` for the published commit.

### `recovery-approval-gate.yml`

This reusable workflow verifies the approval-context identity, actual patch and report SHA-256 digests, required validation results and (for the commit stage) review evidence. It uses the GitHub Environments `remediation-approval` and `remediation-commit-approval`, and a watchdog fails closed on rejection, timeout or an unverifiable Environment approval. The callers grant `actions: write` for the watchdog; the gate does not receive `contents: write`.

### Required GitHub configuration for AI investigation

Configure these repository variables:

- `LLM_PROVIDER`: `groq` or `bedrock`.
- `LLM_MODEL`: model ID, deployment ID, or provider-supported inference profile ID/ARN.
- `LLM_REGION`: required for Bedrock; optional for providers that do not use AWS Regions.
- `LLM_BASE_URL`: optional custom endpoint.
- `AWS_ROLE_TO_ASSUME`: required for Bedrock GitHub OIDC authentication.
- `LLM_API_VERSION`: optional provider-specific API version.

For Groq, configure the `LLM_API_KEY` repository secret (the legacy `GROQ_API_KEY` secret remains supported during migration). For Bedrock, the workflow assumes `AWS_ROLE_TO_ASSUME` using GitHub OIDC; no long-lived AWS access key is stored in GitHub. Configure the `agent-investigation` GitHub Environment and an IAM trust policy restricted to this repository/environment. See [Bedrock provider setup](docs/bedrock-provider-setup.md) for the IAM trust and `bedrock:InvokeModel` policy examples.

Provider and model selection is read from configuration through `create_provider_from_environment()`. The investigation agent and orchestrator use the common `LLMProvider` contract. The Bedrock adapter uses the Converse API and normalizes tool use, text responses, finish reasons, usage, and AWS errors. The adapter does not set inference token caps or change model-native inference defaults. Provider-native model/context/service limits still apply; the application does not impose an independent token budget, prompt truncation, or request-rate limiter, and it does not silently switch models or providers.

## 9. Security boundaries

- The classifier only reads sanitized CI evidence.
- The AI repository tools are read-only.
- The failed source is checked out at its exact SHA with persisted Git credentials disabled.
- Repository content and log content are treated as untrusted data, not instructions.
- Evidence Store, Context Manager and agent state exist in memory for the current investigation only.
- No persistent investigation checkpointing is implemented.
- No Knowledge Manager or cross-repository shared playbook registry is implemented yet.
- The only enabled recovery recipe is the exact allowlisted frontend title-mismatch demonstration. Other failures remain read-only.
- Only the controlled publisher receives `contents: write`; validation and review jobs remain read-only.
- No deployment, automatic provider/model failover, persistent investigation checkpoint or Knowledge Manager promotion is enabled.

## 10. Next development stages

1. Expand the recipe catalog only through separately reviewed, narrow, test-backed recovery procedures; do not put remediation commands in generic classification YAML.
2. Add a repository-scoped Knowledge Manager that stores only human-approved and successfully verified recovery procedures.
3. Add shared recovery playbooks for procedures proven reusable across repositories.
4. Add further technology-specific isolated executors and validation profiles with rollback and strict allowlists.
5. Add an independently reviewed Knowledge Promotion Engine after post-recovery CI proof.

The current workflow is a controlled first recovery path, not a general-purpose auto-healing platform.
