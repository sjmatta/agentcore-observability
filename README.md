# Strands on AgentCore Runtime — Observability Swap PoC

Goal: prove that a Strands agent on **Bedrock AgentCore Runtime** can ship to
**AgentCore Observability** out of the box, and that swapping to a third-party
OTel backend (Arize Phoenix, AX, Fiddler, Langfuse, Datadog, etc.) is a
**configuration change**, not a code change.

We do this twice with the same agent code:

| Phase | Backend | What changes |
|---|---|---|
| **A** | AgentCore Observability (CloudWatch GenAI dashboard, `aws/spans`) | nothing — toolkit auto-bakes ADOT, runtime auto-injects OTEL env vars |
| **B** | Self-hosted Arize Phoenix on Fargate | three env vars at deploy time |

## Layout

```
agent.py               Strands agent + (optional) OpenInference enrichment
requirements.txt       Container deps (toolkit auto-adds aws-opentelemetry-distro)
.bedrock_agentcore.yaml  agentcore-cli config (committed)
infra/                 CDK stack: Phoenix on Fargate behind a public ALB
tests/                 Offline pytest suite for the agent module
scripts/               Helpers for invoke + log queries
```

## Prerequisites

- AWS credentials with admin or equivalent (we use SSO)
- `us-east-1` region
- Bedrock model access for the chosen Claude inference profile (default
  `us.anthropic.claude-haiku-4-5-20251001-v1:0`)
- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/)
- Docker is **not** required — CodeBuild builds the ARM64 image in the cloud

## The minimum code for AgentCore Observability

The toolkit's auto-generated Dockerfile installs `aws-opentelemetry-distro`
and launches the container with `opentelemetry-instrument python -m agent`.
The runtime injects every OTEL env var the distro needs (endpoint, headers,
log group, service name). So a **vanilla** Strands agent with built-in
AgentCore Observability is just:

```python
# agent.py — minimum required for AgentCore Observability
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent

app = BedrockAgentCoreApp()
agent = Agent()  # uses default Bedrock model

@app.entrypoint
def invoke(payload: dict) -> dict:
    return {"result": str(agent(payload["prompt"]).message)}

if __name__ == "__main__":
    app.run()
```

That's it. Spans appear in CloudWatch Logs `aws/spans` and the GenAI
Observability dashboard with no OTEL imports, no provider setup, and no
exporter configuration. The toolkit + runtime do all of it.

### Optional enrichment: OpenInference semantic conventions

Strands' native OTEL spans don't carry `gen_ai.*` / OpenInference semantic
conventions. Adding [`openinference-instrumentation-strands-agents`][oiss]
rewrites them in place — identical pipeline, richer attributes:

```python
from openinference.instrumentation.strands_agents import (
    StrandsAgentsToOpenInferenceProcessor,
)
from opentelemetry import trace as trace_api
from strands.telemetry import StrandsTelemetry

# Hook into the ADOT-installed global tracer provider; do NOT create a new one.
provider = trace_api.get_tracer_provider()
StrandsTelemetry(tracer_provider=provider)
provider.add_span_processor(StrandsAgentsToOpenInferenceProcessor())
```

Plus one line in `requirements.txt`:

```
openinference-instrumentation-strands-agents>=0.1.2
```

This repo's [`agent.py`](./agent.py) ships with the OpenInference layer so the
PoC produces semantically-rich spans regardless of which backend they end up
in.

[oiss]: https://pypi.org/project/openinference-instrumentation-strands-agents/

## Quickstart

```bash
uv sync                                                # dev deps
uv run pytest                                          # offline tests

# One-time: enable CloudWatch Transaction Search so spans land in aws/spans
./scripts/enable-transaction-search.sh

# Phase A — deploy with built-in AgentCore Observability
uv run agentcore configure -e agent.py -n strands_demo_runtime -r us-east-1 \
    --disable-memory --non-interactive --protocol HTTP --deployment-type container
uv run agentcore deploy --auto-update-on-conflict
uv run agentcore invoke '{"prompt": "How many words in '\''hello brave new world'\''?"}'

# Then verify spans are flowing into AgentCore Observability:
./scripts/check-aws-spans.sh
```

