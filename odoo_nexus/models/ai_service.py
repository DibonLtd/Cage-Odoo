import base64
import json
import logging
import time
from typing import Any, Dict, List, Optional, Type, TypedDict

import datetime

from odoo import _, api, models
from odoo.exceptions import UserError


def json_default(obj):
    if isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    if hasattr(obj, '__str__'):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

_logger = logging.getLogger(__name__)

# Import logging utilities
try:
    from ..tools.logging_utils import AuditReportLogger
    from ..tools.error_handler import ErrorHandler
except ImportError:
    # Fallback if imports fail
    AuditReportLogger = None
    ErrorHandler = None


class FileData(TypedDict, total=False):
    """Type definition for file data."""

    filename: str
    data: str
    mimetype: str


class AIFiles(TypedDict, total=False):
    """Type definition for AI files."""

    file_data: List[FileData]
    chatter: str
    record_data: Dict[str, Any]


def decode_string(s: str) -> str:
    """Decode base64 string safely."""
    try:
        return base64.b64decode(s).decode("utf-8") if isinstance(s, str) else s
    except Exception:
        return s


def is_image_mimetype(mimetype: str) -> bool:
    """Check if mimetype is an image."""
    return mimetype.startswith("image/")


class AiService:
    """Base class for AI service implementations."""

    def __init__(self, provider: Any, api_key: str, *args: Any, **kwargs: Any) -> None:
        self.provider: Any = provider
        self.api_key: str = api_key
        self.client: Any = None  # Will be initialised by subclasses

    @classmethod
    def default_content_config(cls) -> dict:
        return {
            "factual": {"temperature": 0.0, "top_p": 0.0, "top_k": 0.0},
            "balanced": {"temperature": 0.0, "top_p": 0.0, "top_k": 0.0},
            "creative": {"temperature": 0.0, "top_p": 0.0, "top_k": 0.0},
        }

    def _prepare_prompt_with_chatter(
        self, prompt: str, files: Optional[AIFiles]
    ) -> str:
        chatter = (files or {}).get("chatter", "")
        if chatter:
            return f"{prompt}\n\nCHATTER HISTORY:\n{chatter}"
        return prompt

    def _prepare_prompt_with_record_data(
        self, prompt: str, files: Optional[AIFiles]
    ) -> str:
        record_data = (files or {}).get("record_data", "")
        if record_data:
            formatted_data = json.dumps(record_data, indent=2, default=json_default)
            return (
                f"{prompt}\n\nFor CONTEXT: Current Object "
                f"Information & data: {formatted_data}"
            )
        return prompt

    def _get_file_data(self, files: Optional[AIFiles]) -> List[FileData]:
        return (files or {}).get("file_data", [])

    def generate_text(
        self,
        prompt: str,
        model_name: str,
        *,
        files: Optional[AIFiles] = None,
        **kwargs: Any,
    ) -> str:
        """Generate text using the AI service.

        Args:
            prompt (str): The prompt to send to the AI service
            model_name (str): The technical name of the model to use
            files (Optional[AIFiles]): Files and chatter content to
                include in the request
            **kwargs: Additional parameters specific to the AI service

        Returns:
            str: The generated text
        """
        raise NotImplementedError("Subclasses must implement this method")


