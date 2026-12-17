"""Logging utilities for consistent logging across AI services."""

import logging
import traceback
from typing import Any, Optional

_logger = logging.getLogger(__name__)


class AuditReportLogger:
    """Centralized logging utility for AI services."""

    @staticmethod
    def info(message: str, **kwargs: Any) -> None:
        """Log info level message with context."""
        _logger.info(message, extra=kwargs)

    @staticmethod
    def debug(message: str, **kwargs: Any) -> None:
        """Log debug level message with context."""
        _logger.debug(message, extra=kwargs)

    @staticmethod
    def warning(message: str, **kwargs: Any) -> None:
        """Log warning level message with context."""
        _logger.warning(message, extra=kwargs)

    @staticmethod
    def error(message: str, **kwargs: Any) -> None:
        """Log error level message with context and traceback."""
        _logger.error(message, exc_info=True, extra=kwargs)

    @staticmethod
    def critical(message: str, **kwargs: Any) -> None:
        """Log critical level message with context and traceback."""
        _logger.critical(message, exc_info=True, extra=kwargs)

    @staticmethod
    def log_exception(exc: Exception, context: str = "", **kwargs: Any) -> str:
        """Log an exception and return formatted error message.
        
        Args:
            exc: The exception to log
            context: Additional context about where/why the error occurred
            **kwargs: Additional context data to log
            
        Returns:
            Formatted error message suitable for user notification
        """
        error_type = type(exc).__name__
        error_message = str(exc)
        tb_str = traceback.format_exc()
        
        _logger.error(
            f"Exception in {context}: {error_type}: {error_message}\n{tb_str}",
            extra=kwargs
        )
        
        return f"{error_type}: {error_message}"

    @staticmethod
    def log_api_call(
        provider: str,
        model: str,
        prompt_length: int,
        success: bool = True,
        response_length: int = 0,
        error: Optional[str] = None,
        **kwargs: Any
    ) -> None:
        """Log an API call for audit/debugging purposes."""
        _logger.info(
            f"API Call: {provider} / {model} | "
            f"Prompt length: {prompt_length} | "
            f"Success: {success}",
            extra={
                "provider": provider,
                "model": model,
                "prompt_length": prompt_length,
                "response_length": response_length,
                "success": success,
                "error": error,
                **kwargs
            }
        )

    @staticmethod
    def log_operation(
        operation: str,
        record_id: int = 0,
        record_type: str = "",
        duration_ms: float = 0,
        success: bool = True,
        error: Optional[str] = None,
        **kwargs: Any
    ) -> None:
        """Log a significant operation in the system."""
        _logger.info(
            f"Operation '{operation}' on {record_type}#{record_id} "
            f"completed in {duration_ms}ms | Success: {success}",
            extra={
                "operation": operation,
                "record_id": record_id,
                "record_type": record_type,
                "duration_ms": duration_ms,
                "success": success,
                "error": error,
                **kwargs
            }
        )