For Phase B see [Swapping to Phoenix](#phase-b-swap-to-self-hosted-phoenix).

## Phase A proof: spans in AgentCore Observability

`./scripts/check-aws-spans.sh` runs a CloudWatch Logs Insights query against
`aws/spans` filtered by `service.name=strands_demo_runtime.DEFAULT`. A
non-empty result is the proof — those spans are exactly what the
**CloudWatch GenAI Observability dashboard** ingests for the AgentCore tab.

What we observed during the run that produced this README — 30 spans matched
in a 10-minute window, broken down by `openinference.span.kind`:

| `openinference.span.kind` | Count | Example span name |
|---|---:|---|
| `AGENT` | 2 | `invoke_agent Strands Agents` |
| `LLM` | 6 | `chat` (Bedrock Claude Haiku) |
| `TOOL` | 3 | `execute_tool reverse_string` |
| `CHAIN` | 19 | `POST /invocations`, `Bedrock Runtime.CountTokens`, `execute_event_loop_cycle` |

Resource attributes on every span: `cloud.platform=aws_bedrock_agentcore`,
`aws.service.type=gen_ai_agent`, `service.name=strands_demo_runtime.DEFAULT`,
`telemetry.auto.version=0.12.2-aws` — all set by the runtime + ADOT distro
without any code-side configuration.

## Phase B: swap to self-hosted Phoenix

The Phoenix Fargate stack (in `infra/`) deploys
[`arizephoenix/phoenix:latest`](https://hub.docker.com/r/arizephoenix/phoenix)
behind a public ALB on port 6006.

```bash
# Bootstrap once per account/region if you haven't
uv run npx -y aws-cdk@latest bootstrap

# Deploy Phoenix
uv run npx -y aws-cdk@latest deploy PhoenixCollector --require-approval never
# Note the PhoenixOtlpEndpoint output — used below.
```

### The minimum config to redirect tracing to Phoenix

No code change. Three env vars on the runtime, applied via
`agentcore deploy --env`:

```bash
PHOENIX_BASE=$(aws cloudformation describe-stacks --stack-name PhoenixCollector \
    --query "Stacks[0].Outputs[?OutputKey=='PhoenixUrl'].OutputValue" --output text)

uv run agentcore deploy --auto-update-on-conflict \
    --env DISABLE_ADOT_OBSERVABILITY=true \
    --env OTEL_EXPORTER_OTLP_ENDPOINT="${PHOENIX_BASE}" \
    --env OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
```

What each var does:

| Var | Effect |
|---|---|
| `DISABLE_ADOT_OBSERVABILITY=true` | Tells AgentCore Runtime to **not** inject its default ADOT env vars. Prevents traces from continuing to flow to AgentCore Observability. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Standard OTLP env var. ADOT is still in the image; it just exports somewhere else now. |
| `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf` | Phoenix's OTLP collector speaks HTTP, not gRPC. |

### Phase B proof

Two checks demonstrate the swap:

```bash
# 1. New spans should appear in Phoenix
./scripts/check-phoenix.sh

# 2. New spans should STOP appearing in aws/spans after the redeploy
CUTOVER=$(cat /tmp/phase-b-cutover-ts.txt)
aws logs filter-log-events --log-group-name aws/spans \
    --filter-pattern '"strands_demo_runtime"' \
    --start-time ${CUTOVER}000 --query 'length(events)' --output text
# → 0
```

What we observed in the same run as Phase A, after redeploy:

| | aws/spans (before swap) | aws/spans (after swap) | Phoenix (after swap) |
|---|---:|---:|---:|
| Total spans | 30+ | **0** | **142** |
| AGENT | 2 | 0 | **5** |
| LLM | 6 | 0 | **10** |
| TOOL | 3 | 0 | **5** |
| CHAIN | 19 | 0 | **122** |

The Phoenix UI (`$PHOENIX_BASE` in a browser) shows the same trace tree
your CloudWatch GenAI dashboard showed, just rendered by Phoenix —
identical span kinds, identical OpenInference attributes, no code change.

## Evidence

Sanitized span samples captured during this run live under
[`docs/evidence/`](./docs/evidence). Account ID, runtime hash, access keys,
session IDs, and the Phoenix ALB DNS were all rewritten with placeholders;
trace IDs / span IDs / timestamps are kept verbatim because they aren't
sensitive and let you correlate spans within the captured tree.

### Phase A — `aws/spans` (a `TOOL` span)

[`docs/evidence/aws-spans-tool.json`](./docs/evidence/aws-spans-tool.json) — excerpt:

```json
{
  "resource": {
    "attributes": {
      "service.name": "strands_demo_runtime.DEFAULT",
      "cloud.platform": "aws_bedrock_agentcore",
      "aws.service.type": "gen_ai_agent",
      "telemetry.auto.version": "0.12.2-aws",
      "cloud.resource_id": "arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/strands_demo_runtime-XXXXXXXXX/runtime-endpoint/DEFAULT:DEFAULT"
    }
  },
  "name": "execute_tool reverse_string",
  "kind": "INTERNAL",
  "attributes": {
    "openinference.span.kind": "TOOL",
    "gen_ai.tool.name": "reverse_string",
    "gen_ai.tool.description": "Return `text` reversed character-by-character.",
    "tool.parameters": "{\"text\": \"tx-active-1\"}",
    "tool.call_id": "tooluse_Iy0tP0iIiPAp6xQ3yhML12"
  }
}
```

The runtime + ADOT distro put the resource attributes in for free; the
`openinference.span.kind` and the `gen_ai.tool.*` attributes come from the
`StrandsAgentsToOpenInferenceProcessor` we added in `agent.py`.

### Phase B — Phoenix (the corresponding `AGENT` span)

[`docs/evidence/phoenix-spans-by-kind.json`](./docs/evidence/phoenix-spans-by-kind.json) — excerpt:

```json
{
  "name": "invoke_agent Strands Agents",
  "span_kind": "AGENT",
  "status_code": "OK",
  "attributes": {
    "input.value": "Reverse 'phase-b-5-phoenix-target'",
    "output.value": "The reversed string is: **tegrat-xineohp-5-b-esahp**\n",
    "metadata.gen_ai.system": "strands-agents",
    "metadata.gen_ai.agent.name": "Strands Agents",
    "metadata.gen_ai.usage.input_tokens": 10015,
    "metadata.gen_ai.usage.output_tokens": 428,
    "llm.model_name": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "llm.tools.0.tool.name": "word_count",
    "llm.tools.1.tool.name": "reverse_string"
  }
}
```

Same agent code, same OpenInference processor — just exporting through OTLP
HTTP to Phoenix's `/v1/traces` instead of through ADOT's CloudWatch pipeline.

### Verifying the cutover

The `aws/spans` log group received zero events for
`service.name=strands_demo_runtime.DEFAULT` after the Phase B redeploy
timestamp:

```bash
$ aws logs filter-log-events --log-group-name aws/spans \
    --filter-pattern '"strands_demo_runtime"' \
    --start-time ${CUTOVER}000 --query 'length(events)' --output text
0
```

Phoenix received 142 spans for the same workload (5 AGENT, 10 LLM, 5 TOOL,
122 CHAIN). Full breakdown is in the **Phase B proof** table above; the raw
JSON for one span of each kind is in
[`docs/evidence/phoenix-spans-by-kind.json`](./docs/evidence/phoenix-spans-by-kind.json).

## Onboarding any other OTel backend

The same shape works for AX, Fiddler, Langfuse, Datadog, etc.:

```bash
agentcore deploy --auto-update-on-conflict \
    --env DISABLE_ADOT_OBSERVABILITY=true \
    --env OTEL_EXPORTER_OTLP_ENDPOINT=<vendor endpoint> \
    --env OTEL_EXPORTER_OTLP_HEADERS="api-key=...,..." \
    --env OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf  # or grpc, depending on vendor
```

That's the whole onboarding diff for moving Strands-on-AgentCore agents to a
new observability vendor.

## Cleanup

```bash
uv run agentcore destroy --force         # tears down runtime + ECR + roles
uv run npx -y aws-cdk@latest destroy PhoenixCollector --force
```

Optional: revert Transaction Search if you don't want span ingestion:

```bash
aws xray update-trace-segment-destination --destination XRay --region us-east-1
```
