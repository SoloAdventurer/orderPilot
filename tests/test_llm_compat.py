from types import SimpleNamespace

import pytest

from app.agent.llm import AnthropicLLM, OpenAICompatLLM, _to_openai_messages, make_llm


def test_make_llm_picks_adapter_by_prefix():
    assert isinstance(make_llm("claude-haiku-4-5"), AnthropicLLM)
    assert make_llm("gemini-3.8-flash").key_env == "GEMINI_API_KEY"
    assert make_llm("deepseek-flash").key_env == "DEEPSEEK_API_KEY"
    with pytest.raises(ValueError):
        make_llm("gpt-unknown")


def test_anthropic_blocks_translate_to_openai_messages():
    messages = [
        {"role": "user", "content": "Where is ORD-1001?"},
        {"role": "assistant", "content": [
            {"type": "reasoning", "text": "look it up"},
            {"type": "text", "text": "Checking."},
            {"type": "tool_use", "id": "t1", "name": "get_order", "input": {"order_id": "ORD-1001"},
             "extra_content": {"google": {"thought_signature": "sig"}}},
        ]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "{}", "is_error": False}]},
    ]
    out = _to_openai_messages("SYS", messages)
    assert out[0] == {"role": "system", "content": "SYS"}
    assert out[1] == {"role": "user", "content": "Where is ORD-1001?"}
    assistant = out[2]
    assert assistant["content"] == "Checking."
    assert assistant["reasoning_content"] == "look it up"
    call = assistant["tool_calls"][0]
    assert call["function"] == {"name": "get_order", "arguments": '{"order_id": "ORD-1001"}'}
    assert call["extra_content"] == {"google": {"thought_signature": "sig"}}
    assert out[3] == {"role": "tool", "tool_call_id": "t1", "content": "{}"}


class _FakeMessage:
    def __init__(self, data):
        self._data = data

    def model_dump(self):
        return self._data


def _fake_client(message, finish_reason):
    resp = SimpleNamespace(
        choices=[SimpleNamespace(message=_FakeMessage(message), finish_reason=finish_reason)],
        model="deepseek-flash",
        usage=SimpleNamespace(prompt_tokens=50, completion_tokens=7),
    )
    create = lambda **kwargs: resp  # noqa: E731
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_openai_response_becomes_anthropic_blocks():
    llm = OpenAICompatLLM("deepseek-flash")
    llm._client = _fake_client({
        "content": None,
        "reasoning_content": "need the order",
        "tool_calls": [{"id": "c1", "function": {"name": "get_order", "arguments": '{"order_id": "ORD-1001"}'}},
                       {"id": None, "function": {"name": "finish", "arguments": "not json"}}],
    }, "tool_calls")
    resp = llm.complete("SYS", [{"role": "user", "content": "hi"}], [])
    assert resp.stop_reason == "tool_use"
    assert resp.content[0] == {"type": "reasoning", "text": "need the order"}
    assert resp.tool_calls[0] == {"id": "c1", "name": "get_order", "input": {"order_id": "ORD-1001"}}
    assert resp.tool_calls[1]["id"].startswith("call_") and resp.tool_calls[1]["input"] == {}
    assert (resp.input_tokens, resp.output_tokens) == (50, 7)


def test_missing_key_is_llm_error(monkeypatch):
    from app.agent.llm import LLMError

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError) as exc:
        OpenAICompatLLM("gemini-3.8-flash").complete("SYS", [{"role": "user", "content": "hi"}], [])
    assert exc.value.kind == "auth"
