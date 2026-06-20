from __future__ import annotations

import logging

import boto3
from langchain_aws import ChatBedrock
from langchain_core.language_models import BaseChatModel

from src.core.provider import LLMProvider
from src.providers.loader import provider

logger = logging.getLogger(__name__)


@provider("bedrock_llm")
class BedrockLLMProvider(LLMProvider):
    """AWS Bedrock implementation of LLMProvider."""

    def __init__(self, config) -> None:
        client = boto3.client(
            service_name="bedrock-runtime",
            region_name=config.region,
            aws_access_key_id=config.access_key_id or None,
            aws_secret_access_key=config.secret_access_key or None,
            aws_session_token=config.session_token or None,
        )
        self._model = ChatBedrock(
            model_id=config.model_id,
            client=client,
            model_kwargs={
                "temperature": 0.0,
                "top_p": 1.0,
                "max_tokens": 8192,
            },
        )
        logger.info("BedrockLLMProvider initialized with model=%s", config.model_id)

    def get_chat_model(self) -> BaseChatModel:
        return self._model
