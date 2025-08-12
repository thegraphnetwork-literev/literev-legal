"""Classes for augmentation with Hactar embeddings."""

from __future__ import annotations

import json
import logging

from hashlib import sha256
from http.client import RemoteDisconnected
from typing import cast

import backoff
import numpy as np
import requests

from django.conf import settings
from pydantic import BaseModel
from rago.augmented import OpenAIAug as _RagoOpenAIAug
from rago.augmented.base import AugmentedBase, EmbeddingType
from rago.generation.base import GenerationBase
from requests.exceptions import ConnectionError, RequestException
from typeguard import typechecked
from urllib3.exceptions import IncompleteRead

logger = logging.getLogger(__name__)

HACTAR_VERIFY_SSL = settings.HACTAR_VERIFY_SSL
REQUEST_TIMEOUT_S: int = 120


class HactarConnectionHelper:
    def check_hactar_api_connection(
        self,
        base_url: str,
        headers: dict,
        verify_ssl: bool = True,
    ) -> None:
        """Test the connection to Hactar API."""
        try:
            response = requests.get(
                f"{base_url}/models",
                headers=headers,
                verify=verify_ssl,
                timeout=REQUEST_TIMEOUT_S,
            )
            response.raise_for_status()
        except requests.exceptions.RequestException as e:
            raise ValueError(f"Failed to connect to Hactar API: {e}")


@typechecked
class HactarAug(HactarConnectionHelper, AugmentedBase):
    """Class for augmentation with Hactar embeddings."""

    default_model_name = "mxbai-embed-large:latest"
    default_top_k = 3
    api_base_url = "https://hactar.unige.ch"

    def _setup(self) -> None:
        """Set up connection with initial parameters."""

        if not self.api_key:
            raise ValueError("API key for Hactar is required.")

        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        # Test connection
        self.check_hactar_api_connection(
            self.api_base_url,
            self.headers,
            verify_ssl=HACTAR_VERIFY_SSL,
        )

    def get_embedding(self, content: list[str]) -> EmbeddingType:
        """Retrieve embeddings from Hactar in fixed-size batches to avoid 413s."""
        cache_key = sha256("".join(content).encode("utf-8")).hexdigest()
        cached = self._get_cache(cache_key)
        if cached is not None:
            return cast(EmbeddingType, cached)

        if not content:
            return np.empty((0, 0), dtype=np.float32)

        url = f"{self.api_base_url}/ollama/api/embed"
        batch_size: int = 64

        logger.info(
            "Requesting embeddings from Hactar... (batch_size=%s)", batch_size
        )

        chunks_vecs: list[np.ndarray] = []
        for i in range(0, len(content), batch_size):
            inputs = content[i : i + batch_size]
            resp = requests.post(
                url,
                headers=self.headers,
                json={"model": self.model_name, "input": inputs},
                verify=HACTAR_VERIFY_SSL,
                timeout=REQUEST_TIMEOUT_S,
            )
            resp.raise_for_status()
            payload = resp.json()
            if "embeddings" not in payload:
                raise ValueError(f"Unexpected API response format: {payload}")

            arr = np.array(payload["embeddings"], dtype=np.float32)
            if arr.ndim == 1:
                arr = arr.reshape(1, -1)
            chunks_vecs.append(arr)

        result = (
            np.vstack(chunks_vecs)
            if chunks_vecs
            else np.empty((0, 0), dtype=np.float32)
        )
        self._save_cache(cache_key, result)
        return result

    def search(
        self, query: str, documents: list[str], top_k: int = 0
    ) -> list[str]:
        """Search an encoded query into vector database."""
        if not hasattr(self, "db") or not self.db:
            raise Exception("Vector database (db) is not initialized.")

        document_encoded = self.get_embedding(documents)
        query_encoded = self.get_embedding([query])
        top_k = top_k or self.top_k or self.default_top_k or 1

        self.db.embed(document_encoded)
        scores, indices = self.db.search(query_encoded, top_k=top_k)

        self.logs["indices"] = indices
        self.logs["scores"] = scores
        self.logs["search_params"] = {
            "query_encoded": query_encoded,
            "top_k": top_k,
        }

        logger.info(f"Confidence : {scores}")
        retrieved_docs = [documents[i] for i in indices if i >= 0]

        return retrieved_docs


