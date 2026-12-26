# Amazon Bedrock provider setup

The investigation agent supports Amazon Bedrock through the provider-neutral
`LLMProvider` contract and the Bedrock Runtime `Converse` API. Provider/model
selection is configuration-driven; the investigation agent and orchestrator do
not need provider-specific changes.

## GitHub repository variables

Configure these under **Settings → Secrets and variables → Actions → Variables**:

| Variable | Example | Required |
|---|---|---|
| `LLM_PROVIDER` | `bedrock` | Yes |
| `LLM_MODEL` | `amazon.nova-lite-v1:0` or an inference profile ID/ARN | Yes |
| `LLM_REGION` | `us-east-1` | Yes |
| `AWS_ROLE_TO_ASSUME` | `arn:aws:iam::123456789012:role/github-actions-bedrock-investigation` | Yes for GitHub OIDC |
| `LLM_BASE_URL` | Leave empty for the AWS regional endpoint | No |
| `LLM_API_VERSION` | Not used by Bedrock Converse | No |
| `LLM_TIMEOUT_SECONDS` | `120` | No; defaults to 120 seconds |

`LLM_MODEL` must identify a Bedrock model, inference profile, provisioned
throughput ARN, or other resource supported by Converse in the selected Region.
The selected model must support the Converse API and tool use because the
repository investigation agent invokes read-only tools.

## Authentication from GitHub Actions

The workflow uses GitHub OIDC to assume an AWS IAM role. No long-lived AWS
access key or Bedrock API key is required in GitHub Secrets.

The investigation job has `id-token: write`, which allows it to request a GitHub
OIDC token. It does not itself grant AWS access. The configured IAM role trust
policy must trust this repository and the `agent-investigation` GitHub
Environment used by the job.

Example trust policy. Replace the account/repository values with your own and
confirm the exact OIDC `sub` value for your repository before applying it:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
          "token.actions.githubusercontent.com:sub": "repo:OWNER/REPOSITORY:environment:agent-investigation"
        }
      }
    }
  ]
}
```

Attach a least-privilege permissions policy to that role. Converse requests
require `bedrock:InvokeModel`. Scope resources to the exact model or inference
profile ARNs used by your repository and Region:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeConfiguredBedrockModel",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": [
        "arn:aws:bedrock:REGION::foundation-model/MODEL_ID",
        "arn:aws:bedrock:REGION:ACCOUNT_ID:inference-profile/INFERENCE_PROFILE_ID"
      ]
    }
  ]
}
```

Remove the resource ARN form that does not apply and substitute the actual
resource ARN. Do not use `Resource: "*"` for production unless your account's
model/inference-profile policy design explicitly requires it.

## Local execution

Use the normal AWS SDK credential chain (for example, an AWS profile, an
assumed role, or workload identity). Then set:

```bash
export LLM_PROVIDER=bedrock
export LLM_MODEL='amazon.nova-lite-v1:0'
export LLM_REGION='us-east-1'

cd cicd_recovery
python -m pip install '.[bedrock]'
python scripts/run_repository_agent.py
```

The provider uses `boto3` and `bedrock-runtime.converse`. It maps system/user/
assistant/tool messages and tool schemas to the Converse format, then normalizes
text, tool calls, finish reason, and token usage back into the shared agent
contract.

## Provider-neutral behaviour

- No `inferenceConfig` is sent, so this adapter does not set a `maxTokens` cap,
  truncate prompts, or override model inference defaults.
- No application-level RPM, TPM, or concurrency limiter is introduced.
- AWS credentials are obtained through the standard AWS credential chain.
- AWS errors are normalized into the existing provider-neutral error contract.
- Temporary throttling/availability errors can be handled by the existing common
  `ResilientLLMProvider`; account quota, authentication, authorization, and
  invalid-request errors remain explicit failures.
- The provider is not automatically switched to another model or vendor.

## Validation

The Bedrock adapter tests use a fake Bedrock Runtime client. They validate
Converse request mapping, tool-use/tool-result round trips, token usage, finish
reasons, and AWS error normalization without making live AWS calls. A live
smoke test still requires an enabled Bedrock model, correct Region, IAM role
trust, and `bedrock:InvokeModel` permission.
