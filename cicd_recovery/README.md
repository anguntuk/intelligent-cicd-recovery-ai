# Intelligent CI/CD Failure Recovery

A reusable CI/CD failure analysis platform. The current implementation focuses on a **language-independent generic failure classifier** and a **read-only AI investigation** for failed workflows. Recovery automation, the Knowledge Manager, and shared recovery playbooks are planned stages and are not enabled by this classification workflow.

## 1. Current objectives

The platform is designed to be copied into different application repositories and classify failures across languages, frameworks, build tools and infrastructure technologies.

The current stage provides:

- Generic failure categories that are independent of a specific programming language.
- A common signal-normalization layer that recognizes different technology-specific error spellings.
- A YAML catalog containing classification signals and category rules only.
- A GitHub Actions integration that classifies failed jobs and prepares a read-only AI investigation.
- A read-only repository agent that investigates source files and workflow evidence.

The current stage does **not** execute remediation, request recovery approval, commit, push, or retry CI.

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
Read-only Agentic AI investigation
          |
          v
Advisory diagnosis for engineering review
```

The classifier answers **what kind of failure signal was observed**. It does not claim to have proven the root cause and does not select or authorize a fix.

### Component responsibilities

| Component | Responsibility |
|---|---|
| `classification/normalizer.py` | Maps different log/error spellings into shared technology-neutral signals. |
| `classification/rule_loader.py` | Loads and validates the generic classification catalog. |
| `classification/classifier.py` | Matches normalized signals to the highest-priority applicable category. |
| `classification/models.py` | Defines the shared category, signal, evidence and result contracts. |
| `analyzer.py` | Redacts logs, runs classification, and builds the analysis/report objects. |
| `integrations/github/` | Reads GitHub Actions run, job and log information. |
| `agent_framework/` | Provides the read-only LLM orchestration, provider integration, tools, temporary evidence store and context manager. |
| `scripts/run_repository_agent.py` | Starts the read-only repository investigation from a classification report. |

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

## 5. Current recovery and investigation behavior

The Generic Failure Classification Controller is now the sole classification path. The old Node.js/npm rule catalog and its rule-driven title-mismatch remediation path have been removed.

Until the Repository Knowledge Manager and Shared Recovery Playbooks are implemented, failed jobs are routed to a **read-only AI investigation** after generic classification. This is deliberate: a generic category alone is not a safe recovery procedure.

The AI investigation:

- Receives the failed job context, sanitized log excerpt, generic category and normalized signals.
- Checks out the exact failed source commit without persisted Git credentials.
- Uses read-only repository tools to list files, search source and inspect files.
- Keeps its Evidence Store and Context Manager temporary and in-memory for that investigation.
- Produces an advisory diagnosis and recommended engineering steps.
- Cannot modify files, execute shell remediation, request recovery approval, commit, push, or retry CI.

The `agent-investigation` GitHub Environment is a separate data-sharing gate for exposing repository evidence to the external LLM provider. It is not approval to remediate the application.

## 6. Repository layout

```text
intelligent-cicd-recovery-ai/
├── .github/
│   └── workflows/
│       ├── frontend-ci.yml
│       └── debug-frontend.yml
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
- Groq API key and configured Groq model for the optional read-only AI investigation.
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
2. Checks out the controller at the triggering revision.
3. Installs the portable Python package.
4. Runs generic failure classification using `config/generic-classification-rules.yaml`.
5. Uploads the classification report.
6. Prepares an engineering triage summary.
7. Checks out the exact failed source commit read-only and runs the AI investigator behind the `agent-investigation` data-sharing environment.
8. Uploads the advisory AI investigation report.

There are no remediation approval jobs, remediation execution jobs, commit/push jobs, or post-remediation CI retry jobs in this classification-focused workflow.

### Required GitHub configuration for AI investigation

Configure:

- Repository secret: `GROQ_API_KEY`.
- Repository variable: `GROQ_MODEL` (for example, a Groq-supported model ID).
- GitHub Environment: `agent-investigation`, with its required reviewers/data-sharing protections as appropriate.

The Groq provider adapter obtains the model ID from configuration. Token usage is reported per investigation when the provider supplies it. Provider-native rate limits and context limits still apply; the application does not impose an independent token budget or model-switching policy.

## 9. Security boundaries

- The classifier only reads sanitized CI evidence.
- The AI repository tools are read-only.
- The failed source is checked out at its exact SHA with persisted Git credentials disabled.
- Repository content and log content are treated as untrusted data, not instructions.
- Evidence Store, Context Manager and agent state exist in memory for the current investigation only.
- No persistent investigation checkpointing is implemented.
- No Knowledge Manager or cross-repository shared playbook registry is implemented yet.
- No automated remediation, approval, commit, push, deployment or CI retry is enabled by this phase.

## 10. Planned development stages

1. Complete and validate the language-independent failure taxonomy with fixtures from multiple technologies.
2. Add a technology-neutral diagnostic contract and routing interface.
3. Implement a repository-scoped Knowledge Manager that stores only human-approved and successfully verified recovery procedures.
4. Add shared recovery playbooks for procedures proven reusable across repositories.
5. Build generic recovery controllers, isolated execution, validation and rollback.
6. Integrate human approval, controlled publishing and exact post-recovery CI verification.
7. Add a scheduled Knowledge Promotion Engine to generalize approved repository knowledge into shared playbooks through review and cross-project validation.

The order is intentional: classification is the common contract that the later knowledge and recovery components will consume.
