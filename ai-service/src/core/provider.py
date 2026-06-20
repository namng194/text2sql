"""Abstract provider interfaces (ports)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from langchain_core.language_models import BaseChatModel


class LLMProvider(ABC):
    """Port for LLM interactions."""

    @abstractmethod
    def get_chat_model(self) -> BaseChatModel:
        """Return a chat model instance for use with LangGraph."""
