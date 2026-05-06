"""Unit tests for the agent's tool functions and entrypoint payload contract.

We deliberately do NOT exercise the LLM, OTEL exporter, or AWS endpoints —
those are validated end-to-end by `agentcore deploy` + `agentcore invoke` and
the CloudWatch / Phoenix smoke checks. These tests run offline and stay fast.

The agent's container deps (strands, bedrock_agentcore, openinference,
opentelemetry-sdk) aren't installed in the dev venv, so we substitute minimal
fakes that preserve the public surface our code touches.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def agent_module(monkeypatch):
    # Drop any prior import of agent.py / its container deps.
    for name in list(sys.modules):
        if name == "agent" or name.startswith(
            ("strands", "bedrock_agentcore", "openinference", "opentelemetry")
        ):
            sys.modules.pop(name, None)

    # ---- strands ----
    strands = types.ModuleType("strands")

    def tool(fn):
        return fn

    class FakeAgent:
        def __init__(self, *_, **__):
            self.calls = []

        def __call__(self, prompt):
            self.calls.append(prompt)
            return types.SimpleNamespace(message=f"echo:{prompt}")

    strands.Agent = FakeAgent
    strands.tool = tool

    strands_models = types.ModuleType("strands.models")

    class FakeBedrockModel:
        def __init__(self, *, model_id):
            self.model_id = model_id

    strands_models.BedrockModel = FakeBedrockModel

    strands_telemetry = types.ModuleType("strands.telemetry")

    class FakeStrandsTelemetry:
        def __init__(self, tracer_provider=None):
            self.tracer_provider = tracer_provider

    strands_telemetry.StrandsTelemetry = FakeStrandsTelemetry

    # ---- bedrock_agentcore.runtime ----
    bac = types.ModuleType("bedrock_agentcore")
    bac_runtime = types.ModuleType("bedrock_agentcore.runtime")

    class FakeApp:
        def __init__(self):
            self._handler = None

        def entrypoint(self, fn):
            self._handler = fn
            return fn

        def run(self):  # pragma: no cover — production-only
            raise RuntimeError("FakeApp.run() must not run in tests")

    bac_runtime.BedrockAgentCoreApp = FakeApp

    # ---- opentelemetry ----
    otel = types.ModuleType("opentelemetry")
    otel_trace = types.ModuleType("opentelemetry.trace")
    otel_sdk = types.ModuleType("opentelemetry.sdk")
    otel_sdk_trace = types.ModuleType("opentelemetry.sdk.trace")

    class FakeProvider:
        def __init__(self):
            self.processors = []

        def add_span_processor(self, p):
            self.processors.append(p)

    _provider = FakeProvider()

    def get_tracer_provider():
        return _provider

    def set_tracer_provider(p):
        nonlocal _provider
        _provider = p

    otel_trace.get_tracer_provider = get_tracer_provider
    otel_trace.set_tracer_provider = set_tracer_provider
    otel_sdk_trace.TracerProvider = FakeProvider

    # ---- openinference ----
    oi = types.ModuleType("openinference")
    oi_instr = types.ModuleType("openinference.instrumentation")
    oi_strands = types.ModuleType("openinference.instrumentation.strands_agents")

    class FakeProcessor:
        pass

    oi_strands.StrandsAgentsToOpenInferenceProcessor = FakeProcessor

    for name, mod in [
        ("strands", strands),
        ("strands.models", strands_models),
        ("strands.telemetry", strands_telemetry),
        ("bedrock_agentcore", bac),
        ("bedrock_agentcore.runtime", bac_runtime),
        ("opentelemetry", otel),
        ("opentelemetry.trace", otel_trace),
        ("opentelemetry.sdk", otel_sdk),
        ("opentelemetry.sdk.trace", otel_sdk_trace),
        ("openinference", oi),
        ("openinference.instrumentation", oi_instr),
        ("openinference.instrumentation.strands_agents", oi_strands),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)

    monkeypatch.syspath_prepend(str(PROJECT_ROOT))
    module = importlib.import_module("agent")
    yield module


def test_word_count_simple(agent_module):
    assert agent_module.word_count("hello brave new world") == 4
    assert agent_module.word_count("") == 0
    assert agent_module.word_count("   spaced   out   ") == 2


def test_reverse_string(agent_module):
    assert agent_module.reverse_string("abc") == "cba"
    assert agent_module.reverse_string("") == ""
    assert agent_module.reverse_string("racecar") == "racecar"


def test_invoke_returns_result_for_prompt(agent_module):
    out = agent_module.invoke({"prompt": "ping"})
    assert out == {"result": "echo:ping"}


def test_invoke_accepts_input_alias(agent_module):
    out = agent_module.invoke({"input": "ping"})
    assert out == {"result": "echo:ping"}


def test_invoke_missing_prompt_returns_error(agent_module):
    out = agent_module.invoke({})
    assert "error" in out


def test_telemetry_installs_openinference_processor(agent_module):
    # configure_telemetry() ran at import; the (fake) global provider should
    # carry exactly one OpenInference span processor.
    from openinference.instrumentation.strands_agents import (
        StrandsAgentsToOpenInferenceProcessor,
    )
    from opentelemetry import trace as trace_api

    provider = trace_api.get_tracer_provider()
    assert any(isinstance(p, StrandsAgentsToOpenInferenceProcessor) for p in provider.processors)
