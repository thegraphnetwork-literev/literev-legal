"""Unit tests for literev_core.boolean_query."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from literev_core.boolean_query import (
    PROMPT_TEMPLATE,
    convert_nl_to_boolean,
)


class TestPromptTemplate:
    """Tests for the PROMPT_TEMPLATE constant."""

    def test_prompt_contains_context_placeholder(self):
        """The template must have {context} so rago can insert user's text."""
        assert "{context}" in PROMPT_TEMPLATE

    def test_prompt_mentions_french(self):
        """The prompt must instruct the LLM to work in French."""
        assert "French" in PROMPT_TEMPLATE

    def test_prompt_mentions_boolean_operators(self):
        """The prompt must reference AND, OR, NOT operators."""
        assert "AND" in PROMPT_TEMPLATE
        assert "OR" in PROMPT_TEMPLATE
        assert "NOT" in PROMPT_TEMPLATE


class TestConvertNlToBoolean:
    """Tests for convert_nl_to_boolean function."""

    @patch("literev_core.boolean_query.OllamaOpenAIGen")
    def test_returns_stripped_string(self, MockOllamaOpenAIGen):
        """The function should return a stripped string from the generator."""

        mock_gen_instance = MagicMock()
        mock_gen_instance.generate.return_value = " some boolean query "
        MockOllamaOpenAIGen.return_value = mock_gen_instance

        result = convert_nl_to_boolean("Mon texte juridique")

        assert result == "some boolean query"

    @patch("literev_core.boolean_query.OllamaOpenAIGen")
    def test_passes_correct_params_to_ollama(self, MockOllamaOpenAIGen):
        """Verify the function configures OllamaOpenAIGen correctly."""

        mock_gen_instance = MagicMock()
        mock_gen_instance.generate.return_value = "query result"
        MockOllamaOpenAIGen.return_value = mock_gen_instance

        convert_nl_to_boolean(
            "test input",
            model_name="mistral-small3.1:24b",
            base_url="http://my-ollama:11434/v1",
        )

        # check that OllamaOpenAIGen was created with the right arguments
        MockOllamaOpenAIGen.assert_called_once_with(
            prompt_template=PROMPT_TEMPLATE,
            model_name="mistral-small3.1:24b",
            api_key="ollama",
            output_max_length=2048,
            temperature=0,
            api_params={
                "top_p": 0.0,
                "frequency_penalty": 0.0,
                "presence_penalty": 0.0,
                "base_url": "http://my-ollama:11434/v1",
            },
        )

    @patch("literev_core.boolean_query.OpenAIGen")
    def test_uses_openai_when_flag_is_true(self, MockOpenAIGen):
        """When use_openai=True, it should use OpenAIGen, not OllamaOpenAIGen."""

        mock_gen_instance = MagicMock()
        mock_gen_instance.generate.return_value = "openai result"
        MockOpenAIGen.return_value = mock_gen_instance

        result = convert_nl_to_boolean(
            "test",
            use_openai=True,
            api_key="sk-test-key",
        )

        MockOpenAIGen.assert_called_once()
        assert result == "openai result"

        call_kwargs = MockOpenAIGen.call_args[1]
        assert "base_url" not in call_kwargs.get("api_params", {})

    @patch("literev_core.boolean_query.OllamaOpenAIGen")
    def test_raises_runtime_error_on_failure(self, MockOllamaOpenAIGen):
        """If the generator crashes, we should get a RuntimeError."""

        MockOllamaOpenAIGen.side_effect = ConnectionError("Ollama is down")

        with pytest.raises(RuntimeError, match="Failed to convert"):
            convert_nl_to_boolean("test")

    @patch("literev_core.boolean_query.OllamaOpenAIGen")
    def test_passes_text_to_generate(self, MockOllamaOpenAIGen):
        """The user's input text must be passed to gen.generate() as context."""

        mock_gen_instance = MagicMock()
        mock_gen_instance.generate.return_value = "result"
        MockOllamaOpenAIGen.return_value = mock_gen_instance

        convert_nl_to_boolean("Quels sont les droits du locataire?")

        mock_gen_instance.generate.assert_called_once_with(
            query="",
            context=["Quels sont les droits du locataire?"],
        )
