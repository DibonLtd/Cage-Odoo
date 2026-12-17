"""Error handling utilities for AI services with user notifications."""

import logging
from typing import Any, Dict, Optional, Tuple

from odoo import models, _
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class ErrorHandler:
    """Centralized error handling with logging and user notifications."""

    # API Error Categories
    RATE_LIMIT_ERRORS = (
        "429",
        "RESOURCE_EXHAUSTED",
        "rate limit",
        "quota exceeded",
        "too many requests",
    )
    
    AUTH_ERRORS = (
        "401",
        "403",
        "UNAUTHENTICATED",
        "PERMISSION_DENIED",
        "invalid api key",
        "unauthorized",
    )
    
    TIMEOUT_ERRORS = (
        "timeout",
        "timed out",
        "connection timeout",
        "request timeout",
    )
    
    SERVER_ERRORS = (
        "500",
        "502",
        "503",
        "504",
        "internal server error",
        "service unavailable",
    )

    @staticmethod
    def _categorize_error(error_message: str) -> str:
        """Categorize error based on error message content.
        
        Returns:
            Error category string: 'rate_limit', 'auth', 'timeout', 'server', 'unknown'
        """
        error_lower = error_message.lower()
        
        for keyword in ErrorHandler.RATE_LIMIT_ERRORS:
            if keyword.lower() in error_lower:
                return "rate_limit"
        
        for keyword in ErrorHandler.AUTH_ERRORS:
            if keyword.lower() in error_lower:
                return "auth"
        
        for keyword in ErrorHandler.TIMEOUT_ERRORS:
            if keyword.lower() in error_lower:
                return "timeout"
        
        for keyword in ErrorHandler.SERVER_ERRORS:
            if keyword.lower() in error_lower:
                return "server"
        
        return "unknown"

    @staticmethod
    def _get_user_friendly_message(
        error_category: str,
        provider: str = "AI",
        original_error: str = ""
    ) -> str:
        """Get user-friendly error message based on error category."""
        messages = {
            "rate_limit": _(
                "The %s service is currently experiencing high demand. "
                "Please try again in a few moments."
            ) % provider,
            "auth": _(
                "Authentication failed with %s service. "
                "Please check your API credentials configuration."
            ) % provider,
            "timeout": _(
                "The request to %s service timed out. "
                "Please try again or check your network connection."
            ) % provider,
            "server": _(
                "The %s service is temporarily unavailable. "
                "Please try again later."
            ) % provider,
            "unknown": _(
                "An error occurred with %s service: %s"
            ) % (provider, original_error[:100]),
        }
        return messages.get(error_category, messages["unknown"])

    @staticmethod
    def log_and_notify_error(
        env: Any,
        exception: Exception,
        context: str = "",
        provider: str = "AI",
        user_message: Optional[str] = None,
        log_to_database: bool = True,
        model_name: str = "api.endpoint",
        record_id: int = 0,
    ) -> Dict[str, Any]:
        """Log an error and create a user notification.
        
        Args:
            env: Odoo environment
            exception: The exception that occurred
            context: Context description of where the error occurred
            provider: AI provider name
            user_message: Custom user-friendly message (auto-generated if None)
            log_to_database: Whether to create an ai.log record
            model_name: Model being processed
            record_id: Record ID being processed
            
        Returns:
            Dict with 'success', 'message', 'error_category' keys
        """
        error_str = str(exception)
        error_type = type(exception).__name__
        error_category = ErrorHandler._categorize_error(error_str)
        
        # Log the full error
        _logger.error(
            f"[{context}] {error_type} in {model_name}#{record_id}: {error_str}",
            exc_info=True,
            extra={
                "model": model_name,
                "record_id": record_id,
                "provider": provider,
                "context": context,
                "error_category": error_category,
            }
        )
        
        # Generate user message
        if not user_message:
            user_message = ErrorHandler._get_user_friendly_message(
                error_category, provider, error_str
            )
        
        # Log to database if enabled
        if log_to_database and "ai.log" in env:
            try:
                env["ai.log"].create({
                    "log_type": "error",
                    "provider_id": env["ai.provider"].search(
                        [("code", "=", provider.lower())], limit=1
                    ).id if env["ai.provider"] else False,
                    "model_name": model_name,
                    "record_id": record_id,
                    "message": user_message,
                    "technical_message": error_str,
                    "error_category": error_category,
                    "context": context,
                })
            except Exception as log_exc:
                _logger.error(
                    f"Failed to create AI log record: {log_exc}",
                    exc_info=True
                )
        
        return {
            "success": False,
            "message": str(user_message),
            "error_category": error_category,
            "technical_message": error_str,
        }

    @staticmethod
    def handle_api_error(
        env: Any,
        exception: Exception,
        context: str = "",
        provider: str = "AI",
        model_name: str = "api.endpoint",
        record_id: int = 0,
        raise_user_error: bool = False,
    ) -> Tuple[bool, str]:
        """Handle API errors with logging and notifications.
        
        Args:
            env: Odoo environment
            exception: The API exception
            context: Context description
            provider: Provider name
            model_name: Model being processed
            record_id: Record ID
            raise_user_error: Whether to raise UserError (for operations that must fail)
            
        Returns:
            Tuple of (success: bool, message: str)
        """
        result = ErrorHandler.log_and_notify_error(
            env,
            exception,
            context=context,
            provider=provider,
            model_name=model_name,
            record_id=record_id,
        )
        
        if raise_user_error:
            raise UserError(result["message"])
        
        return (result["success"], result["message"])

    @staticmethod
    def handle_operation_error(
        env: Any,
        exception: Exception,
        context: str = "",
        model_name: str = "api.endpoint",
        record_id: int = 0,
    ) -> Tuple[bool, str]:
        """Handle general operation errors.
        
        Returns:
            Tuple of (success: bool, message: str)
        """
        error_str = str(exception)
        error_type = type(exception).__name__
        
        _logger.error(
            f"[{context}] {error_type} in {model_name}#{record_id}: {error_str}",
            exc_info=True
        )
        
        message = _("An error occurred: %s") % error_str[:200]
        
        return (False, message)