class OpenAIService(AiService):
    """Implementation for OpenAI service."""

    def __init__(self, provider: Any, api_key: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(provider, api_key, *args, **kwargs)
        try:
            from openai import OpenAI
        except ImportError as e:
            raise ImportError("openai package is not installed. Run: pip install openai") from e
        self.client = OpenAI(api_key=self.api_key)

    @classmethod
    def default_content_config(cls) -> dict:
        return {
            "factual": {"temperature": 0.2, "top_p": 0.1},
            "balanced": {"temperature": 0.5, "top_p": 0.5},
            "creative": {"temperature": 0.8, "top_p": 0.9},
        }

    def generate_text(
        self,
        prompt: str,
        model_name: str,
        *,
        files: Optional[AIFiles] = None,
        **kwargs: Any,
    ) -> str:
        content: List[Dict[str, Any]] = []

        for fd in self._get_file_data(files):
            file_string = decode_string(fd.get("data"))
            mime_type: str = fd.get("mimetype", "application/pdf")
            is_image = is_image_mimetype(mime_type)
            data = {
                "type": "input_image" if is_image else "input_file",
                (
                    "image_url" if is_image else "file_data"
                ): f"data:{mime_type};base64,{file_string}",
            }
            if not is_image:
                data["filename"] = fd.get("filename", "document.pdf")
            content.append(data)

        prompt = self._prepare_prompt_with_chatter(prompt, files)
        prompt = self._prepare_prompt_with_record_data(prompt, files)
        content.append({"type": "input_text", "text": prompt})

        model_temperature = kwargs.get("temperature")
        model_top_p = kwargs.get("top_p")
        model_max_tokens = kwargs.get("max_tokens")

        _logger.info("[Nexa/OpenAI] API Request - model=%s, prompt_len=%d, temperature=%s, top_p=%s, max_tokens=%s",
                     model_name, len(prompt), model_temperature, model_top_p, model_max_tokens)

        try:
            start_time = time.time()
            response = self.client.responses.create(
                model=model_name,
                input=[
                    {
                        "role": "user",
                        "content": content,
                    },
                ],
                **({"temperature": model_temperature} if model_temperature else {}),
                **({"top_p": model_top_p} if model_top_p else {}),
                **({"max_output_tokens": model_max_tokens} if model_max_tokens else {}),
            )
            elapsed_time = time.time() - start_time

            response_text = response.output_text
            _logger.info("[Nexa/OpenAI] API Response - model=%s, response_len=%d, elapsed_time=%.2fs",
                         model_name, len(response_text), elapsed_time)

            # Log token usage if available
            if hasattr(response, 'usage') and response.usage:
                _logger.info("[Nexa/OpenAI] Token Usage - input_tokens=%s, output_tokens=%s",
                             getattr(response.usage, 'input_tokens', 'N/A'),
                             getattr(response.usage, 'output_tokens', 'N/A'))

            return response_text
        except Exception as exc:  # noqa
            _logger.error("[Nexa/OpenAI] API Error - model=%s, error=%s", model_name, str(exc), exc_info=True)
            raise UserError(_("Error calling OpenAI API\n") + str(exc))


class AnthropicService(AiService):
    """Implementation for Anthropic service."""

    def __init__(self, provider: Any, api_key: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(provider, api_key, *args, **kwargs)
        try:
            import anthropic as _anthropic
        except ImportError as e:
            raise ImportError("anthropic package is not installed. Run: pip install anthropic") from e
        self.client = _anthropic.Anthropic(api_key=self.api_key)

    @classmethod
    def default_content_config(cls) -> dict:
        return {
            "factual": {"temperature": 0.2},
            "balanced": {"temperature": 0.5},
            "creative": {"temperature": 0.9},
        }

    def generate_text(
        self,
        prompt: str,
        model_name: str,
        *,
        files: Optional[AIFiles] = None,
        **kwargs: Any,
    ) -> str:
        content: List[Dict[str, Any]] = []

        for fd in self._get_file_data(files):
            file_string = decode_string(fd.get("data"))
            mime_type: str = fd.get("mimetype", "application/pdf")
            is_image = is_image_mimetype(mime_type)
            content.append(
                {
                    "type": "image" if is_image else "document",
                    "source": {
                        "type": "base64",
                        "media_type": mime_type,
                        "data": file_string,
                    },
                }
            )

        prompt = self._prepare_prompt_with_chatter(prompt, files)
        prompt = self._prepare_prompt_with_record_data(prompt, files)
        content.append({"type": "text", "text": prompt})

        model_temperature = kwargs.get("temperature")
        model_top_p = kwargs.get("top_p")
        model_top_k = kwargs.get("top_k")
        model_max_tokens = kwargs.get("max_tokens")

        _logger.info("[Nexa/Anthropic] API Request - model=%s, prompt_len=%d, temperature=%s, top_p=%s, top_k=%s, max_tokens=%s",
                     model_name, len(prompt), model_temperature, model_top_p, model_top_k, model_max_tokens)

        try:
            start_time = time.time()
            response = self.client.messages.create(
                model=model_name,
                max_tokens=model_max_tokens or 1024,
                messages=[
                    {
                        "role": "user",
                        "content": content,
                    }
                ],
                **({"temperature": model_temperature} if model_temperature else {}),
                **({"top_p": model_top_p} if model_top_p else {}),
                **({"top_k": model_top_k} if model_top_k else {}),
            )
            elapsed_time = time.time() - start_time

            response_text = response.content[0].text
            _logger.info("[Nexa/Anthropic] API Response - model=%s, response_len=%d, elapsed_time=%.2fs",
                         model_name, len(response_text), elapsed_time)

            # Log token usage if available
            if hasattr(response, 'usage') and response.usage:
                _logger.info("[Nexa/Anthropic] Token Usage - input_tokens=%s, output_tokens=%s",
                             getattr(response.usage, 'input_tokens', 'N/A'),
                             getattr(response.usage, 'output_tokens', 'N/A'))

            return response_text
        except Exception as exc:  # noqa
            _logger.error("[Nexa/Anthropic] API Error - model=%s, error=%s", model_name, str(exc), exc_info=True)
            raise UserError(_("Error calling Anthropic API\n") + str(exc))


class GoogleGeminiService(AiService):
    """Implementation for Google Gemini service."""

    def __init__(self, provider: Any, api_key: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(provider, api_key, *args, **kwargs)
        try:
            from google import genai as _genai
        except ImportError as e:
            raise ImportError("google-genai package is not installed. Run: pip install google-genai") from e
        self.client = _genai.Client(api_key=self.api_key)
        self._genai = _genai

    @classmethod
    def default_content_config(cls) -> dict:
        return {
            "factual": {"temperature": 0.2, "top_p": 0.1, "top_k": 20},
            "balanced": {"temperature": 0.6, "top_p": 0.5, "top_k": 40},
            "creative": {"temperature": 1.0, "top_p": 0.9, "top_k": 60},
        }

    def generate_text(
        self,
        prompt: str,
        model_name: str,
        *,
        files: Optional[AIFiles] = None,
        **kwargs: Any,
    ) -> str:
        """Generate text using Google Gemini API with comprehensive logging.
        
        Args:
            prompt: The prompt to send to the API
            model_name: The model name to use
            files: Optional files to include
            **kwargs: Additional parameters
            
        Returns:
            Generated text from the API
            
        Raises:
            UserError: On API errors (with logging)
        """
        from google.genai import types
        contents: List[Any] = []
        start_time = time.time()

        # Log API call start
        if AuditReportLogger:
            AuditReportLogger.info(
                f"Starting Google Gemini API call for model {model_name}",
                provider="google",
                model=model_name,
            )

        try:
            # Process files
            for fd in self._get_file_data(files):
                try:
                    # Convert base64 string to bytes
                    file_bytes: bytes = base64.b64decode(fd.get("data"))
                    mime_type: str = fd.get("mimetype", "application/pdf")

                    contents.append(
                        types.Part.from_bytes(
                            data=file_bytes,
                            mime_type=mime_type,
                        )
                    )
                except Exception as file_exc:  # noqa
                    _logger.warning(
                        f"Error processing file for Google Gemini: {file_exc}",
                        exc_info=True
                    )

            prompt = self._prepare_prompt_with_chatter(prompt, files)
            prompt = self._prepare_prompt_with_record_data(prompt, files)
            contents.append(types.Part.from_text(text=prompt))

            model_temperature = kwargs.get("temperature")
            model_top_p = kwargs.get("top_p")
            model_top_k = kwargs.get("top_k")
            model_max_tokens = kwargs.get("max_tokens")

            # Make API call
            response = self.client.models.generate_content(
                model=model_name,
                contents=contents,
                **({"temperature": model_temperature} if model_temperature else {}),
                **({"top_p": model_top_p} if model_top_p else {}),
                **({"top_k": model_top_k} if model_top_k else {}),
                **({"max_output_tokens": model_max_tokens} if model_max_tokens else {}),
            )
            
            result = response.text
            duration_ms = (time.time() - start_time) * 1000

            # Log successful API call
            if AuditReportLogger:
                AuditReportLogger.log_api_call(
                    provider="google",
                    model=model_name,
                    prompt_length=len(prompt),
                    success=True,
                    response_length=len(result),
                    duration_ms=duration_ms,
                )

            _logger.info(
                f"Google Gemini API call successful in {duration_ms:.0f}ms",
                extra={
                    "provider": "google",
                    "model": model_name,
                    "duration_ms": duration_ms,
                    "success": True,
                }
            )

            return result

        except Exception as exc:
            duration_ms = (time.time() - start_time) * 1000
            error_str = str(exc)

            # Log error with context
            _logger.error(
                f"Google Gemini API error after {duration_ms:.0f}ms: {error_str}",
                exc_info=True,
                extra={
                    "provider": "google",
                    "model": model_name,
                    "duration_ms": duration_ms,
                    "success": False,
                }
            )

            # Create user-friendly error message
            user_message = _("Error calling Google Gemini API\n") + str(exc)

            # Log to database via AI log if available
            if AuditReportLogger:
                AuditReportLogger.log_api_call(
                    provider="google",
                    model=model_name,
                    prompt_length=len(prompt) if 'prompt' in locals() else 0,
                    success=False,
                    error=error_str[:500],
                    duration_ms=duration_ms,
                )

            raise UserError(user_message)


class MistralService(AiService):
    """Implementation for Mistral AI service."""

    def __init__(self, provider: Any, api_key: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(provider, api_key, *args, **kwargs)
        try:
            from mistralai import Mistral as _Mistral
        except ImportError as e:
            raise ImportError("mistralai package is not installed. Run: pip install mistralai") from e
        self.client = _Mistral(api_key=self.api_key)

    @classmethod
    def default_content_config(cls) -> dict:
        return {
            "factual": {"temperature": 0.1, "top_p": 0.1},
            "balanced": {"temperature": 0.6, "top_p": 0.6},
            "creative": {"temperature": 0.9, "top_p": 0.9},
        }

    def generate_text(
        self,
        prompt: str,
        model_name: str,
        *,
        files: Optional[AIFiles] = None,
        **kwargs: Any,
    ) -> str:
        content: List[Dict[str, Any]] = []

        for fd in self._get_file_data(files):
            file_string = decode_string(fd.get("data"))
            mime_type: str = fd.get("mimetype", "application/pdf")
            is_image = is_image_mimetype(mime_type)

            from mistralai.models import File as MistralFile
            file_name: str = fd.get("filename")
            file_bytes: bytes = base64.b64decode(file_string)
            uploaded_file = self.client.files.upload(
                file=MistralFile(
                    file_name=file_name,
                    content=file_bytes,
                ),
                purpose="ocr",
            )
            signed_url = self.client.files.get_signed_url(file_id=uploaded_file.id)
            content.append(
                {
                    "type": "image_url" if is_image else "document_url",
                    ("image_url" if is_image else "document_url"): signed_url.url,
                }
            )

        prompt = self._prepare_prompt_with_chatter(prompt, files)
        prompt = self._prepare_prompt_with_record_data(prompt, files)

        content.append({"type": "text", "text": prompt})

        messages = [{"role": "user", "content": content}]

        model_temperature = kwargs.get("temperature")
        model_top_p = kwargs.get("top_p")
        model_max_tokens = kwargs.get("max_tokens")

        _logger.info("[Nexa/Mistral] API Request - model=%s, prompt_len=%d, temperature=%s, top_p=%s, max_tokens=%s",
                     model_name, len(prompt), model_temperature, model_top_p, model_max_tokens)

        try:
            start_time = time.time()
            response = self.client.chat.complete(
                model=model_name,
                messages=messages,
                **({"temperature": model_temperature} if model_temperature else {}),
                **({"top_p": model_top_p} if model_top_p else {}),
                **({"max_tokens": model_max_tokens} if model_max_tokens else {}),
            )
            elapsed_time = time.time() - start_time

            response_text = response.choices[0].message.content
            _logger.info("[Nexa/Mistral] API Response - model=%s, response_len=%d, elapsed_time=%.2fs",
                         model_name, len(response_text), elapsed_time)

            # Log token usage if available
            if hasattr(response, 'usage') and response.usage:
                _logger.info("[Nexa/Mistral] Token Usage - prompt_tokens=%s, completion_tokens=%s",
                             getattr(response.usage, 'prompt_tokens', 'N/A'),
                             getattr(response.usage, 'completion_tokens', 'N/A'))

            return response_text
        except Exception as exc:  # noqa
            _logger.error("[Nexa/Mistral] API Error - model=%s, error=%s", model_name, str(exc), exc_info=True)
            raise UserError(_("Error calling Mistral API\n") + str(exc))
            _logger.error("Error calling Mistral AI API", exc_info=True)
            raise UserError(_("Error calling Mistral AI API\n") + str(exc))


class AiServiceFactory(models.AbstractModel):
    """Factory for creating AI service instances based on the provider."""

    _name = "ai.service.factory"
    _description = "AI Service Factory"

    @api.model
    def _get_service_mapping(self) -> Dict[str, Type[AiService]]:
        """Get the mapping of provider codes to service classes.

        Returns:
            Dict[str, Type[AiService]]: A dictionary mapping of provider
                codes to service classes
        """
        return {
            "google": GoogleGeminiService,
            "openai": OpenAIService,
            "anthropic": AnthropicService,
            "mistral": MistralService,
        }

    @api.model
    def get_service(
        self,
        provider_code: str,
        company_id: Optional[int] = None,
        *args: Any,
        **kwargs: Any,
    ) -> AiService:
        """Get an AI service instance for the specified provider and company.

        Args:
            provider_code (str): The technical code of the AI provider
            company_id (Optional[int], optional): The company ID.
                Defaults to current user's company.
            *args: Additional positional arguments to pass to the service constructor
            **kwargs: Additional keyword arguments to pass to the service constructor

        Returns:
            AiService: An instance of the appropriate AI service

        Raises:
            UserError: If no credentials are found or the provider is not supported
        """

        # Get the provider record - search with and without company constraint
        domain = [("code", "=", provider_code), ("active", "=", True)]
        if company_id:
            # Try with company first, then fall back to no company
            provider = self.env["ai.provider"].search(domain + [("company_id", "=", company_id)], limit=1)
            if not provider:
                provider = self.env["ai.provider"].search(domain + [("company_id", "=", False)], limit=1)
        else:
            provider = self.env["ai.provider"].search(domain, limit=1)

        if not provider:
            raise UserError(
                _("AI provider '%s' not found or not active") % provider_code
            )

        # Get credentials for this provider
        if not provider.api_key:
            raise UserError(
                _(
                    "No active credentials found for provider "
                    "'%(provider_name)s'",
                    provider_name=provider.name,
                )
            )

        # Get the service mapping
        service_mapping = self._get_service_mapping()

        # Create and return the appropriate service instance
        service_class = service_mapping.get(provider_code)
        if service_class:
            return service_class(provider, provider.api_key, *args, **kwargs)
        else:
            raise UserError(_("Unsupported AI provider: %s") % provider.name)