@typechecked
class HactarGen(HactarConnectionHelper, GenerationBase):
    """API endpoint generation model for text generation."""

    default_model_name = "mistral-small3.1:24b"
    api_base_url = "https://hactar.unige.ch"
    default_api_params = {
        "top_p": 1.0,
        "frequency_penalty": 0.0,
        "presence_penalty": 0.0,
    }

    def _setup(self) -> None:
        """Set up connection with initial parameters."""
        if not self.api_key:
            raise ValueError("API key for Hactar is required.")

        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        self.check_hactar_api_connection(
            self.api_base_url,
            self.headers,
            verify_ssl=HACTAR_VERIFY_SSL,
        )

    def generate(self, query: str, context: list[str]) -> str | BaseModel:
        """Generate text using Ollama's API
        \nSources:
        - https://docs.openwebui.com/getting-started/api-endpoints/
        - https://github.com/ollama/ollama/blob/main/docs/api.md#generate-a-chat-completion"""
        input_text = self.prompt_template.format(
            query=query, context=" ".join(context)
        )
        api_params = (
            self.api_params if self.api_params else self.default_api_params
        )

        if self.structured_output:
            messages = []

            system_instruction = (
                "Generate a JSON object that strictly follows the provided  "
                "JSON schema. Do not include any additional text."
            )

            if self.system_message:
                system_instruction += " " + self.system_message
            messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": input_text})

            model_params = {
                "model": self.model_name,
                "messages": messages,
                "stream": False,
                "options": {
                    "temperature": self.temperature or 0.0,
                    "top_p": api_params.get("top_p", 1.0),
                    "frequency_penalty": api_params.get(
                        "frequency_penalty", 0.0
                    ),
                    "presence_penalty": api_params.get(
                        "presence_penalty", 0.0
                    ),
                    "num_predict": self.output_max_length or 1024,
                },
                "format": self.structured_output.model_json_schema(),
            }

            logger.info(
                f"Requesting chat completion from Hactar... with following prompt : {messages}"
            )
            response = requests.post(
                f"{self.api_base_url}/ollama/api/chat",
                headers=self.headers,
                json=model_params,
                verify=HACTAR_VERIFY_SSL,
            )
            response.raise_for_status()
            result = response.json()

            self.logs["model_params"] = model_params
            self.logs["raw_response"] = result

            logger.info(f"Response : {result.get('message')}")
            generation_speed = (
                result.get("eval_count") / result.get("eval_duration") * 10**9
            )
            logger.info(f"Token per second : {generation_speed}")

            try:
                content = result["message"]["content"].strip()
                parsed_dict = json.loads(content)
                return self.structured_output(**parsed_dict)
            except (KeyError, json.JSONDecodeError) as e:
                logger.error(f"Failed to parse response: {e}")
                raise ValueError(f"Invalid response format: {result}")

        if self.system_message:
            messages = [
                {"role": "system", "content": self.system_message},
                {"role": "user", "content": input_text},
            ]
            model_params = {
                "model": self.model_name,
                "messages": messages,
                "stream": False,
                "options": {
                    "temperature": self.temperature or 0.0,
                    "top_p": api_params.get("top_p", 1.0),
                    "frequency_penalty": api_params.get(
                        "frequency_penalty", 0.0
                    ),
                    "presence_penalty": api_params.get(
                        "presence_penalty", 0.0
                    ),
                    "num_predict": self.output_max_length or 1024,
                },
            }
            response = requests.post(
                f"{self.api_base_url}/ollama/api/chat",
                headers=self.headers,
                json=model_params,
                verify=settings.HACTAR_VERIFY_SSL,
            )
            response.raise_for_status()
            result = response.json()
            self.logs["model_params"] = model_params
            return cast(str, result.get("message", {}).get("content", ""))

        model_params = {
            "model": self.model_name,
            "prompt": input_text,
            "max_tokens": self.output_max_length,
            "temperature": self.temperature,
            **api_params,
        }
        response = requests.post(
            f"{self.api_base_url}/ollama/api/chat",
            headers=self.headers,
            json=model_params,
            verify=settings.HACTAR_VERIFY_SSL,
        )
        response.raise_for_status()
        result = response.json()
        self.logs["model_params"] = model_params
        return cast(str, result.get("message", {}).get("content", ""))


@typechecked
class OpenAIEmbedAug(AugmentedBase):
    """OpenAI embeddings overriding the rago OpenAIAug class."""

    default_model_name = "text-embedding-ada-002"
    default_top_k = 3

    def _setup(self) -> None:
        if not self.api_key:
            raise ValueError("API key for OpenAI is required.")

        self._client = _RagoOpenAIAug(
            api_key=self.api_key,
            model_name=self.model_name or self.default_model_name,
            top_k=self.top_k or self.default_top_k,
            cache=None,  # avoid double/different-key caching inside rago
        )

    @backoff.on_exception(
        backoff.expo,
        (
            RequestException,
            ConnectionError,
            RemoteDisconnected,
            IncompleteRead,
        ),
        max_tries=5,
        max_time=300,
        jitter=None,
        logger=logger,
    )
    def _call_provider(self, content: list[str]) -> EmbeddingType:
        """Call the OpenAI API to get embeddings for `content`."""
        if not self._client:
            raise ValueError("OpenAI client is not initialized.")

        return self._client.get_embedding(content)

    def get_embedding(self, content: list[str]) -> EmbeddingType:
        """Return embeddings for `content` with cache pre/post around provider call."""

        cache_key = sha256("".join(content).encode("utf-8")).hexdigest()

        cached = self._get_cache(cache_key)
        if cached is not None:
            logger.info(f"Loading OpenAI embedding from cache: {cache_key}")
            return cast(EmbeddingType, cached)

        logger.info("Requesting embeddings from OpenAI…")
        result = self._call_provider(content)

        # Normalize to float32, 2-D
        arr = np.array(result, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)

        self._save_cache(cache_key, arr)
        return arr

    def search(
        self, query: str, documents: list[str], top_k: int = 0
    ) -> list[str]:
        if not hasattr(self, "db") or not self.db:
            raise RuntimeError("Vector database (db) is not initialized.")

        document_encoded = self.get_embedding(documents)
        query_encoded = self.get_embedding([query])

        k = top_k or self.top_k or 3
        self.db.embed(document_encoded)
        scores, indices = self.db.search(query_encoded, top_k=k)

        self.logs["indices"] = indices
        self.logs["scores"] = scores
        self.logs["search_params"] = {
            "query_encoded": query_encoded,
            "top_k": top_k,
        }

        return [documents[i] for i in indices if i >= 0]
