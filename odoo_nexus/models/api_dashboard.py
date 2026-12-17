import logging
from datetime import timedelta

from markupsafe import Markup, escape
from odoo import api, fields, models, _

_logger = logging.getLogger(__name__)


class ApiDashboard(models.TransientModel):
    _name = 'api.dashboard'
    _description = 'API Agent Dashboard'

    dashboard_html = fields.Html(
        string='Dashboard',
        compute='_compute_dashboard_html',
        sanitize=False,
    )

    @api.depends()
    def _compute_dashboard_html(self):
        for rec in self:
            try:
                stats = rec._get_stats()
                rec.dashboard_html = rec._render_html(stats)
            except Exception as e:
                _logger.error("Dashboard render error: %s", e, exc_info=True)
                rec.dashboard_html = Markup(
                    f'<div class="alert alert-danger m-3">'
                    f'<strong>Dashboard error:</strong> {escape(str(e))}</div>'
                )

    @api.model
    def _get_stats(self):
        Log = self.env['api.endpoint.log']
        today = fields.Date.today()
        week_ago = fields.Datetime.now() - timedelta(days=7)
        total = Log.search_count([])
        errors = Log.search_count([('response_status', '>=', 400)])
        return {
            'endpoints_total': self.env['api.endpoint'].search_count([]),
            'endpoints_active': self.env['api.endpoint'].search_count([('active', '=', True)]),
            'users_total': self.env['api.user'].search_count([]),
            'users_active': self.env['api.user'].search_count([('active', '=', True)]),
            'requests_today': Log.search_count([('create_date', '>=', str(today))]),
            'requests_week': Log.search_count([('create_date', '>=', str(week_ago))]),
            'requests_total': total,
            'error_rate': round(errors / total * 100, 1) if total else 0.0,
            'recent_errors': Log.search(
                [('response_status', '>=', 400)], limit=5, order='create_date desc'
            ),
            'recent_endpoints': self.env['api.endpoint'].search(
                [], limit=5, order='write_date desc'
            ),
        }

    def _render_html(self, s):
        METHOD_COLORS = {
            'GET': '#17a2b8', 'POST': '#28a745',
            'PUT': '#ffc107', 'PATCH': '#fd7e14', 'DELETE': '#dc3545',
        }

        def stat_card(icon, value, label, sublabel, color):
            return Markup(
                f'<div class="col-md-3 col-sm-6 mb-3">'
                f'<div class="card shadow-sm h-100" style="border-left:4px solid {color};">'
                f'<div class="card-body text-center py-4">'
                f'<i class="fa {icon} fa-2x mb-2" style="color:{color};"></i>'
                f'<div style="font-size:2em;font-weight:700;color:{color};">{value}</div>'
                f'<div style="font-weight:600;font-size:0.95em;">{escape(label)}</div>'
                f'<small class="text-muted">{escape(str(sublabel))}</small>'
                f'</div></div></div>'
            )

        err_color = '#dc3545' if s['error_rate'] > 5 else (
            '#ffc107' if s['error_rate'] > 0 else '#28a745'
        )
        cards = (
            stat_card('fa-plug', s['endpoints_active'], 'Active Endpoints',
                      f"{s['endpoints_total']} total", '#875A7B') +
            stat_card('fa-users', s['users_active'], 'Active API Users',
                      f"{s['users_total']} total", '#17a2b8') +
            stat_card('fa-exchange', s['requests_today'], 'Requests Today',
                      f"{s['requests_week']} this week \u00b7 {s['requests_total']} total", '#28a745') +
            stat_card('fa-exclamation-triangle', f"{s['error_rate']}%", 'Error Rate',
                      f"of {s['requests_total']} total requests", err_color)
        )

        # Recent errors table
        error_rows = Markup('')
        for log in s['recent_errors']:
            ep_name = log.endpoint_id.name or '\u2014'
            path = log.request_path or '\u2014'
            ts = str(log.create_date)[:19] if log.create_date else '\u2014'
            error_rows += Markup(
                f'<tr>'
                f'<td><span class="badge bg-danger">{log.response_status}</span></td>'
                f'<td>{escape(ep_name)}</td>'
                f'<td><code>{escape(path)}</code></td>'
                f'<td><small class="text-muted">{escape(ts)}</small></td>'
                f'</tr>'
            )

        errors_section = Markup('')
        if error_rows:
            errors_section = Markup(
                '<div class="mt-4">'
                '<h5 class="fw-semibold mb-3">&#x26A0;&#xFE0F; Recent Errors</h5>'
                '<div class="table-responsive">'
                '<table class="table table-sm table-hover">'
                '<thead class="table-light">'
                '<tr><th>Status</th><th>Endpoint</th><th>Path</th><th>Time</th></tr>'
                '</thead>'
                f'<tbody>{error_rows}</tbody>'
                '</table></div></div>'
            )

        # Recent endpoints table
        ep_rows = Markup('')
        for ep in s['recent_endpoints']:
            mc = METHOD_COLORS.get(ep.method or '', '#6c757d')
            active_badge = (
                Markup('<span class="badge bg-success">active</span>')
                if ep.active else
                Markup('<span class="badge bg-secondary">inactive</span>')
            )
            ep_rows += Markup(
                f'<tr>'
                f'<td><span class="badge" style="background:{mc};">{escape(ep.method or "")}</span></td>'
                f'<td><strong>{escape(ep.name or "")}</strong></td>'
                f'<td><code>{escape(ep.path or "")}</code></td>'
                f'<td>{active_badge}</td>'
                f'</tr>'
            )

        ep_section = Markup('')
        if ep_rows:
            ep_section = Markup(
                '<div class="mt-4">'
                '<h5 class="fw-semibold mb-3">&#x1F504; Recently Updated Endpoints</h5>'
                '<div class="table-responsive">'
                '<table class="table table-sm table-hover">'
                '<thead class="table-light">'
                '<tr><th>Method</th><th>Name</th><th>Path</th><th>Status</th></tr>'
                '</thead>'
                f'<tbody>{ep_rows}</tbody>'
                '</table></div></div>'
            )

        return Markup(
            f'<div style="padding:8px;">'
            f'<div class="row">{cards}</div>'
            f'{errors_section}'
            f'{ep_section}'
            f'</div>'
        )

    def action_open(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('API Dashboard'),
            'res_model': 'api.dashboard',
            'view_mode': 'form',
            'res_id': self.id,
            'target': 'current',
        }

    def action_scan_modules(self):
        self.ensure_one()
        try:
            count = self.env['api.scanner'].scan_all_modules()
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Scan Complete'),
                    'message': _('Scanned and updated %d endpoints.') % count,
                    'type': 'success',
                    'sticky': False,
                },
            }
        except Exception as e:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Scan Failed'),
                    'message': str(e)[:200],
                    'type': 'danger',
                    'sticky': True,
                },
            }

    def action_open_endpoints(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('API Endpoints'),
            'res_model': 'api.endpoint',
            'view_mode': 'list,form',
        }

    def action_open_sandbox(self):
        sandbox = self.env['api.sandbox'].create({})
        return {
            'type': 'ir.actions.act_window',
            'name': _('API Test Sandbox'),
            'res_model': 'api.sandbox',
            'view_mode': 'form',
            'res_id': sandbox.id,
            'target': 'current',
        }
