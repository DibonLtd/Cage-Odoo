"""AI Log model for tracking API calls, errors, and operations."""

import logging
from odoo import api, fields, models, _

_logger = logging.getLogger(__name__)


class AILog(models.Model):
    """Model to log AI API calls, errors, and operations for audit/debugging."""
    
    _name = "ai.log"
    _description = "AI Service Log"
    _order = "create_date desc"
    
    log_type = fields.Selection(
        selection=[
            ("info", "Information"),
            ("debug", "Debug"),
            ("warning", "Warning"),
            ("error", "Error"),
            ("api_call", "API Call"),
        ],
        string="Log Type",
        required=True,
        default="info",
        index=True,
    )
    
    provider_id = fields.Many2one(
        comodel_name="ai.provider",
        string="AI Provider",
        ondelete="set null",
        help="The AI provider that was called",
    )
    
    provider_name = fields.Char(
        string="Provider Name",
        compute="_compute_provider_name",
        store=True,
        help="Name of the AI provider (e.g., OpenAI, Google Gemini, Mistral)",
    )
    
    model_name = fields.Char(
        string="Model Name",
        help="The AI model used for the API call",
    )
    
    model_being_processed = fields.Char(
        string="Model Being Processed",
        help="The Odoo model being processed (e.g., api.endpoint)",
    )
    
    record_id = fields.Integer(
        string="Record ID",
        help="The ID of the record being processed",
    )
    
    message = fields.Text(
        string="Message",
        help="Log message or user-friendly error message",
    )
    
    technical_message = fields.Text(
        string="Technical Message",
        help="Technical details of error or API response",
    )
    
    error_category = fields.Selection(
        selection=[
            ("rate_limit", "Rate Limit"),
            ("auth", "Authentication Error"),
            ("timeout", "Timeout"),
            ("server", "Server Error"),
            ("validation", "Validation Error"),
            ("unknown", "Unknown Error"),
        ],
        string="Error Category",
        help="Category of error for quick filtering",
    )
    
    context = fields.Char(
        string="Context",
        help="Context of where the error/log occurred",
    )
    
    prompt_length = fields.Integer(
        string="Prompt Length",
        help="Length of the prompt sent to API (for API calls)",
    )
    
    response_length = fields.Integer(
        string="Response Length",
        help="Length of the response from API",
    )
    
    duration_ms = fields.Float(
        string="Duration (ms)",
        help="Duration of the API call in milliseconds",
    )
    
    success = fields.Boolean(
        string="Success",
        default=True,
        help="Whether the operation was successful",
        index=True,
    )
    
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        ondelete="set null",
        default=lambda self: self.env.company,
        help="Company context of the log",
    )
    
    user_id = fields.Many2one(
        comodel_name="res.users",
        string="User",
        ondelete="set null",
        default=lambda self: self.env.user,
        help="User who triggered the operation",
    )
    
    create_date = fields.Datetime(
        string="Created",
        readonly=True,
    )
    
    @api.depends("provider_id")
    def _compute_provider_name(self):
        """Compute provider name from provider_id."""
        for record in self:
            if record.provider_id:
                record.provider_name = record.provider_id.name
            else:
                record.provider_name = record.context or "Unknown"
    
    def action_view_record(self):
        """Action to view the related record."""
        self.ensure_one()
        if not self.model_being_processed or not self.record_id:
            raise ValueError("No record information available")
        
        return {
            "type": "ir.actions.act_window",
            "res_model": self.model_being_processed,
            "res_id": self.record_id,
            "view_mode": "form",
            "target": "current",
        }
    
    @classmethod
    def log_api_call(
        cls,
        env,
        provider_id,
        model_name,
        prompt_length=0,
        response_length=0,
        duration_ms=0,
        success=True,
        technical_message="",
        message="API call successful",
    ):
        """Class method to easily create an API call log."""
        try:
            cls.create({
                "log_type": "api_call",
                "provider_id": provider_id,
                "model_name": model_name,
                "prompt_length": prompt_length,
                "response_length": response_length,
                "duration_ms": duration_ms,
                "success": success,
                "technical_message": technical_message,
                "message": message,
            })
        except Exception as e:
            _logger.error(f"Failed to create API log: {e}", exc_info=True)
    
    @classmethod
    def log_error(
        cls,
        env,
        message,
        technical_message="",
        provider_id=None,
        model_being_processed="",
        record_id=0,
        error_category="unknown",
        context="",
    ):
        """Class method to easily create an error log."""
        try:
            cls.create({
                "log_type": "error",
                "message": message,
                "technical_message": technical_message,
                "provider_id": provider_id,
                "model_being_processed": model_being_processed,
                "record_id": record_id,
                "error_category": error_category,
                "context": context,
                "success": False,
            })
        except Exception as e:
            _logger.error(f"Failed to create error log: {e}", exc_info=True)
