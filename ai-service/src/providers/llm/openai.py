from __future__ import annotations

import logging

from langchain_openai import ChatOpenAI
from langchain_core.language_models import BaseChatModel

from src.core.provider import LLMProvider
from src.providers.loader import provider

logger = logging.getLogger(__name__)


@provider("openai_llm")
class OpenAILLMProvider(LLMProvider):
    """OpenAI-compatible LLM provider (works with local LLMs like Ollama, vLLM, etc.)."""

    def __init__(self, config) -> None:
        self._model = ChatOpenAI(
            model=config.model_name,
            openai_api_base=config.api_base,
            openai_api_key=config.api_key,
            temperature=0.0,
            top_p=1.0,
            max_tokens=8192,
        )
        logger.info(
            "OpenAILLMProvider initialized with model=%s, base=%s",
            config.model_name,
            config.api_base,
        )

    def get_chat_model(self) -> BaseChatModel:
        return self._model
