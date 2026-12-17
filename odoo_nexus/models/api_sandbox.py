import json
import logging

from odoo import api, fields, models, _
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


class ApiSandbox(models.TransientModel):
    _name = 'api.sandbox'
    _description = 'API Test Sandbox'

    # ---- Request inputs ----
    endpoint_id = fields.Many2one(
        'api.endpoint',
        string='Endpoint',
        domain=[('active', '=', True)],
    )
    api_user_id = fields.Many2one(
        'api.user',
        string='API User',
        domain=[('active', '=', True)],
    )
    record_id_param = fields.Char(
        string='Path Record ID',
        help='Optional record ID appended to the URL, e.g. /api/v1/products/42',
    )
    request_body = fields.Text(
        string='Request Body (JSON)',
        default='{}',
    )
    custom_headers = fields.Text(
        string='Extra Headers (JSON)',
        default='{}',
        help='Additional HTTP headers as a JSON object, e.g. {"X-Custom": "value"}',
    )

    # ---- Computed / related display ----
    http_method = fields.Selection(
        related='endpoint_id.method',
        string='HTTP Method',
        readonly=True,
    )
    request_url = fields.Char(
        string='Request URL',
        compute='_compute_request_url',
        store=False,
    )

    # Hidden integer fields — read by JS to identify selected records
    endpoint_id_val = fields.Integer(
        compute='_compute_id_vals',
        store=False,
    )
    api_user_id_val = fields.Integer(
        compute='_compute_id_vals',
        store=False,
    )

    @api.depends('endpoint_id', 'record_id_param')
    def _compute_request_url(self):
        base = self.env['ir.config_parameter'].sudo().get_str('web.base.url', '')
        for rec in self:
            if rec.endpoint_id:
                ver = rec.endpoint_id.version or '1.0'
                path = f"/api/v{ver}{rec.endpoint_id.path or ''}"
                if rec.record_id_param:
                    path = path.rstrip('/') + '/' + rec.record_id_param.strip('/')
                rec.request_url = base + path
            else:
                rec.request_url = ''

    @api.depends('endpoint_id', 'api_user_id')
    def _compute_id_vals(self):
        for rec in self:
            rec.endpoint_id_val = rec.endpoint_id.id or 0
            rec.api_user_id_val = rec.api_user_id.id or 0

    @api.model
    def get_request_config(self, endpoint_id, api_user_id):
        """
        Called by the browser JS before making the real HTTP fetch.
        Returns only what is needed: the bearer token (sensitive, not shown in DOM).
        """
        # Hands out another user's API key, so administrators only.
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_("Only administrators can use API keys in the sandbox."))
        bearer = None
        if api_user_id:
            user = self.env['api.user'].sudo().browse(int(api_user_id))
            if user.exists() and user.active:
                bearer = user.api_key
        return {'bearer_token': bearer}

    def action_open(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('API Test Sandbox'),
            'res_model': 'api.sandbox',
            'view_mode': 'form',
            'res_id': self.id,
            'target': 'current',
        }
