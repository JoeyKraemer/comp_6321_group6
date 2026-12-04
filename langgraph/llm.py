"""Chat model selection. Switch with LLM_PROVIDER / LLM_MODEL in langgraph/.env."""

import settings


def build_llm():
    if settings.LLM_PROVIDER == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=settings.LLM_MODEL,
            base_url=settings.OLLAMA_BASE_URL,
            reasoning=settings.LLM_THINKING,
            temperature=0,
            num_ctx=8192,
            keep_alive="30m",
        )

    if settings.LLM_PROVIDER == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model=settings.LLM_MODEL,
            max_tokens=4096,
            output_config={"effort": settings.ANTHROPIC_EFFORT},
        )

    raise ValueError(
        f"Unknown LLM_PROVIDER {settings.LLM_PROVIDER!r}; use 'ollama' or 'anthropic'"
    )
