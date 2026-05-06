"""Strands agent wrapped for Amazon Bedrock AgentCore Runtime.

Observability:
    - Container is launched with `opentelemetry-instrument` (see Dockerfile),
      which lets `aws-opentelemetry-distro` configure the global tracer
      provider with the AWS/X-Ray exporters wired by the runtime.
    - We bind Strands' telemetry to that global provider (rather than
      letting it install its own), then attach OpenInference's span
      processor so Strands spans are rewritten with OpenInference /
      `gen_ai.*` semantic conventions before export.
"""

from __future__ import annotations

import logging
import os

import opentelemetry.trace as trace_api
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from openinference.instrumentation.strands_agents import (
    StrandsAgentsToOpenInferenceProcessor,
)
from opentelemetry.sdk.trace import TracerProvider as SDKTracerProvider
from strands import Agent, tool
from strands.models import BedrockModel
from strands.telemetry import StrandsTelemetry

DEFAULT_MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
SYSTEM_PROMPT = (
    "You are a precise text-utility assistant. When the user asks about "
    "properties of a string (word count, reversal, etc.), call the "
    "appropriate tool exactly once and answer with the tool's result. "
    "Otherwise answer briefly and directly."
)

logger = logging.getLogger(__name__)


@tool
def word_count(text: str) -> int:
    """Count whitespace-separated words in `text`."""
    return len(text.split())


@tool
def reverse_string(text: str) -> str:
    """Return `text` reversed character-by-character."""
    return text[::-1]


def configure_telemetry() -> None:
    """Bind Strands telemetry to the ADOT-managed global tracer provider and
    install the OpenInference span processor.

    Order matters: `StrandsAgentsToOpenInferenceProcessor` mutates spans in
    place, so it must run *before* any exporter that consumes them. ADOT's
    `BatchSpanProcessor` is registered by `opentelemetry-instrument` at
    process start, so by the time we add the OpenInference processor here
    it sits earlier in the per-span pipeline within Strands' tracer.
    """
    provider = trace_api.get_tracer_provider()
    if not isinstance(provider, SDKTracerProvider):
        # `opentelemetry-instrument` should have set an SDK provider already.
        # If it didn't (e.g. running under plain `python agent.py` for local
        # testing), fall back to creating one so spans are still produced.
        logger.warning(
            "Global tracer provider is %s; installing a fresh SDK provider.",
            type(provider).__name__,
        )
        provider = SDKTracerProvider()
        trace_api.set_tracer_provider(provider)

    StrandsTelemetry(tracer_provider=provider)
    provider.add_span_processor(StrandsAgentsToOpenInferenceProcessor())


def build_agent(model_id: str | None = None) -> Agent:
    """Construct the Strands agent. Factored out so tests can swap the model."""
    return Agent(
        model=BedrockModel(model_id=model_id or os.environ.get("MODEL_ID", DEFAULT_MODEL_ID)),
        system_prompt=SYSTEM_PROMPT,
        tools=[word_count, reverse_string],
    )


configure_telemetry()
app = BedrockAgentCoreApp()
_agent = build_agent()


@app.entrypoint
def invoke(payload: dict) -> dict:
    prompt = payload.get("prompt") or payload.get("input") or ""
    if not prompt:
        return {"error": "missing 'prompt' in payload"}
    result = _agent(prompt)
    return {"result": str(result.message)}


if __name__ == "__main__":
    app.run()
