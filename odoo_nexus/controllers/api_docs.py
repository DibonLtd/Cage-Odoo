import json
import logging
import re
from datetime import datetime

from odoo import http
from odoo.http import request, Response

from .api_controller import _require_system_user

_logger = logging.getLogger(__name__)


class ApiDocsController(http.Controller):

    @http.route('/api/docs', type='http', auth='user', sitemap=False)
    def api_docs_page(self, **kwargs):
        html = _DOCS_HTML.replace('__NEXUS_CSRF_TOKEN__', request.csrf_token())
        return Response(html, content_type='text/html;charset=utf-8')

    @http.route('/api/openapi.json', type='http', auth='user', sitemap=False)
    def openapi_json(self, module=None, ids=None, **kwargs):
        spec = self._build_openapi_spec(module=module, ids=ids)
        if module:
            filename = 'openapi_' + module + '.json'
        elif ids:
            filename = 'openapi_custom.json'
        else:
            filename = 'openapi.json'
        resp = Response(
            json.dumps(spec, indent=2, ensure_ascii=False),
            content_type='application/json; charset=utf-8',
        )
        resp.headers['Content-Disposition'] = 'attachment; filename="' + filename + '"'
        return resp

    @http.route('/api/custom-code.py', type='http', auth='user', sitemap=False)
    def custom_code_py(self, module=None, ids=None, **kwargs):
        _require_system_user()
        env = request.env
        domain = [('active', '=', True)]
        if ids:
            try:
                id_list = [int(i.strip()) for i in ids.split(',') if i.strip()]
                if id_list:
                    domain.append(('id', 'in', id_list))
            except (ValueError, TypeError):
                pass
        endpoints = env['api.endpoint'].sudo().search(domain, order='module_name, path, method')
        if module:
            endpoints = endpoints.filtered(lambda ep: self._infer_module_py(ep) == module)

        now = datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')
        total = len(endpoints)
        custom_count = sum(1 for ep in endpoints if ep.use_custom_code and ep.custom_code)

        lines = [
            '# -*- coding: utf-8 -*-',
            '# ═══════════════════════════════════════════════════════════════',
            '# Odoo Nexus — Custom Endpoint Code Export',
            '# Generated : ' + now,
            '# Endpoints : ' + str(total) + ' total, ' + str(custom_count) + ' with custom code',
            '# ═══════════════════════════════════════════════════════════════',
            '',
            '# Each function receives: env (odoo Environment), request (http.Request),',
            '# record_id (int or None), kw (extra query/body params)',
            '# Return a dict — the framework serialises it to JSON automatically.',
            '',
        ]

        current_mod = None
        for ep in endpoints:
            mod = self._infer_module_py(ep)
            if mod != current_mod:
                current_mod = mod
                lines += [
                    '',
                    '# ' + '─' * 60,
                    '# Module: ' + mod,
                    '# ' + '─' * 60,
                ]

            method = (ep.method or 'GET').upper()
            ver = ep.version or '1'
            full_path = '/api/v' + ver + (ep.path or '')
            safe_name = 'handler_' + method.lower() + '_' + full_path.strip('/').replace('/', '_').replace('<int:', '').replace('<', '').replace('>', '').replace('-', '_')

            lines += [
                '',
                '# ' + method + '  ' + full_path,
                '# ' + (ep.name or ''),
                'def ' + safe_name + '(env, request, record_id=None, **kw):',
            ]

            if ep.use_custom_code and ep.custom_code:
                for code_line in ep.custom_code.splitlines():
                    lines.append('    ' + code_line)
            else:
                model = ep.model_name or 'unknown.model'
                lines += [
                    '    # No custom code — default CRUD behaviour',
                    '    Model = env[' + repr(model) + '].sudo()',
                    '    if record_id:',
                    '        rec = Model.browse(record_id)',
                    '        return {' + repr('id') + ': rec.id, ' + repr('name') + ': rec.display_name}',
                    '    records = Model.search([], limit=kw.get(' + repr('limit') + ', 80))',
                    '    return {' + repr('records') + ': records.read([' + repr('id') + ', ' + repr('name') + '])}',
                ]

        lines += ['', '']
        content = '\n'.join(lines)

        if module:
            filename = 'nexus_custom_code_' + module + '.py'
        elif ids:
            filename = 'nexus_custom_code_selection.py'
        else:
            filename = 'nexus_custom_code.py'

        resp = Response(content, content_type='text/x-python; charset=utf-8')
        resp.headers['Content-Disposition'] = 'attachment; filename="' + filename + '"'
        return resp

    @http.route('/api/import-custom-code', type='http', auth='user', methods=['POST'], sitemap=False, csrf=True)
    def import_custom_code(self, **kwargs):
        _require_system_user()
        uploaded = request.httprequest.files.get('file')
        if not uploaded:
            return Response(json.dumps({'error': 'No file provided'}),
                            content_type='application/json; charset=utf-8', status=400)
        try:
            content = uploaded.read().decode('utf-8')
        except Exception as e:
            return Response(json.dumps({'error': 'Could not read file: ' + str(e)}),
                            content_type='application/json; charset=utf-8', status=400)

        parsed = self._parse_custom_code_file(content)
        if not parsed:
            return Response(json.dumps({'error': 'No endpoint handlers found in file'}),
                            content_type='application/json; charset=utf-8', status=400)

        env = request.env
        updated, created, skipped = [], [], []

        for ep_data in parsed:
            method = ep_data['method']
            full_path = ep_data['full_path']   # e.g. /api/v1/res/partner
            version = ep_data['version']        # e.g. 1
            path = ep_data['path']              # e.g. /res/partner
            code = ep_data['code']
            name = ep_data['name'] or (method + ' ' + full_path)

            # Skip stubs (no meaningful code — only the default comment block)
            if not code or code.startswith('# No custom code'):
                skipped.append(full_path)
                continue

            # Try to find existing endpoint
            endpoint = env['api.endpoint'].sudo().search([
                ('method', '=', method),
                ('path', '=', path),
                ('version', '=', str(version)),
            ], limit=1)

            if endpoint:
                endpoint.sudo().write({
                    'custom_code': code,
                    'use_custom_code': True,
                })
                updated.append(name)
            else:
                # Infer model from path — first non-version segment
                path_parts = path.strip('/').split('/')
                model_guess = path_parts[0].replace('_', '.') if path_parts else ''
                model_rec = env['ir.model'].sudo().search(
                    [('model', '=', model_guess)], limit=1)

                env['api.endpoint'].sudo().create({
                    'name': name,
                    'method': method,
                    'path': path,
                    'version': str(version),
                    'custom_code': code,
                    'use_custom_code': True,
                    'active': True,
                    'model_id': model_rec.id if model_rec else False,
                })
                created.append(name)

        return Response(
            json.dumps({
                'ok': True,
                'updated': len(updated),
                'created': len(created),
                'skipped': len(skipped),
                'updated_list': updated,
                'created_list': created,
            }),
            content_type='application/json; charset=utf-8',
        )

    def _parse_custom_code_file(self, content):
        """Parse an exported Nexus custom-code .py file.

        Returns a list of dicts:
          {method, version, path, full_path, name, code}
        """
        results = []
        lines = content.splitlines()
        n = len(lines)

        # Regex to match the endpoint marker comment: # GET  /api/v1/...
        marker_re = re.compile(
            r'^#\s+(GET|POST|PUT|PATCH|DELETE)\s+(/api/v(\d+)(/[^\s]*))\s*$')

        i = 0
        while i < n:
            m = marker_re.match(lines[i])
            if not m:
                i += 1
                continue

            http_method = m.group(1)
            full_path = m.group(2)    # /api/v1/res/partner
            version = int(m.group(3))
            path = m.group(4) or '/'  # /res/partner

            # Next line may be a name comment: # Endpoint Name
            ep_name = None
            if i + 1 < n and lines[i + 1].startswith('#') and not marker_re.match(lines[i + 1]):
                raw = lines[i + 1].lstrip('#').strip()
                if raw:
                    ep_name = raw
                i += 1

            # Scan forward to find the `def handler_` line
            def_idx = None
            for j in range(i + 1, min(i + 5, n)):
                if lines[j].startswith('def handler_'):
                    def_idx = j
                    break

            if def_idx is None:
                i += 1
                continue

            # Collect indented body lines
            body_lines = []
            k = def_idx + 1
            while k < n:
                line = lines[k]
                if line == '' or line.startswith('    ') or line.startswith('\t'):
                    # Strip exactly one level of 4-space indent
                    if line.startswith('    '):
                        body_lines.append(line[4:])
                    elif line.startswith('\t'):
                        body_lines.append(line[1:])
                    else:
                        body_lines.append('')
                    k += 1
                else:
                    break  # de-indented — end of function

            code = '\n'.join(body_lines).strip()
            results.append({
                'method': http_method,
                'version': version,
                'full_path': full_path,
                'path': path,
                'name': ep_name,
                'code': code,
            })
            i = k

        return results

    @http.route('/api/bulk-generate/preview', type='http', auth='user', sitemap=False)
    def bulk_generate_preview(self, **kwargs):
        _require_system_user()
        env = request.env
        all_eps = env['api.endpoint'].sudo().search([('active', '=', True)], order='module_name, path, method')
        needs = []
        has_code = []
        for ep in all_eps:
            if ep.use_custom_code and ep.custom_code and ep.custom_code.strip():
                has_code.append(ep.id)
            else:
                needs.append({
                    'id': ep.id,
                    'name': ep.name or (ep.method + ' ' + (ep.path or '')),
                    'method': ep.method or 'GET',
                    'path': ep.path or '/',
                    'version': ep.version or '1',
                    'module': ep.module_name or 'general',
                    'model': ep.model_name or '',
                })
        return Response(
            json.dumps({
                'needs_generation': needs,
                'already_has_code': len(has_code),
                'provider': 'Template',
            }),
            content_type='application/json; charset=utf-8',
        )

    def _infer_module_py(self, ep):
        if ep.module_name and ep.module_name.strip() and ep.module_name != 'general':
            return ep.module_name.strip()
        path = (ep.path or '').lstrip('/')
        parts = path.split('/')
        return parts[0] if parts and parts[0] else 'general'

    def _build_openapi_spec(self, module=None, ids=None):
        env = request.env
        base_url = env['ir.config_parameter'].sudo().get_str('web.base.url', '')
        domain = [('active', '=', True)]
        if ids:
            try:
                id_list = [int(i.strip()) for i in ids.split(',') if i.strip()]
                if id_list:
                    domain.append(('id', 'in', id_list))
            except (ValueError, TypeError):
                pass
        endpoints = env['api.endpoint'].sudo().search(domain)
        if module:
            endpoints = endpoints.filtered(lambda ep: self._infer_module_py(ep) == module)
        paths = {}
        for ep in endpoints:
            ver = ep.version or '1'
            path_key = '/api/v' + ver + (ep.path or '')
            if path_key not in paths:
                paths[path_key] = {}
            method = (ep.method or 'GET').lower()
            op_id = method + '_' + path_key.strip('/').replace('/', '_').replace('<int:', '').replace('>', '')
            parameters = []
            if '<int:id>' in (ep.path or ''):
                parameters.append({
                    'name': 'id', 'in': 'path', 'required': True,
                    'schema': {'type': 'integer'}, 'description': 'Record ID',
                })
            if ep.method == 'GET':
                parameters += [
                    {'name': 'limit', 'in': 'query', 'schema': {'type': 'integer'}, 'description': 'Max records'},
                    {'name': 'offset', 'in': 'query', 'schema': {'type': 'integer'}, 'description': 'Skip records'},
                ]
            operation = {
                'operationId': op_id,
                'summary': ep.name or ep.path,
                'description': ep.description or '',
                'tags': [ep.module_name or 'general'],
            }
            if parameters:
                operation['parameters'] = parameters
            if ep.method in ('POST', 'PUT', 'PATCH'):
                example = {}
                if ep.sample_request:
                    try:
                        example = json.loads(ep.sample_request)
                    except Exception:
                        pass
                operation['requestBody'] = {
                    'required': True,
                    'content': {'application/json': {'schema': {'type': 'object'}, 'example': example}},
                }
            resp_example = {}
            if ep.sample_response:
                try:
                    resp_example = json.loads(ep.sample_response)
                except Exception:
                    pass
            operation['responses'] = {
                '200': {
                    'description': 'Successful response',
                    'content': {'application/json': {'schema': {'type': 'object'}, 'example': resp_example}},
                },
                '401': {'description': 'Unauthorized'},
                '400': {'description': 'Bad request'},
            }
            if ep.authenticated_only:
                operation['security'] = [{'bearerAuth': []}]
            paths[path_key][method] = operation
        return {
            'openapi': '3.0.0',
            'info': {'title': 'API Agent', 'version': '1.0.0',
                     'description': 'Auto-generated API documentation powered by API Agent for Odoo.'},
            'servers': [{'url': base_url, 'description': 'Odoo Server'}],
            'paths': paths,
            'components': {'securitySchemes': {'bearerAuth': {
                'type': 'http', 'scheme': 'bearer', 'bearerFormat': 'API Key',
            }}},
            'security': [{'bearerAuth': []}],
        }


_DOCS_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>API Hub &middot; Odoo Nexus</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.css">
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%;overflow:hidden}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f1f5f9;color:#0f172a;font-size:14px;line-height:1.5}

/* HEADER */
#hdr{position:fixed;top:0;left:0;right:0;z-index:1000;height:58px;
  background:linear-gradient(135deg,#0f172a 0%,#1e293b 100%);
  border-bottom:1px solid rgba(255,255,255,.06);
  display:flex;align-items:center;padding:0 24px;gap:14px;
  box-shadow:0 2px 12px rgba(0,0,0,.3)}
.hdr-brand{display:flex;align-items:center;gap:10px;text-decoration:none;color:white;flex-shrink:0}
.hdr-icon{width:32px;height:32px;background:linear-gradient(135deg,#6366f1,#8b5cf6);
  border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:14px}
.hdr-title{font-size:14px;font-weight:700;letter-spacing:-.3px}
.hdr-sub{font-size:10px;color:#64748b;display:block;font-weight:400}
.hdr-div{width:1px;height:22px;background:rgba(255,255,255,.08)}
.hdr-stats{display:flex;gap:16px;align-items:center}
.hdr-stat{font-size:12px;color:#64748b}
.hdr-stat strong{color:#cbd5e1;font-weight:600}
.hdr-space{flex:1}
.hdr-btn{display:flex;align-items:center;gap:5px;padding:5px 12px;
  background:rgba(255,255,255,.07);color:#94a3b8;
  border:1px solid rgba(255,255,255,.1);border-radius:7px;
  font-size:12px;text-decoration:none;cursor:pointer;transition:all .15s;font-family:inherit}
.hdr-btn:hover{background:rgba(255,255,255,.13);color:#f1f5f9}

/* VIEWS */
#view-landing{position:fixed;top:58px;left:0;right:0;bottom:0;overflow-y:auto;padding:28px 32px 40px;display:flex;flex-direction:column;gap:20px}
#view-detail{position:fixed;top:58px;left:0;right:0;bottom:0;display:none;flex-direction:row}

/* HERO */
.hero{background:linear-gradient(135deg,#0f172a 0%,#1e293b 70%,#0f172a 100%);
  border-radius:14px;padding:28px 32px;color:white;position:relative;overflow:hidden;flex-shrink:0}
.hero::before{content:'';position:absolute;top:-50px;right:-30px;
  width:220px;height:220px;background:radial-gradient(circle,rgba(99,102,241,.25) 0%,transparent 70%);border-radius:50%}
.hero::after{content:'';position:absolute;bottom:-60px;left:80px;
  width:260px;height:260px;background:radial-gradient(circle,rgba(139,92,246,.18) 0%,transparent 70%);border-radius:50%}
.hero-h{font-size:22px;font-weight:700;letter-spacing:-.4px;margin-bottom:4px}
.hero-p{font-size:13px;color:#94a3b8;margin-bottom:20px}
.hero-stats{display:flex;gap:28px;flex-wrap:wrap}
.hstat-n{font-size:26px;font-weight:700;color:#a5b4fc;display:block;line-height:1}
.hstat-l{font-size:11px;color:#64748b;margin-top:3px}

/* CONTROLS */
.controls{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.ctrl-title{font-size:15px;font-weight:700;color:#0f172a}
.ctrl-title span{font-size:12px;font-weight:400;color:#94a3b8;margin-left:6px}
.search-wrap{position:relative}
.search-wrap i{position:absolute;left:10px;top:50%;transform:translateY(-50%);color:#94a3b8;font-size:13px;pointer-events:none}
#landing-search{padding:7px 12px 7px 30px;border:1.5px solid #e2e8f0;border-radius:8px;
  font-size:13px;width:250px;background:white;color:#0f172a;outline:none;
  transition:border-color .15s,box-shadow .15s;font-family:inherit}
#landing-search:focus{border-color:#6366f1;box-shadow:0 0 0 3px rgba(99,102,241,.1)}
#landing-search::placeholder{color:#94a3b8}

/* MODULE GRID */
#modules-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(272px,1fr));gap:12px}

.mod-card{background:white;border:1.5px solid #f1f5f9;border-radius:12px;padding:18px 20px;
  cursor:pointer;position:relative;overflow:hidden;display:flex;flex-direction:column;gap:10px;
  transition:border-color .15s,box-shadow .2s,transform .15s}
.mod-card::before{content:'';position:absolute;top:0;left:0;right:0;height:3px;background:var(--mc,#6366f1)}
.mod-card:hover{border-color:#e2e8f0;box-shadow:0 6px 24px rgba(0,0,0,.08);transform:translateY(-2px)}
.mc-row1{display:flex;align-items:flex-start;gap:10px}
.mc-icon{width:36px;height:36px;border-radius:9px;background:var(--mi-bg,#eef2ff);
  color:var(--mi-col,#6366f1);display:flex;align-items:center;justify-content:center;
  font-size:16px;flex-shrink:0}
.mc-info{flex:1;min-width:0}
.mc-name{font-size:13px;font-weight:700;color:#0f172a;line-height:1.3;margin-bottom:1px}
.mc-key{font-size:10px;color:#94a3b8;font-family:monospace}
.mc-badge{flex-shrink:0;background:#f1f5f9;color:#475569;font-size:11px;font-weight:600;
  padding:2px 8px;border-radius:20px;align-self:flex-start}
.mc-methods{display:flex;flex-wrap:wrap;gap:3px}
.mch{font-size:9px;font-weight:700;padding:2px 6px;border-radius:3px}
.mch-GET   {background:#dbeafe;color:#1d4ed8}
.mch-POST  {background:#dcfce7;color:#16a34a}
.mch-PUT   {background:#fef9c3;color:#a16207}
.mch-PATCH {background:#ede9fe;color:#6d28d9}
.mch-DELETE{background:#fee2e2;color:#b91c1c}
.mc-paths{font-size:10px;color:#94a3b8;font-family:monospace;
  overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;line-height:1.6}
.mc-foot{display:flex;align-items:center;justify-content:flex-end;
  font-size:11px;color:#94a3b8;gap:3px;padding-top:6px;
  border-top:1px solid #f8fafc;margin-top:2px}
.mod-card:hover .mc-foot{color:#6366f1}

/* SIDEBAR */
#detail-sidebar{width:290px;min-width:290px;background:#1e293b;
  display:flex;flex-direction:column;overflow:hidden;border-right:1px solid #0f172a}
.sb-head{padding:14px 16px 10px;border-bottom:1px solid rgba(255,255,255,.06);flex-shrink:0}
#btn-back{display:inline-flex;align-items:center;gap:4px;font-size:11px;color:#94a3b8;
  background:none;border:none;cursor:pointer;padding:3px 0;margin-bottom:8px;
  transition:color .15s;font-family:inherit}
#btn-back:hover{color:#e2e8f0}
.sb-modname{font-size:13px;font-weight:700;color:white;margin-bottom:3px}
.sb-badge{display:inline-block;background:rgba(99,102,241,.2);color:#a5b4fc;
  font-size:10px;font-weight:600;padding:2px 8px;border-radius:20px}

.sb-search-wrap{padding:8px 12px;border-bottom:1px solid rgba(255,255,255,.06);flex-shrink:0;position:relative}
.sb-search-wrap i{position:absolute;left:22px;top:50%;transform:translateY(-50%);color:#64748b;font-size:12px}
#sidebar-search{width:100%;padding:6px 10px 6px 26px;background:rgba(255,255,255,.07);
  border:1px solid rgba(255,255,255,.09);border-radius:7px;color:#e2e8f0;
  font-size:12px;outline:none;transition:border-color .15s;font-family:inherit}
#sidebar-search:focus{border-color:rgba(99,102,241,.5)}
#sidebar-search::placeholder{color:#64748b}

.mfil-wrap{padding:8px 12px;border-bottom:1px solid rgba(255,255,255,.06);
  display:flex;flex-wrap:wrap;gap:4px;flex-shrink:0}
.mfil{font-size:10px;font-weight:700;padding:3px 8px;border-radius:4px;
  border:1.5px solid transparent;background:rgba(255,255,255,.07);
  color:#7c8fa6;cursor:pointer;transition:all .15s;font-family:inherit}
.mfil:hover{background:rgba(255,255,255,.13);color:#cbd5e1}
.mf-ALL   {background:rgba(255,255,255,.12)!important;color:#e2e8f0!important;border-color:rgba(255,255,255,.18)!important}
.mf-GET   {background:#1e3a5f!important;color:#60a5fa!important;border-color:#3b82f6!important}
.mf-POST  {background:#14532d!important;color:#4ade80!important;border-color:#22c55e!important}
.mf-PUT   {background:#451a03!important;color:#fb923c!important;border-color:#f97316!important}
.mf-PATCH {background:#2e1065!important;color:#a78bfa!important;border-color:#8b5cf6!important}
.mf-DELETE{background:#450a0a!important;color:#f87171!important;border-color:#ef4444!important}

#ep-list{overflow-y:auto;flex:1}
.grp-hdr{display:flex;align-items:center;justify-content:space-between;
  padding:7px 14px;font-size:10px;font-weight:600;color:#94a3b8;
  background:rgba(0,0,0,.2);border-bottom:1px solid rgba(255,255,255,.04);
  cursor:pointer;user-select:none;text-transform:uppercase;letter-spacing:.4px;transition:background .15s}
.grp-hdr:hover{background:rgba(0,0,0,.35);color:#e2e8f0}
.grp-cnt{background:rgba(255,255,255,.1);color:#94a3b8;font-size:10px;padding:1px 6px;border-radius:10px}
.grp-body.collapsed{display:none}
.ep-btn{display:flex;align-items:center;gap:7px;width:100%;padding:7px 14px;
  border:none;background:transparent;text-align:left;cursor:pointer;
  border-bottom:1px solid rgba(255,255,255,.03);transition:background .1s;font-family:inherit}
.ep-btn:hover{background:rgba(255,255,255,.05)}
.ep-btn.active{background:rgba(99,102,241,.15);border-right:2px solid #6366f1}
.ep-path{font-family:monospace;font-size:11px;color:#b0bec5;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
.ep-btn.active .ep-path{color:#c7d2fe}

/* METHOD BADGES (sidebar) */
.mb{font-size:9px;font-weight:700;padding:2px 5px;border-radius:3px;min-width:46px;text-align:center;flex-shrink:0}
.mb-GET   {background:#1e3a5f;color:#60a5fa}
.mb-POST  {background:#14532d;color:#4ade80}
.mb-PUT   {background:#451a03;color:#fb923c}
.mb-PATCH {background:#2e1065;color:#a78bfa}
.mb-DELETE{background:#450a0a;color:#f87171}

/* MAIN CONTENT */
#detail-main{flex:1;overflow-y:auto;background:#f8fafc;display:flex;flex-direction:column}
#ep-welcome{flex:1;display:flex;flex-direction:column;align-items:center;
  justify-content:center;color:#94a3b8;text-align:center;padding:40px}
.wel-icon{width:72px;height:72px;background:white;border-radius:18px;
  display:flex;align-items:center;justify-content:center;font-size:28px;
  box-shadow:0 4px 20px rgba(0,0,0,.07);margin-bottom:16px;color:#cbd5e1}
#ep-welcome h3{font-size:15px;font-weight:600;color:#475569;margin-bottom:5px}
#ep-welcome p{font-size:12px;color:#94a3b8}
#ep-doc{display:none;padding:28px 32px;max-width:880px;width:100%;margin:0 auto}

/* ENDPOINT DOC */
.doc-hdr{margin-bottom:22px;padding-bottom:18px;border-bottom:1.5px solid #e2e8f0}
.method-path{display:flex;align-items:center;gap:9px;flex-wrap:wrap;margin-bottom:9px}
.mbl{font-size:12px;font-weight:700;padding:4px 11px;border-radius:6px}
.mbl-GET   {background:#dbeafe;color:#1d4ed8}
.mbl-POST  {background:#dcfce7;color:#16a34a}
.mbl-PUT   {background:#fef9c3;color:#a16207}
.mbl-PATCH {background:#ede9fe;color:#6d28d9}
.mbl-DELETE{background:#fee2e2;color:#b91c1c}
.doc-path{font-family:monospace;font-size:13px;color:#374151;word-break:break-all}
.doc-name{font-size:20px;font-weight:700;color:#0f172a;margin:7px 0 0;letter-spacing:-.3px}
.doc-desc{color:#64748b;font-size:13px;white-space:pre-line;margin-top:5px;line-height:1.6}
.auth-badge{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:500;padding:3px 9px;border-radius:20px}
.auth-ok  {background:#dcfce7;color:#16a34a}
.auth-lock{background:#fef9c3;color:#a16207}
.doc-sec{margin-bottom:22px}
.sec-lbl{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.7px;
  color:#94a3b8;margin-bottom:9px;display:flex;align-items:center;gap:5px}
.code-blk{background:#0f172a;color:#e2e8f0;border-radius:10px;padding:15px;
  font-family:monospace;font-size:12px;white-space:pre-wrap;overflow-x:auto;
  max-height:300px;overflow-y:auto;line-height:1.7;border:1px solid rgba(255,255,255,.06)}
.notes-blk{background:white;border-left:3px solid #6366f1;padding:11px 15px;
  border-radius:0 8px 8px 0;font-size:13px;white-space:pre-line;color:#475569;
  box-shadow:0 1px 4px rgba(0,0,0,.04)}
.params-tbl{width:100%;border-collapse:collapse;font-size:12px;background:white;
  border-radius:8px;overflow:hidden;box-shadow:0 1px 4px rgba(0,0,0,.04)}
.params-tbl th{padding:8px 12px;background:#f8fafc;color:#64748b;font-weight:600;
  font-size:10px;text-transform:uppercase;letter-spacing:.5px;
  border-bottom:1px solid #e2e8f0;text-align:left}
.params-tbl td{padding:8px 12px;border-bottom:1px solid #f1f5f9;color:#374151}
.params-tbl tr:last-child td{border-bottom:none}

/* SANDBOX */
.sandbox{background:#0f172a;border-radius:12px;overflow:hidden;
  border:1px solid rgba(255,255,255,.07);box-shadow:0 4px 24px rgba(0,0,0,.15)}
.sand-hdr{padding:11px 18px;background:rgba(255,255,255,.04);
  border-bottom:1px solid rgba(255,255,255,.06);
  display:flex;align-items:center;gap:6px}
.sand-title{font-size:12px;font-weight:600;color:#94a3b8}
.sand-title i{color:#6366f1}
.sand-body{padding:18px}
.sand-row{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;margin-bottom:13px}
.sf{display:flex;flex-direction:column;gap:4px}
.sf-lbl{font-size:10px;font-weight:600;color:#64748b;letter-spacing:.3px}
.sf-select{font-size:12px;padding:6px 9px;background:rgba(255,255,255,.07);
  color:#e2e8f0;border:1px solid rgba(255,255,255,.1);border-radius:6px;outline:none;font-family:inherit}
.sf-select:focus{border-color:rgba(99,102,241,.5)}
.sf-select option{background:#1e293b}
.sf-input{font-size:12px;padding:6px 9px;background:rgba(255,255,255,.07);
  color:#e2e8f0;border:1px solid rgba(255,255,255,.1);border-radius:6px;
  width:105px;outline:none;font-family:inherit}
.sf-input:focus{border-color:rgba(99,102,241,.5)}
.sf-ta{width:100%;padding:11px;background:rgba(255,255,255,.04);
  color:#e2e8f0;border:1px solid rgba(255,255,255,.08);border-radius:8px;
  font-family:monospace;font-size:12px;resize:vertical;min-height:110px;
  outline:none;line-height:1.6;transition:border-color .15s}
.sf-ta:focus{border-color:rgba(99,102,241,.4)}
#try-send-btn{padding:6px 16px;
  background:linear-gradient(135deg,#6366f1,#8b5cf6);
  color:white;border:none;border-radius:7px;font-size:12px;font-weight:600;
  cursor:pointer;display:flex;align-items:center;gap:5px;font-family:inherit;
  transition:opacity .15s;box-shadow:0 2px 10px rgba(99,102,241,.35)}
#try-send-btn:hover{opacity:.88}
#try-send-btn:disabled{opacity:.4;cursor:default}
#try-response{display:none;margin-top:14px}
.resp-bar{display:flex;justify-content:space-between;align-items:center;
  margin-bottom:8px;padding-bottom:8px;border-bottom:1px solid rgba(255,255,255,.06)}
.resp-left{display:flex;align-items:center;gap:9px}
.resp-time{font-size:11px;color:#64748b}
#try-out{background:rgba(0,0,0,.25);color:#4ade80;border-radius:8px;padding:13px;
  font-family:monospace;font-size:12px;white-space:pre-wrap;overflow-x:auto;
  max-height:380px;overflow-y:auto;margin:0;border:1px solid rgba(255,255,255,.04);line-height:1.7}
.sok  {display:inline-flex;align-items:center;gap:4px;background:#14532d;color:#4ade80;
  padding:3px 10px;border-radius:20px;font-size:11px;font-weight:700}
.swarn{display:inline-flex;align-items:center;gap:4px;background:#451a03;color:#fb923c;
  padding:3px 10px;border-radius:20px;font-size:11px;font-weight:700}
.serr {display:inline-flex;align-items:center;gap:4px;background:#450a0a;color:#f87171;
  padding:3px 10px;border-radius:20px;font-size:11px;font-weight:700}
.btn-copy{font-size:11px;padding:3px 10px;border:1px solid rgba(255,255,255,.1);
  border-radius:5px;background:rgba(255,255,255,.06);cursor:pointer;
  color:#64748b;transition:all .15s;font-family:inherit}
.btn-copy:hover{background:rgba(255,255,255,.12);color:#94a3b8}

/* QUERY PARAMS */
.qp-wrap{margin-bottom:14px}
.qp-hdr{display:flex;align-items:center;justify-content:space-between;margin-bottom:7px}
.qp-lbl{font-size:10px;font-weight:600;color:#64748b;letter-spacing:.3px;text-transform:uppercase;display:flex;align-items:center;gap:5px}
.qp-add-btn{display:inline-flex;align-items:center;gap:3px;padding:3px 9px;
  background:rgba(255,255,255,.06);color:#64748b;border:1px dashed rgba(255,255,255,.15);
  border-radius:5px;font-size:11px;cursor:pointer;transition:all .15s;font-family:inherit}
.qp-add-btn:hover{background:rgba(255,255,255,.11);color:#94a3b8;border-color:rgba(255,255,255,.25)}
.qp-empty{font-size:11px;color:#475569;font-style:italic;padding:6px 0}
.qp-row{display:flex;gap:5px;align-items:center;margin-bottom:5px}
.qp-key{flex:0 0 38%;padding:5px 8px;background:rgba(255,255,255,.07);
  color:#e2e8f0;border:1px solid rgba(255,255,255,.1);border-radius:5px;
  font-size:11px;font-family:monospace;outline:none;min-width:0}
.qp-val{flex:1;padding:5px 8px;background:rgba(255,255,255,.05);
  color:#a5b4fc;border:1px solid rgba(255,255,255,.08);border-radius:5px;
  font-size:11px;font-family:monospace;outline:none;min-width:0}
.qp-key:focus,.qp-val:focus{border-color:rgba(99,102,241,.5)}
.qp-key::placeholder,.qp-val::placeholder{color:#475569}
.qp-rm{width:22px;height:22px;flex-shrink:0;border-radius:4px;border:none;
  background:rgba(239,68,68,.12);color:#f87171;cursor:pointer;font-size:13px;
  display:flex;align-items:center;justify-content:center;padding:0;line-height:1}
.qp-rm:hover{background:rgba(239,68,68,.25)}
.qp-preview{font-size:10px;color:#475569;font-family:monospace;
  padding:5px 8px;background:rgba(0,0,0,.2);border-radius:4px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}

/* MISC */
.loading{padding:60px;text-align:center;color:#94a3b8;font-size:13px;grid-column:1/-1}
.spin{display:inline-block;width:22px;height:22px;border:3px solid #e2e8f0;
  border-top-color:#6366f1;border-radius:50%;animation:spin .8s linear infinite;margin-bottom:10px}
@keyframes spin{to{transform:rotate(360deg)}}
.empty{padding:32px;text-align:center;color:#64748b;font-size:12px}
::-webkit-scrollbar{width:5px;height:5px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:#334155;border-radius:10px}
#detail-main::-webkit-scrollbar-thumb{background:#cbd5e1}
#detail-main::-webkit-scrollbar-thumb:hover{background:#94a3b8}

/* ── OPENAPI DROPDOWN ── */
.oapi-wrap{position:relative;flex-shrink:0}
.oapi-menu{display:none;position:absolute;top:calc(100% + 6px);right:0;min-width:220px;
  background:#1e293b;border:1px solid rgba(255,255,255,.1);border-radius:10px;
  box-shadow:0 12px 40px rgba(0,0,0,.5);z-index:9999;overflow:hidden;padding:4px 0}
.oapi-menu.open{display:block}
.oapi-item{display:flex;align-items:center;gap:8px;padding:9px 16px;font-size:12px;
  color:#cbd5e1;cursor:pointer;transition:background .12s;white-space:nowrap}
.oapi-item:hover{background:rgba(99,102,241,.2);color:#e2e8f0}
.oapi-item i{font-size:13px;color:#6366f1;flex-shrink:0}
.oapi-item .oapi-arrow{margin-left:auto;color:#64748b;font-size:10px}
.oapi-sep{height:1px;background:rgba(255,255,255,.07);margin:4px 0}
.oapi-section-lbl{font-size:10px;font-weight:700;color:#475569;padding:6px 16px 2px;
  text-transform:uppercase;letter-spacing:.5px}
/* submenu panel */
.oapi-subpanel{display:none;max-height:260px;overflow-y:auto;
  border-top:1px solid rgba(255,255,255,.07)}
.oapi-subpanel.open{display:block}
.oapi-subpanel::-webkit-scrollbar{width:4px}
.oapi-subpanel::-webkit-scrollbar-track{background:transparent}
.oapi-subpanel::-webkit-scrollbar-thumb{background:#334155;border-radius:2px}
.oapi-mod-item{display:flex;align-items:center;gap:8px;padding:7px 16px 7px 24px;
  font-size:12px;color:#94a3b8;cursor:pointer;transition:background .1s}
.oapi-mod-item:hover{background:rgba(99,102,241,.15);color:#c7d2fe}
.oapi-mod-item i{font-size:12px;color:#6366f1}
.oapi-mod-cnt{margin-left:auto;font-size:10px;background:rgba(99,102,241,.2);
  color:#a5b4fc;padding:1px 6px;border-radius:10px}

/* ── CUSTOM EXPORT MODAL ── */
#oapi-modal{display:none;position:fixed;inset:0;z-index:10000;align-items:center;justify-content:center}
#oapi-modal.open{display:flex}
.oapi-backdrop{position:absolute;inset:0;background:rgba(0,0,0,.65);backdrop-filter:blur(3px)}
.oapi-box{position:relative;z-index:1;width:min(800px,95vw);max-height:85vh;
  background:#0f172a;border:1px solid rgba(255,255,255,.1);border-radius:14px;
  box-shadow:0 24px 60px rgba(0,0,0,.6);display:flex;flex-direction:column;overflow:hidden}
.oapi-box-hdr{display:flex;align-items:center;gap:10px;padding:16px 20px;
  border-bottom:1px solid rgba(255,255,255,.07);flex-shrink:0}
.oapi-box-hdr h3{margin:0;font-size:15px;font-weight:700;color:#f1f5f9;flex:1}
.oapi-box-hdr .oapi-box-sub{font-size:11px;color:#64748b}
.oapi-close-btn{background:none;border:none;cursor:pointer;color:#64748b;font-size:18px;
  padding:2px 6px;border-radius:5px;transition:all .12s;line-height:1}
.oapi-close-btn:hover{background:rgba(255,255,255,.1);color:#f1f5f9}
.oapi-box-ctrl{display:flex;align-items:center;gap:8px;padding:12px 20px;
  border-bottom:1px solid rgba(255,255,255,.07);flex-shrink:0;flex-wrap:wrap}
#oapi-modal-search{flex:1;min-width:160px;padding:6px 12px;background:rgba(255,255,255,.07);
  border:1px solid rgba(255,255,255,.1);border-radius:7px;color:#e2e8f0;font-size:12px;
  outline:none;transition:border-color .15s;font-family:inherit}
#oapi-modal-search:focus{border-color:rgba(99,102,241,.5)}
#oapi-modal-search::placeholder{color:#475569}
.oapi-sel-btn{padding:5px 12px;font-size:11px;font-weight:600;border-radius:6px;cursor:pointer;
  border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.07);
  color:#94a3b8;transition:all .12s;font-family:inherit}
.oapi-sel-btn:hover{background:rgba(255,255,255,.13);color:#e2e8f0}
#oapi-sel-count{font-size:11px;color:#64748b;margin-left:4px}
.oapi-ep-list{flex:1;overflow-y:auto;padding:8px 0}
.oapi-ep-list::-webkit-scrollbar{width:6px}
.oapi-ep-list::-webkit-scrollbar-track{background:transparent}
.oapi-ep-list::-webkit-scrollbar-thumb{background:#334155;border-radius:3px}
.oapi-grp-hdr{display:flex;align-items:center;gap:8px;padding:8px 20px 4px;
  font-size:10px;font-weight:700;color:#6366f1;text-transform:uppercase;
  letter-spacing:.6px;border-bottom:1px solid rgba(99,102,241,.15)}
.oapi-grp-hdr i{font-size:12px}
.oapi-grp-hdr .oapi-grp-cnt{margin-left:auto;font-size:10px;font-weight:600;color:#6366f1}
.oapi-grp-chk{cursor:pointer;accent-color:#6366f1;width:13px;height:13px}
.oapi-ep-row{display:flex;align-items:center;gap:10px;padding:6px 20px;cursor:pointer;
  transition:background .1s}
.oapi-ep-row:hover{background:rgba(255,255,255,.04)}
.oapi-ep-row input[type=checkbox]{accent-color:#6366f1;flex-shrink:0;width:13px;height:13px;cursor:pointer}
.oapi-ep-row .mb{font-size:9px;font-weight:700;padding:2px 5px;border-radius:3px;
  min-width:46px;text-align:center;flex-shrink:0}
.oapi-ep-name{font-size:12px;color:#cbd5e1;flex:1;min-width:0;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.oapi-ep-path{font-family:monospace;font-size:11px;color:#64748b;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:200px}
.oapi-box-footer{display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding:14px 20px;border-top:1px solid rgba(255,255,255,.07);flex-shrink:0;
  background:#0f172a}
.oapi-footer-info{font-size:11px;color:#64748b}
.oapi-footer-info strong{color:#a5b4fc}
.oapi-dl-btn{display:flex;align-items:center;gap:6px;padding:8px 18px;
  background:linear-gradient(135deg,#4f46e5,#7c3aed);color:white;
  border:none;border-radius:8px;font-size:13px;font-weight:600;cursor:pointer;
  transition:opacity .15s;font-family:inherit}
.oapi-dl-btn:hover:not(:disabled){opacity:.88}
.oapi-dl-btn:disabled{opacity:.4;cursor:not-allowed}
</style>
</head>
<body>

<!-- HEADER -->
<nav id="hdr">
  <a href="/odoo" class="hdr-brand">
    <div class="hdr-icon"><i class="bi bi-plug-fill"></i></div>
    <div><div class="hdr-title">API Hub</div><span class="hdr-sub">Odoo Nexus</span></div>
  </a>
  <div class="hdr-div"></div>
  <div class="hdr-stats">
    <span class="hdr-stat"><strong id="h-eps">—</strong> endpoints</span>
    <span class="hdr-stat"><strong id="h-mods">—</strong> modules</span>
  </div>
  <div class="hdr-space"></div>
  <div class="oapi-wrap">
    <button class="hdr-btn" id="oapi-toggle-btn"><i class="bi bi-download"></i> OpenAPI <i class="bi bi-chevron-down" style="font-size:9px;margin-left:1px"></i></button>
    <div class="oapi-menu" id="oapi-menu">
      <div class="oapi-section-lbl" style="padding:6px 14px 2px;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#94a3b8;">OpenAPI JSON</div>
      <div class="oapi-item" id="oapi-dl-all"><i class="bi bi-cloud-download"></i> Download All Endpoints</div>
      <div class="oapi-item" id="oapi-by-mod-trigger"><i class="bi bi-grid-3x3-gap"></i> By Module <i class="bi bi-chevron-down oapi-arrow" id="oapi-mod-chevron"></i></div>
      <div class="oapi-subpanel" id="oapi-mod-subpanel"></div>
      <div class="oapi-item" id="oapi-custom-trigger"><i class="bi bi-sliders"></i> Custom Selection…</div>
      <div class="oapi-sep"></div>
      <div class="oapi-section-lbl" style="padding:6px 14px 2px;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#94a3b8;">Python Code</div>
      <div class="oapi-item" id="oapi-dl-code-all"><i class="bi bi-file-earmark-code"></i> Download All Custom Code</div>
      <div class="oapi-item" id="oapi-dl-code-mod-trigger"><i class="bi bi-grid-3x3-gap"></i> By Module <i class="bi bi-chevron-down oapi-arrow" id="oapi-code-mod-chevron"></i></div>
      <div class="oapi-subpanel" id="oapi-code-mod-subpanel"></div>
    </div>
  </div>
  <button class="hdr-btn" id="bulk-gen-btn"><i class="bi bi-stars"></i> Bulk Generate</button>
  <button class="hdr-btn" id="import-code-btn"><i class="bi bi-upload"></i> Import Code</button>
  <input type="file" id="import-file-input" accept=".py" style="display:none">
  <a href="/odoo" class="hdr-btn"><i class="bi bi-arrow-left"></i> Back</a>
</nav>

<!-- BULK GENERATE MODAL -->
<div id="bgen-modal" style="display:none;position:fixed;inset:0;z-index:9998;display:none;align-items:center;justify-content:center;">
  <div id="bgen-backdrop" style="position:absolute;inset:0;background:rgba(0,0,0,.6);"></div>
  <div style="position:relative;background:#1e293b;border:1px solid #334155;border-radius:10px;width:560px;max-width:94vw;max-height:85vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 8px 32px rgba(0,0,0,.5);">
    <!-- header -->
    <div style="display:flex;align-items:center;gap:10px;padding:16px 20px;border-bottom:1px solid #334155;flex-shrink:0;">
      <i class="bi bi-stars" style="color:#a78bfa;font-size:17px;"></i>
      <div style="flex:1;">
        <div style="font-size:14px;font-weight:700;color:#f1f5f9;">Bulk Generate Custom Code</div>
        <div id="bgen-subtitle" style="font-size:12px;color:#64748b;margin-top:1px;">Loading endpoints…</div>
      </div>
      <button id="bgen-close" style="background:none;border:none;color:#64748b;cursor:pointer;font-size:15px;padding:2px 4px;"><i class="bi bi-x-lg"></i></button>
    </div>
    <!-- provider bar -->
    <div id="bgen-provider-bar" style="display:none;padding:8px 20px;background:#0f172a;border-bottom:1px solid #1e293b;font-size:12px;color:#64748b;">
      <i class="bi bi-file-earmark-code" style="margin-right:5px;color:#a78bfa;"></i>Generating with <strong id="bgen-provider-name" style="color:#c4b5fd;"></strong>
    </div>
    <!-- stats row -->
    <div id="bgen-stats" style="display:flex;gap:0;border-bottom:1px solid #1e293b;flex-shrink:0;">
      <div style="flex:1;padding:12px 20px;border-right:1px solid #1e293b;">
        <div id="bgen-stat-needs" style="font-size:22px;font-weight:700;color:#f1f5f9;">—</div>
        <div style="font-size:11px;color:#64748b;margin-top:2px;">Need generation</div>
      </div>
      <div style="flex:1;padding:12px 20px;border-right:1px solid #1e293b;">
        <div id="bgen-stat-has" style="font-size:22px;font-weight:700;color:#22c55e;">—</div>
        <div style="font-size:11px;color:#64748b;margin-top:2px;">Already have code</div>
      </div>
      <div style="flex:1;padding:12px 20px;">
        <div id="bgen-stat-done" style="font-size:22px;font-weight:700;color:#a78bfa;">0</div>
        <div style="font-size:11px;color:#64748b;margin-top:2px;">Generated this run</div>
      </div>
    </div>
    <!-- progress bar -->
    <div id="bgen-progress-wrap" style="display:none;padding:10px 20px;border-bottom:1px solid #1e293b;flex-shrink:0;">
      <div style="display:flex;justify-content:space-between;font-size:11px;color:#64748b;margin-bottom:5px;">
        <span id="bgen-progress-label">Generating…</span>
        <span id="bgen-progress-pct">0%</span>
      </div>
      <div style="height:4px;background:#1e293b;border-radius:2px;overflow:hidden;">
        <div id="bgen-progress-bar" style="height:100%;background:#a78bfa;border-radius:2px;width:0%;transition:width .3s ease;"></div>
      </div>
    </div>
    <!-- endpoint list -->
    <div id="bgen-ep-list" style="flex:1;overflow-y:auto;padding:10px 0;min-height:120px;max-height:320px;"></div>
    <!-- footer -->
    <div style="display:flex;align-items:center;justify-content:space-between;padding:14px 20px;border-top:1px solid #334155;flex-shrink:0;">
      <div id="bgen-footer-msg" style="font-size:12px;color:#64748b;"></div>
      <div style="display:flex;gap:8px;">
        <button id="bgen-cancel-btn" style="background:none;border:1px solid #334155;border-radius:6px;color:#94a3b8;font-size:13px;padding:7px 16px;cursor:pointer;">Cancel</button>
        <button id="bgen-start-btn" disabled style="background:#7c3aed;border:none;border-radius:6px;color:#fff;font-size:13px;font-weight:600;padding:7px 18px;cursor:pointer;opacity:.5;">
          <i class="bi bi-stars"></i> Generate
        </button>
      </div>
    </div>
  </div>
</div>

<!-- IMPORT RESULT TOAST -->
<div id="import-toast" style="display:none;position:fixed;bottom:24px;right:24px;z-index:9999;background:#1e293b;border:1px solid #334155;border-radius:8px;padding:14px 18px;min-width:280px;max-width:400px;box-shadow:0 4px 16px rgba(0,0,0,.4);">
  <div style="display:flex;align-items:flex-start;gap:10px;">
    <i id="import-toast-icon" class="bi" style="font-size:16px;margin-top:1px;flex-shrink:0;"></i>
    <div style="flex:1;">
      <div id="import-toast-title" style="font-size:13px;font-weight:600;color:#f1f5f9;margin-bottom:4px;"></div>
      <div id="import-toast-body" style="font-size:12px;color:#94a3b8;line-height:1.5;"></div>
    </div>
    <button onclick="document.getElementById('import-toast').style.display='none'" style="background:none;border:none;color:#64748b;cursor:pointer;padding:0;font-size:14px;line-height:1;"><i class="bi bi-x-lg"></i></button>
  </div>
</div>

<!-- LANDING -->
<div id="view-landing">
  <div class="hero">
    <div class="hero-h">API Documentation Hub</div>
    <div class="hero-p">Explore, test, and integrate with your Odoo REST APIs</div>
    <div class="hero-stats">
      <div><span class="hstat-n" id="s-mods">—</span><div class="hstat-l">Modules</div></div>
      <div><span class="hstat-n" id="s-eps">—</span><div class="hstat-l">Endpoints</div></div>
      <div><span class="hstat-n" id="s-meth">—</span><div class="hstat-l">Methods</div></div>
    </div>
  </div>
  <div class="controls">
    <div class="ctrl-title">API Modules <span id="ctrl-sub"></span></div>
    <div class="search-wrap">
      <i class="bi bi-search"></i>
      <input type="search" id="landing-search" placeholder="Search modules or endpoints…">
    </div>
  </div>
  <div id="modules-grid">
    <div class="loading"><div class="spin"></div><br>Loading API endpoints…</div>
  </div>
</div>

<!-- DETAIL -->
<div id="view-detail">
  <div id="detail-sidebar">
    <div class="sb-head">
      <button id="btn-back"><i class="bi bi-arrow-left"></i> All Modules</button>
      <div class="sb-modname" id="sb-mod"></div>
      <span class="sb-badge" id="sb-cnt"></span>
    </div>
    <div class="sb-search-wrap">
      <i class="bi bi-search"></i>
      <input type="search" id="sidebar-search" placeholder="Search endpoints…">
    </div>
    <div class="mfil-wrap" id="method-tabs">
      <button class="mfil mf-ALL" data-m="ALL">ALL</button>
      <button class="mfil" data-m="GET">GET</button>
      <button class="mfil" data-m="POST">POST</button>
      <button class="mfil" data-m="PUT">PUT</button>
      <button class="mfil" data-m="PATCH">PATCH</button>
      <button class="mfil" data-m="DELETE">DELETE</button>
    </div>
    <div id="ep-list"></div>
  </div>
  <div id="detail-main">
    <div id="ep-welcome">
      <div class="wel-icon"><i class="bi bi-arrow-left-circle"></i></div>
      <h3>Select an Endpoint</h3>
      <p>Choose an endpoint from the sidebar to view docs and test it</p>
    </div>
    <div id="ep-doc"></div>
  </div>
</div>

<!-- OPENAPI CUSTOM EXPORT MODAL -->
<div id="oapi-modal">
  <div class="oapi-backdrop" id="oapi-backdrop"></div>
  <div class="oapi-box">
    <div class="oapi-box-hdr">
      <i class="bi bi-file-earmark-code" style="font-size:18px;color:#6366f1"></i>
      <h3>Custom OpenAPI Export</h3>
      <span class="oapi-box-sub" id="oapi-box-sub">Select endpoints to include</span>
      <button class="oapi-close-btn" id="oapi-modal-close"><i class="bi bi-x-lg"></i></button>
    </div>
    <div class="oapi-box-ctrl">
      <i class="bi bi-search" style="color:#475569;font-size:12px;flex-shrink:0"></i>
      <input type="search" id="oapi-modal-search" placeholder="Filter by name, path or module…">
      <button class="oapi-sel-btn" id="oapi-sel-all">Select All</button>
      <button class="oapi-sel-btn" id="oapi-sel-none">Clear All</button>
      <span id="oapi-sel-count">0 selected</span>
    </div>
    <div class="oapi-ep-list" id="oapi-ep-list"></div>
    <div class="oapi-box-footer">
      <div class="oapi-footer-info">
        <strong id="oapi-footer-cnt">0</strong> endpoints selected across
        <strong id="oapi-footer-mods">0</strong> modules
      </div>
      <button class="oapi-dl-btn" id="oapi-dl-custom" disabled>
        <i class="bi bi-download"></i> Download OpenAPI
      </button>
    </div>
  </div>
</div>

<script>
"use strict";
var ALL=[],USERS=[],CUR=null,MOD=null,MF='ALL';
var MORD=['GET','POST','PUT','PATCH','DELETE'];

var MMETA={
  sale:        {ic:'bi-cart3',        c:'#10b981',bg:'#ecfdf5',col:'#059669'},
  purchase:    {ic:'bi-bag-check',    c:'#10b981',bg:'#ecfdf5',col:'#059669'},
  account:     {ic:'bi-calculator',   c:'#3b82f6',bg:'#eff6ff',col:'#1d4ed8'},
  expense:     {ic:'bi-credit-card',  c:'#3b82f6',bg:'#eff6ff',col:'#1d4ed8'},
  stock:       {ic:'bi-boxes',        c:'#f97316',bg:'#fff7ed',col:'#c2410c'},
  inventory:   {ic:'bi-boxes',        c:'#f97316',bg:'#fff7ed',col:'#c2410c'},
  product:     {ic:'bi-box-seam',     c:'#f97316',bg:'#fff7ed',col:'#c2410c'},
  hr:          {ic:'bi-people',       c:'#8b5cf6',bg:'#f5f3ff',col:'#6d28d9'},
  employee:    {ic:'bi-person-badge', c:'#8b5cf6',bg:'#f5f3ff',col:'#6d28d9'},
  payroll:     {ic:'bi-cash-coin',    c:'#8b5cf6',bg:'#f5f3ff',col:'#6d28d9'},
  mrp:         {ic:'bi-gear-wide',    c:'#ef4444',bg:'#fef2f2',col:'#b91c1c'},
  manufacturing:{ic:'bi-gear-wide',   c:'#ef4444',bg:'#fef2f2',col:'#b91c1c'},
  maintenance: {ic:'bi-wrench',       c:'#ef4444',bg:'#fef2f2',col:'#b91c1c'},
  repair:      {ic:'bi-tools',        c:'#ef4444',bg:'#fef2f2',col:'#b91c1c'},
  project:     {ic:'bi-kanban',       c:'#a855f7',bg:'#fdf4ff',col:'#7e22ce'},
  crm:         {ic:'bi-person-rolodex',c:'#06b6d4',bg:'#ecfeff',col:'#0e7490'},
  website:     {ic:'bi-globe',        c:'#06b6d4',bg:'#ecfeff',col:'#0e7490'},
  mail:        {ic:'bi-envelope',     c:'#64748b',bg:'#f8fafc',col:'#475569'},
  calendar:    {ic:'bi-calendar3',    c:'#6366f1',bg:'#eef2ff',col:'#4338ca'},
  helpdesk:    {ic:'bi-headset',      c:'#f59e0b',bg:'#fffbeb',col:'#d97706'},
  fleet:       {ic:'bi-car-front',    c:'#64748b',bg:'#f8fafc',col:'#334155'},
  quality:     {ic:'bi-award',        c:'#10b981',bg:'#ecfdf5',col:'#059669'},
  res:         {ic:'bi-building',     c:'#64748b',bg:'#f8fafc',col:'#475569'},
  base:        {ic:'bi-database',     c:'#64748b',bg:'#f8fafc',col:'#475569'},
  web:         {ic:'bi-window',       c:'#6366f1',bg:'#eef2ff',col:'#4338ca'},
  general:     {ic:'bi-braces',       c:'#6366f1',bg:'#eef2ff',col:'#4338ca'},
};
var DEFT={ic:'bi-braces-asterisk',c:'#6366f1',bg:'#eef2ff',col:'#4338ca'};

function getMeta(mod){
  if(!mod) return DEFT;
  var n=mod.toLowerCase();
  if(MMETA[n]) return MMETA[n];
  for(var k in MMETA){ if(n.startsWith(k)||k.startsWith(n)) return MMETA[k]; }
  return DEFT;
}

function rpc(model,method,args,kw){
  return fetch('/web/dataset/call_kw',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({jsonrpc:'2.0',method:'call',id:Date.now(),
      params:{model:model,method:method,args:args||[],kwargs:kw||{}}})
  }).then(function(r){return r.json();}).then(function(d){
    if(d.error) throw new Error((d.error.data&&d.error.data.message)||d.error.message||'RPC error');
    return d.result;
  });
}

function esc(s){
  if(s==null) return '';
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function fmt(n){
  if(!n||n==='general') return 'General';
  return n.split('_').map(function(p){return p.charAt(0).toUpperCase()+p.slice(1);}).join(' ');
}

function fmtJson(s){
  if(!s||!s.trim()) return '';
  try{return JSON.stringify(JSON.parse(s),null,2);}catch(e){return s;}
}

function inferMod(ep){
  if(ep.module_name&&ep.module_name.trim()&&ep.module_name!=='general')
    return ep.module_name.trim();
  var path=(ep.path||'').replace(/^\//,'');
  var p=path.split('/');
  return (p[0]&&p[0]!=='')?p[0]:'general';
}

function groupBy(eps){
  var g={};
  eps.forEach(function(ep){
    var k=inferMod(ep);
    if(!g[k]) g[k]=[];
    g[k].push(ep);
  });
  return g;
}

// ── LOAD ──
async function loadData(){
  try{
    var res=await Promise.all([
      rpc('api.endpoint','search_read',[[['active','=',true]]],{
        fields:['name','path','method','version','description','module_name','model_name',
                'sample_request','sample_response','path_params_description',
                'endpoint_notes','full_endpoint_url','authenticated_only'],
        order:'module_name,method,path',limit:10000
      }),
      // api_key is admin-only: for anyone else this read is refused, so the docs load without users.
      rpc('api.user','search_read',[[['active','=',true]]],{
        fields:['name','api_key','api_key_prefix']
      }).catch(function(){return [];})
    ]);
    ALL=res[0]||[];
    USERS=res[1]||[];
    var g=groupBy(ALL);
    var ms=Object.keys(g).length;
    var mset={};
    ALL.forEach(function(ep){mset[ep.method]=true;});
    document.getElementById('s-mods').textContent=ms;
    document.getElementById('s-eps').textContent=ALL.length;
    document.getElementById('s-meth').textContent=Object.keys(mset).length;
    document.getElementById('h-mods').textContent=ms;
    document.getElementById('h-eps').textContent=ALL.length;
    renderLanding(ALL);
    populateOapiModMenu();
    populateCodeModMenu();
  }catch(e){
    document.getElementById('modules-grid').innerHTML=
      '<div class="loading" style="color:#ef4444"><i class="bi bi-exclamation-triangle" style="font-size:24px;display:block;margin-bottom:8px"></i>'+esc(e.message)+'</div>';
  }
}

// ── LANDING ──
function renderLanding(eps){
  var g=groupBy(eps);
  var keys=Object.keys(g).sort();
  document.getElementById('ctrl-sub').textContent='— '+keys.length+' module'+(keys.length!==1?'s':'');
  if(!keys.length){
    document.getElementById('modules-grid').innerHTML='<div class="loading">No endpoints found. Run a module scan first.</div>';
    return;
  }
  var html='';
  keys.forEach(function(mod){
    var meps=g[mod];
    var meta=getMeta(mod);
    var counts={};
    meps.forEach(function(ep){counts[ep.method]=(counts[ep.method]||0)+1;});
    var chips='';
    MORD.forEach(function(m){
      if(counts[m]) chips+='<span class="mch mch-'+m+'">'+m+' <strong>'+counts[m]+'</strong></span>';
    });
    var preview=meps.slice(0,3).map(function(ep){return ep.path||'';}).filter(Boolean).join('\n');
    html+='<div class="mod-card" data-mod="'+esc(mod)+'" style="--mc:'+meta.c+';--mi-bg:'+meta.bg+';--mi-col:'+meta.col+'">';
    html+='<div class="mc-row1">';
    html+='<div class="mc-icon"><i class="bi '+meta.ic+'"></i></div>';
    html+='<div class="mc-info"><div class="mc-name">'+esc(fmt(mod))+'</div><div class="mc-key">'+esc(mod)+'</div></div>';
    html+='<div class="mc-badge">'+meps.length+'</div>';
    html+='</div>';
    html+='<div class="mc-methods">'+chips+'</div>';
    if(preview) html+='<div class="mc-paths">'+esc(preview)+'</div>';
    html+='<div class="mc-foot">Explore endpoints <i class="bi bi-arrow-right"></i></div>';
    html+='</div>';
  });
  document.getElementById('modules-grid').innerHTML=html;
}

document.getElementById('modules-grid').addEventListener('click',function(e){
  var c=e.target.closest('.mod-card');
  if(c) openModule(c.getAttribute('data-mod'));
});

document.getElementById('landing-search').addEventListener('input',function(){
  var q=this.value.toLowerCase().trim();
  if(!q){renderLanding(ALL);return;}
  var g=groupBy(ALL),filtered=[];
  Object.keys(g).forEach(function(mod){
    var mm=mod.toLowerCase().includes(q)||fmt(mod).toLowerCase().includes(q);
    var em=g[mod].filter(function(ep){
      return(ep.name||'').toLowerCase().includes(q)||(ep.path||'').toLowerCase().includes(q);
    });
    if(mm) filtered=filtered.concat(g[mod]);
    else if(em.length) filtered=filtered.concat(em);
  });
  renderLanding(filtered);
});

// ── DETAIL ──
function openModule(mod){
  MOD=mod; CUR=null; MF='ALL';
  document.getElementById('view-landing').style.display='none';
  document.getElementById('view-detail').style.display='flex';
  document.getElementById('sb-mod').textContent=fmt(mod);
  document.getElementById('sidebar-search').value='';
  var meps=ALL.filter(function(ep){return inferMod(ep)===mod;});
  document.getElementById('sb-cnt').textContent=meps.length+' endpoints';
  document.querySelectorAll('.mfil').forEach(function(t){
    t.className='mfil'+(t.getAttribute('data-m')==='ALL'?' mf-ALL':'');
  });
  renderSidebar(meps);
  document.getElementById('ep-welcome').style.display='flex';
  document.getElementById('ep-doc').style.display='none';
}

function showLanding(){
  document.getElementById('view-detail').style.display='none';
  document.getElementById('view-landing').style.display='flex';
}

document.getElementById('btn-back').addEventListener('click',showLanding);

function renderSidebar(eps){
  var q=document.getElementById('sidebar-search').value.toLowerCase().trim();
  var filtered=eps;
  if(q) filtered=eps.filter(function(ep){
    return(ep.name||'').toLowerCase().includes(q)||(ep.path||'').toLowerCase().includes(q);
  });
  if(MF!=='ALL') filtered=filtered.filter(function(ep){return ep.method===MF;});
  var list=document.getElementById('ep-list');
  if(!filtered.length){list.innerHTML='<div class="empty">No endpoints match</div>';return;}
  var byModel={};
  filtered.forEach(function(ep){
    var k=ep.model_name||'General';
    if(!byModel[k]) byModel[k]=[];
    byModel[k].push(ep);
  });
  var html='';
  Object.keys(byModel).sort().forEach(function(mn){
    var meps=byModel[mn].slice().sort(function(a,b){
      return(MORD.indexOf(a.method)-MORD.indexOf(b.method))||((a.path||'').localeCompare(b.path||''));
    });
    var gid='g_'+mn.replace(/[^a-z0-9]/gi,'_');
    html+='<div class="grp-hdr" data-gid="'+esc(gid)+'"><span>'+esc(mn)+'</span><span class="grp-cnt">'+meps.length+'</span></div>';
    html+='<div id="'+esc(gid)+'" class="grp-body">';
    meps.forEach(function(ep){
      var act=CUR&&CUR.id===ep.id?' active':'';
      html+='<button class="ep-btn'+act+'" data-epid="'+ep.id+'">';
      html+='<span class="mb mb-'+esc(ep.method)+'">'+esc(ep.method)+'</span>';
      html+='<span class="ep-path" title="'+esc(ep.path)+'">'+esc(ep.path)+'</span>';
      html+='</button>';
    });
    html+='</div>';
  });
  list.innerHTML=html;
}

document.getElementById('ep-list').addEventListener('click',function(e){
  var h=e.target.closest('.grp-hdr');
  if(h){var b=document.getElementById(h.getAttribute('data-gid'));if(b) b.classList.toggle('collapsed');return;}
  var btn=e.target.closest('.ep-btn');
  if(btn) selectEp(parseInt(btn.getAttribute('data-epid'),10));
});

document.getElementById('sidebar-search').addEventListener('input',function(){
  renderSidebar(ALL.filter(function(ep){return inferMod(ep)===MOD;}));
});

document.getElementById('method-tabs').addEventListener('click',function(e){
  var tab=e.target.closest('.mfil');
  if(!tab) return;
  MF=tab.getAttribute('data-m');
  document.querySelectorAll('.mfil').forEach(function(t){t.className='mfil';});
  tab.className='mfil mf-'+MF;
  renderSidebar(ALL.filter(function(ep){return inferMod(ep)===MOD;}));
});

// ── SELECT EP ──
function selectEp(id){
  CUR=null;
  for(var i=0;i<ALL.length;i++){if(ALL[i].id===id){CUR=ALL[i];break;}}
  if(!CUR) return;
  document.querySelectorAll('.ep-btn').forEach(function(b){b.classList.remove('active');});
  var ab=document.querySelector('[data-epid="'+id+'"]');
  if(ab) ab.classList.add('active');
  document.getElementById('ep-welcome').style.display='none';
  var doc=document.getElementById('ep-doc');
  doc.style.display='block';
  doc.innerHTML=buildDoc(CUR);
  document.getElementById('detail-main').scrollTop=0;
}

// ── BUILD DOC ──
function buildDoc(ep){
  var hasBody=['POST','PUT','PATCH'].indexOf(ep.method)!==-1;
  var hasId=(ep.path||'').indexOf('<int:id>')!==-1||(ep.path||'').indexOf('{id}')!==-1;
  var sr=fmtJson(ep.sample_request),sres=fmtJson(ep.sample_response);
  var uopts='<option value="">— No auth —</option>';
  USERS.forEach(function(u){
    uopts+='<option value="'+esc(u.api_key||'')+'">'+esc(u.name)+' ('+esc(u.api_key_prefix||'—')+'…)</option>';
  });
  var authBadge=ep.authenticated_only
    ?'<span class="auth-badge auth-lock"><i class="bi bi-lock-fill"></i> Auth Required</span>'
    :'<span class="auth-badge auth-ok"><i class="bi bi-unlock-fill"></i> Public</span>';
  var params='';
  if(ep.path_params_description&&ep.path_params_description.trim()){
    params='<div class="doc-sec"><div class="sec-lbl"><i class="bi bi-signpost"></i> Path Parameters</div>'
          +'<div class="notes-blk">'+esc(ep.path_params_description)+'</div></div>';
  }else if(hasId){
    params='<div class="doc-sec"><div class="sec-lbl"><i class="bi bi-signpost"></i> Path Parameters</div>'
          +'<table class="params-tbl"><thead><tr><th>Name</th><th>Type</th><th>Required</th><th>Description</th></tr></thead>'
          +'<tbody><tr><td><code>id</code></td><td>integer</td><td>&#10003;</td><td>Record ID</td></tr></tbody></table></div>';
  }
  var ridF=hasId
    ?'<div class="sf"><label class="sf-lbl">Record ID</label><input type="number" id="try-rid" class="sf-input" placeholder="e.g. 1"></div>':'';
  var bodyF=hasBody
    ?'<div class="doc-sec" style="margin-bottom:0"><div class="sec-lbl">Request Body (JSON)</div>'
     +'<textarea id="try-body" class="sf-ta">'+esc(sr||'{\n  \n}')+'</textarea></div>':'';
  // Query params panel — shown for GET and DELETE
  var hasQp=(ep.method==='GET'||ep.method==='DELETE');
  var qpF=hasQp
    ?'<div class="qp-wrap">'
     +'<div class="qp-hdr">'
     +'<span class="qp-lbl"><i class="bi bi-filter"></i> Query Parameters</span>'
     +'<button class="qp-add-btn" id="qp-add-btn"><i class="bi bi-plus-lg"></i> Add param</button>'
     +'</div>'
     +'<div id="qp-rows"><div class="qp-empty">No params — click Add param to begin</div></div>'
     +'<div class="qp-preview" id="qp-preview" style="display:none"></div>'
     +'</div>':'';

  return '<div class="doc-hdr">'
    +'<div class="method-path">'
    +'<span class="mbl mbl-'+esc(ep.method)+'">'+esc(ep.method)+'</span>'
    +'<code class="doc-path">'+esc(ep.full_endpoint_url||ep.path)+'</code>'
    +authBadge+'</div>'
    +'<div class="doc-name">'+esc(ep.name)+'</div>'
    +(ep.description?'<div class="doc-desc">'+esc(ep.description)+'</div>':'')
    +'</div>'
    +params
    +(sr?'<div class="doc-sec"><div class="sec-lbl"><i class="bi bi-arrow-up-circle"></i> Sample Request</div><div class="code-blk">'+esc(sr)+'</div></div>':'')
    +(sres?'<div class="doc-sec"><div class="sec-lbl"><i class="bi bi-arrow-down-circle"></i> Sample Response</div><div class="code-blk">'+esc(sres)+'</div></div>':'')
    +(ep.endpoint_notes&&ep.endpoint_notes.trim()?'<div class="doc-sec"><div class="sec-lbl"><i class="bi bi-info-circle"></i> Notes</div><div class="notes-blk">'+esc(ep.endpoint_notes)+'</div></div>':'')
    +'<div class="doc-sec"><div class="sandbox">'
    +'<div class="sand-hdr"><span class="sand-title"><i class="bi bi-terminal-fill"></i> API Sandbox</span></div>'
    +'<div class="sand-body">'
    +'<div class="sand-row">'
    +'<div class="sf" style="flex:1;min-width:180px"><label class="sf-lbl">API User</label>'
    +'<select id="try-user" class="sf-select" style="width:100%">'+uopts+'</select></div>'
    +ridF
    +'<div class="sf"><label class="sf-lbl">&nbsp;</label>'
    +'<button id="try-send-btn"><i class="bi bi-play-fill"></i> Send</button></div>'
    +'</div>'
    +qpF
    +bodyF
    +'<div id="try-response">'
    +'<div class="resp-bar"><div class="resp-left"><div id="try-status"></div><span class="resp-time" id="try-time"></span></div>'
    +'<button class="btn-copy" id="try-copy-btn"><i class="bi bi-clipboard"></i> Copy</button></div>'
    +'<pre id="try-out"></pre>'
    +'</div></div></div></div>';
}

// ── QUERY PARAMS ──
function addQpRow(key,val){
  var rows=document.getElementById('qp-rows');
  if(!rows) return;
  // Remove empty-state placeholder
  var empty=rows.querySelector('.qp-empty');
  if(empty) empty.remove();
  var d=document.createElement('div');
  d.className='qp-row';
  d.innerHTML='<input type="text" class="qp-key" placeholder="key" value="'+esc(key||'')+'">'
    +'<input type="text" class="qp-val" placeholder="value" value="'+esc(val||'')+'">'
    +'<button class="qp-rm" title="Remove"><i class="bi bi-x"></i></button>';
  rows.appendChild(d);
  // Live preview update
  d.querySelector('.qp-key').addEventListener('input',updateQpPreview);
  d.querySelector('.qp-val').addEventListener('input',updateQpPreview);
  updateQpPreview();
}

function getQpString(){
  var rows=document.querySelectorAll('#qp-rows .qp-row');
  var parts=[];
  rows.forEach(function(row){
    var k=(row.querySelector('.qp-key').value||'').trim();
    var v=(row.querySelector('.qp-val').value||'').trim();
    if(k) parts.push(encodeURIComponent(k)+'='+encodeURIComponent(v));
  });
  return parts.join('&');
}

function updateQpPreview(){
  var prev=document.getElementById('qp-preview');
  if(!prev) return;
  var qs=getQpString();
  if(!qs){prev.style.display='none';return;}
  var base=CUR?(CUR.full_endpoint_url||CUR.path||''):'';
  prev.style.display='block';
  prev.textContent='? '+qs;
  prev.title=base+'?'+qs;
}

// ── SANDBOX ──
document.getElementById('ep-doc').addEventListener('click',function(e){
  if(e.target.closest('#try-send-btn')) doTry();
  if(e.target.closest('#try-copy-btn')) cpRes();
  if(e.target.closest('#qp-add-btn')) addQpRow();
  var rm=e.target.closest('.qp-rm');
  if(rm){
    rm.closest('.qp-row').remove();
    var rows=document.getElementById('qp-rows');
    if(rows&&!rows.querySelector('.qp-row'))
      rows.innerHTML='<div class="qp-empty">No params — click Add param to begin</div>';
    updateQpPreview();
  }
});

async function doTry(){
  if(!CUR) return;
  var btn=document.getElementById('try-send-btn');
  if(btn){btn.disabled=true;btn.innerHTML='<i class="bi bi-hourglass-split"></i> Sending…';}
  var token=((document.getElementById('try-user')||{}).value)||'';
  var rid=(((document.getElementById('try-rid')||{}).value)||'').trim();
  var body=(((document.getElementById('try-body')||{}).value)||'').trim();
  var url=CUR.full_endpoint_url||'';
  if(!url){alert('No URL available');if(btn){btn.disabled=false;btn.innerHTML='<i class="bi bi-play-fill"></i> Send';}return;}
  if(rid) url=url.replace('<int:id>',rid).replace('{id}',rid);
  // Append query params
  var qs=getQpString();
  if(qs) url+=(url.indexOf('?')===-1?'?':'&')+qs;
  var headers={'Content-Type':'application/json'};
  if(token) headers['Authorization']='Bearer '+token;
  var method=CUR.method||'GET';
  var opts={method:method,headers:headers};
  if(['POST','PUT','PATCH'].indexOf(method)!==-1&&body) opts.body=body;
  var rEl=document.getElementById('try-response');
  var sEl=document.getElementById('try-status');
  var tEl=document.getElementById('try-time');
  var oEl=document.getElementById('try-out');
  if(rEl) rEl.style.display='block';
  if(sEl) sEl.innerHTML='<span style="color:#64748b;font-size:12px">Sending…</span>';
  if(tEl) tEl.textContent='';
  if(oEl) oEl.textContent='';
  try{
    var t0=performance.now();
    var res=await fetch(url,opts);
    var ms=Math.round(performance.now()-t0);
    var txt=await res.text();
    try{txt=JSON.stringify(JSON.parse(txt),null,2);}catch(e){}
    var sc=res.status;
    var cls=sc<300?'sok':sc<500?'swarn':'serr';
    if(sEl) sEl.innerHTML='<span class="'+cls+'">'+sc+' '+esc(res.statusText)+'</span>';
    if(tEl) tEl.textContent=ms+' ms';
    if(oEl){oEl.textContent=txt;oEl.style.color=sc<300?'#4ade80':sc<500?'#fb923c':'#f87171';}
  }catch(e){
    if(sEl) sEl.innerHTML='<span class="serr"><i class="bi bi-exclamation-circle"></i> Error</span>';
    if(oEl){oEl.textContent=e.message||String(e);oEl.style.color='#f87171';}
  }
  if(btn){btn.disabled=false;btn.innerHTML='<i class="bi bi-play-fill"></i> Send';}
}

function cpRes(){
  var el=document.getElementById('try-out');
  if(!el) return;
  var t=el.textContent;
  var btn=document.getElementById('try-copy-btn');
  if(navigator.clipboard){
    navigator.clipboard.writeText(t).then(function(){
      if(btn){btn.innerHTML='<i class="bi bi-check"></i> Copied!';setTimeout(function(){btn.innerHTML='<i class="bi bi-clipboard"></i> Copy';},2000);}
    }).catch(function(){fbCopy(t);});
  }else fbCopy(t);
}
function fbCopy(t){
  var ta=document.createElement('textarea');ta.value=t;ta.style.cssText='position:fixed;opacity:0;';
  document.body.appendChild(ta);ta.select();try{document.execCommand('copy');}catch(e){}document.body.removeChild(ta);
}

loadData();

// ── OPENAPI DROPDOWN ──
var oapiMenuOpen=false;
var oapiSubOpen=false;

document.getElementById('oapi-toggle-btn').addEventListener('click',function(e){
  e.stopPropagation();
  oapiMenuOpen=!oapiMenuOpen;
  document.getElementById('oapi-menu').classList.toggle('open',oapiMenuOpen);
});

document.addEventListener('click',function(){
  if(oapiMenuOpen){
    oapiMenuOpen=false;
    document.getElementById('oapi-menu').classList.remove('open');
  }
});

document.getElementById('oapi-menu').addEventListener('click',function(e){e.stopPropagation();});

document.getElementById('oapi-dl-all').addEventListener('click',function(){
  window.location.href='/api/openapi.json';
  oapiMenuOpen=false;
  document.getElementById('oapi-menu').classList.remove('open');
});

document.getElementById('oapi-dl-code-all').addEventListener('click',function(){
  window.location.href='/api/custom-code.py';
  oapiMenuOpen=false;
  document.getElementById('oapi-menu').classList.remove('open');
});

var codeModSubOpen=false;
document.getElementById('oapi-dl-code-mod-trigger').addEventListener('click',function(){
  codeModSubOpen=!codeModSubOpen;
  document.getElementById('oapi-code-mod-subpanel').classList.toggle('open',codeModSubOpen);
  var chev=document.getElementById('oapi-code-mod-chevron');
  if(chev) chev.style.transform=codeModSubOpen?'rotate(180deg)':'';
});

function populateCodeModMenu(){
  var g=groupBy(ALL);
  var keys=Object.keys(g).sort();
  var html='<div class="oapi-section-lbl">'+keys.length+' modules</div>';
  keys.forEach(function(mod){
    var meta=getMeta(mod);
    html+='<div class="oapi-code-mod-item" data-mod="'+esc(mod)+'">'
      +'<i class="bi '+meta.ic+'" style="color:'+meta.c+'"></i>'
      +esc(fmt(mod))
      +'<span class="oapi-mod-cnt">'+g[mod].length+'</span>'
      +'</div>';
  });
  document.getElementById('oapi-code-mod-subpanel').innerHTML=html;
}

document.getElementById('oapi-code-mod-subpanel').addEventListener('click',function(e){
  var item=e.target.closest('.oapi-code-mod-item');
  if(!item) return;
  var mod=item.getAttribute('data-mod');
  window.location.href='/api/custom-code.py?module='+encodeURIComponent(mod);
  oapiMenuOpen=false;
  document.getElementById('oapi-menu').classList.remove('open');
});

document.getElementById('oapi-by-mod-trigger').addEventListener('click',function(){
  oapiSubOpen=!oapiSubOpen;
  document.getElementById('oapi-mod-subpanel').classList.toggle('open',oapiSubOpen);
  var chev=document.getElementById('oapi-mod-chevron');
  if(chev) chev.style.transform=oapiSubOpen?'rotate(180deg)':'';
});

function populateOapiModMenu(){
  var g=groupBy(ALL);
  var keys=Object.keys(g).sort();
  var html='<div class="oapi-section-lbl">'+keys.length+' modules</div>';
  keys.forEach(function(mod){
    var meta=getMeta(mod);
    html+='<div class="oapi-mod-item" data-mod="'+esc(mod)+'">'
      +'<i class="bi '+meta.ic+'" style="color:'+meta.c+'"></i>'
      +esc(fmt(mod))
      +'<span class="oapi-mod-cnt">'+g[mod].length+'</span>'
      +'</div>';
  });
  document.getElementById('oapi-mod-subpanel').innerHTML=html;
}

document.getElementById('oapi-mod-subpanel').addEventListener('click',function(e){
  var item=e.target.closest('.oapi-mod-item');
  if(!item) return;
  var mod=item.getAttribute('data-mod');
  window.location.href='/api/openapi.json?module='+encodeURIComponent(mod);
  oapiMenuOpen=false;
  document.getElementById('oapi-menu').classList.remove('open');
});

// ── CUSTOM EXPORT MODAL ──
var oapiChecked={};  // id -> true

document.getElementById('oapi-custom-trigger').addEventListener('click',function(){
  oapiMenuOpen=false;
  document.getElementById('oapi-menu').classList.remove('open');
  openOapiModal();
});

document.getElementById('oapi-modal-close').addEventListener('click',closeOapiModal);
document.getElementById('oapi-backdrop').addEventListener('click',closeOapiModal);

function openOapiModal(){
  oapiChecked={};
  document.getElementById('oapi-modal-search').value='';
  document.getElementById('oapi-modal').classList.add('open');
  renderOapiList(ALL);
  updateOapiFooter();
}

function closeOapiModal(){
  document.getElementById('oapi-modal').classList.remove('open');
}

function renderOapiList(eps){
  var g=groupBy(eps);
  var keys=Object.keys(g).sort();
  if(!keys.length){
    document.getElementById('oapi-ep-list').innerHTML=
      '<div style="text-align:center;padding:40px;color:#64748b;font-size:13px">No endpoints match</div>';
    return;
  }
  var html='';
  keys.forEach(function(mod){
    var meps=g[mod];
    var meta=getMeta(mod);
    // Count how many in this group are checked
    var allInGroup=meps.every(function(ep){return oapiChecked[ep.id];});
    html+='<div class="oapi-grp-hdr">'
      +'<input type="checkbox" class="oapi-grp-chk" data-grpmod="'+esc(mod)+'"'+(allInGroup?' checked':'')+' title="Select all in '+esc(fmt(mod))+'">'
      +'<i class="bi '+meta.ic+'" style="color:'+meta.c+'"></i>'
      +'<span>'+esc(fmt(mod))+'</span>'
      +'<span class="oapi-grp-cnt">'+meps.length+'</span>'
      +'</div>';
    meps.slice().sort(function(a,b){
      return(MORD.indexOf(a.method)-MORD.indexOf(b.method))||((a.path||'').localeCompare(b.path||''));
    }).forEach(function(ep){
      html+='<div class="oapi-ep-row" data-epid="'+ep.id+'">'
        +'<input type="checkbox" data-epchk="'+ep.id+'"'+(oapiChecked[ep.id]?' checked':'')+'>'
        +'<span class="mb mb-'+esc(ep.method)+'">'+esc(ep.method)+'</span>'
        +'<span class="oapi-ep-name" title="'+esc(ep.name)+'">'+esc(ep.name||ep.path)+'</span>'
        +'<span class="oapi-ep-path" title="'+esc(ep.path)+'">'+esc(ep.path)+'</span>'
        +'</div>';
    });
  });
  document.getElementById('oapi-ep-list').innerHTML=html;
}

document.getElementById('oapi-ep-list').addEventListener('change',function(e){
  var chk=e.target.closest('[data-epchk]');
  if(chk){
    var id=parseInt(chk.getAttribute('data-epchk'),10);
    if(chk.checked) oapiChecked[id]=true;
    else delete oapiChecked[id];
    updateOapiFooter();
    return;
  }
  var grpChk=e.target.closest('[data-grpmod]');
  if(grpChk){
    var mod=grpChk.getAttribute('data-grpmod');
    var meps=ALL.filter(function(ep){return inferMod(ep)===mod;});
    meps.forEach(function(ep){
      if(grpChk.checked) oapiChecked[ep.id]=true;
      else delete oapiChecked[ep.id];
    });
    // Sync individual checkboxes
    document.querySelectorAll('#oapi-ep-list [data-epchk]').forEach(function(cb){
      var id=parseInt(cb.getAttribute('data-epchk'),10);
      cb.checked=!!oapiChecked[id];
    });
    updateOapiFooter();
  }
});

// Clicking a row toggles its checkbox
document.getElementById('oapi-ep-list').addEventListener('click',function(e){
  if(e.target.tagName==='INPUT') return;
  var row=e.target.closest('.oapi-ep-row');
  if(!row) return;
  var id=parseInt(row.getAttribute('data-epid'),10);
  var cb=row.querySelector('[data-epchk]');
  if(!cb) return;
  cb.checked=!cb.checked;
  if(cb.checked) oapiChecked[id]=true;
  else delete oapiChecked[id];
  updateOapiFooter();
});

document.getElementById('oapi-sel-all').addEventListener('click',function(){
  var q=document.getElementById('oapi-modal-search').value.toLowerCase().trim();
  var visible=q?ALL.filter(function(ep){
    return(ep.name||'').toLowerCase().includes(q)||(ep.path||'').toLowerCase().includes(q)||inferMod(ep).toLowerCase().includes(q);
  }):ALL;
  visible.forEach(function(ep){oapiChecked[ep.id]=true;});
  document.querySelectorAll('#oapi-ep-list [data-epchk]').forEach(function(cb){
    var id=parseInt(cb.getAttribute('data-epchk'),10);
    cb.checked=!!oapiChecked[id];
  });
  document.querySelectorAll('#oapi-ep-list [data-grpmod]').forEach(function(cb){cb.checked=true;});
  updateOapiFooter();
});

document.getElementById('oapi-sel-none').addEventListener('click',function(){
  oapiChecked={};
  document.querySelectorAll('#oapi-ep-list input[type=checkbox]').forEach(function(cb){cb.checked=false;});
  updateOapiFooter();
});

document.getElementById('oapi-modal-search').addEventListener('input',function(){
  var q=this.value.toLowerCase().trim();
  var filtered=q?ALL.filter(function(ep){
    return(ep.name||'').toLowerCase().includes(q)||(ep.path||'').toLowerCase().includes(q)||inferMod(ep).toLowerCase().includes(q);
  }):ALL;
  renderOapiList(filtered);
  // Re-apply checked state
  document.querySelectorAll('#oapi-ep-list [data-epchk]').forEach(function(cb){
    var id=parseInt(cb.getAttribute('data-epchk'),10);
    cb.checked=!!oapiChecked[id];
  });
});

function updateOapiFooter(){
  var ids=Object.keys(oapiChecked).map(Number).filter(function(id){return oapiChecked[id];});
  var cnt=ids.length;
  document.getElementById('oapi-sel-count').textContent=cnt+' selected';
  document.getElementById('oapi-footer-cnt').textContent=cnt;
  // Count unique modules
  var mods={};
  ids.forEach(function(id){
    var ep=ALL.find(function(e){return e.id===id;});
    if(ep) mods[inferMod(ep)]=true;
  });
  document.getElementById('oapi-footer-mods').textContent=Object.keys(mods).length;
  var dlBtn=document.getElementById('oapi-dl-custom');
  dlBtn.disabled=cnt===0;
}

document.getElementById('oapi-dl-custom').addEventListener('click',function(){
  var ids=Object.keys(oapiChecked).map(Number).filter(function(id){return oapiChecked[id];});
  if(!ids.length) return;
  window.location.href='/api/openapi.json?ids='+encodeURIComponent(ids.join(','));
  closeOapiModal();
});

// ── BULK GENERATE ──
var BGEN_DATA=[];   // endpoints needing generation
var BGEN_RUNNING=false;
var BGEN_CANCELLED=false;
var BGEN_DONE=false;

document.getElementById('bulk-gen-btn').addEventListener('click',openBgenModal);
document.getElementById('bgen-close').addEventListener('click',closeBgenModal);
document.getElementById('bgen-cancel-btn').addEventListener('click',closeBgenModal);
document.getElementById('bgen-backdrop').addEventListener('click',closeBgenModal);

function openBgenModal(){
  BGEN_RUNNING=false; BGEN_CANCELLED=false; BGEN_DONE=false;
  document.getElementById('bgen-modal').style.display='flex';
  document.getElementById('bgen-subtitle').textContent='Loading endpoints…';
  document.getElementById('bgen-stat-needs').textContent='—';
  document.getElementById('bgen-stat-has').textContent='—';
  document.getElementById('bgen-stat-done').textContent='0';
  document.getElementById('bgen-ep-list').innerHTML='<div style="padding:24px;text-align:center;color:#475569;font-size:13px;"><i class="bi bi-hourglass-split"></i> Loading…</div>';
  document.getElementById('bgen-start-btn').disabled=true;
  document.getElementById('bgen-start-btn').style.opacity='.5';
  document.getElementById('bgen-start-btn').style.background='#7c3aed';
  document.getElementById('bgen-start-btn').innerHTML='<i class="bi bi-stars"></i> Generate';
  document.getElementById('bgen-progress-wrap').style.display='none';
  document.getElementById('bgen-footer-msg').textContent='';
  document.getElementById('bgen-provider-bar').style.display='none';
  fetch('/api/bulk-generate/preview')
    .then(function(r){return r.json();})
    .then(function(d){
      BGEN_DATA=d.needs_generation||[];
      document.getElementById('bgen-stat-needs').textContent=BGEN_DATA.length;
      document.getElementById('bgen-stat-has').textContent=d.already_has_code||0;
      if(d.provider){
        document.getElementById('bgen-provider-name').textContent=d.provider;
        document.getElementById('bgen-provider-bar').style.display='block';
      }
      if(BGEN_DATA.length===0){
        document.getElementById('bgen-subtitle').textContent='All endpoints already have custom code';
        document.getElementById('bgen-ep-list').innerHTML='<div style="padding:32px;text-align:center;color:#22c55e;font-size:13px;"><i class="bi bi-check-circle-fill" style="font-size:20px;display:block;margin-bottom:8px;"></i>Nothing to generate — all endpoints have custom code.</div>';
      } else {
        document.getElementById('bgen-subtitle').textContent=BGEN_DATA.length+' endpoint'+(BGEN_DATA.length===1?'':'s')+' will be processed';
        renderBgenList(BGEN_DATA);
        document.getElementById('bgen-start-btn').disabled=false;
        document.getElementById('bgen-start-btn').style.opacity='1';
      }
    })
    .catch(function(e){
      document.getElementById('bgen-ep-list').innerHTML='<div style="padding:24px;text-align:center;color:#f87171;font-size:13px;">Failed to load: '+esc(e.message)+'</div>';
    });
}

function closeBgenModal(){
  if(BGEN_RUNNING){ BGEN_CANCELLED=true; BGEN_RUNNING=false; }
  document.getElementById('bgen-modal').style.display='none';
  BGEN_DONE=false;
}

function renderBgenList(eps){
  var MCLR={GET:'#22c55e',POST:'#4faff5',PUT:'#f0a020',PATCH:'#f0a020',DELETE:'#f87171'};
  var html='';
  eps.forEach(function(ep){
    var mc=MCLR[ep.method]||'#94a3b8';
    html+='<div id="bgen-row-'+ep.id+'" style="display:flex;align-items:center;gap:10px;padding:8px 20px;border-bottom:1px solid #1e293b;">'
      +'<span style="width:52px;font-family:monospace;font-size:10px;font-weight:800;color:'+mc+';flex-shrink:0;">'+esc(ep.method)+'</span>'
      +'<span style="flex:1;font-size:12px;color:#94a3b8;font-family:monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">'+esc('/api/v'+(ep.version||'1')+ep.path)+'</span>'
      +'<span style="font-size:11px;color:#475569;flex-shrink:0;max-width:110px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">'+esc(ep.module||'')+'</span>'
      +'<span id="bgen-status-'+ep.id+'" style="width:20px;text-align:right;flex-shrink:0;font-size:13px;"></span>'
      +'</div>';
  });
  document.getElementById('bgen-ep-list').innerHTML=html||'<div style="padding:24px;text-align:center;color:#475569;">No endpoints</div>';
}

function updateBgenRow(id, state){
  var el=document.getElementById('bgen-status-'+id);
  if(!el) return;
  if(state==='running')  el.innerHTML='<i class="bi bi-hourglass-split" style="color:#a78bfa;"></i>';
  else if(state==='ok')  el.innerHTML='<i class="bi bi-check-circle-fill" style="color:#22c55e;"></i>';
  else if(state==='err') el.innerHTML='<i class="bi bi-x-circle-fill" style="color:#f87171;"></i>';
  var row=document.getElementById('bgen-row-'+id);
  if(row && state==='running') row.style.background='#1a1f35';
  if(row && state==='ok')      row.style.background='#0a1a0f';
  if(row && state==='err')     row.style.background='#1a0a0a';
}

document.getElementById('bgen-start-btn').addEventListener('click',function(){
  // If already done, close modal
  if(BGEN_DONE){ closeBgenModal(); return; }
  if(BGEN_RUNNING||!BGEN_DATA.length) return;
  BGEN_RUNNING=true;
  BGEN_CANCELLED=false;
  BGEN_DONE=false;
  document.getElementById('bgen-start-btn').disabled=true;
  document.getElementById('bgen-start-btn').style.opacity='.5';
  document.getElementById('bgen-progress-wrap').style.display='block';
  var total=BGEN_DATA.length;
  var done=0, ok=0, failed=0;
  var ids=BGEN_DATA.map(function(e){return e.id;});

  function setProgress(){
    var pct=total>0?Math.min(100,Math.round((done/total)*100)):0;
    document.getElementById('bgen-progress-bar').style.width=pct+'%';
    document.getElementById('bgen-progress-pct').textContent=pct+'%';
    document.getElementById('bgen-stat-done').textContent=ok;
  }

  // Process one at a time so user sees live progress
  function processNext(idx){
    if(BGEN_CANCELLED) return;
    if(idx>=ids.length){
      // Done
      BGEN_RUNNING=false;
      BGEN_DONE=true;
      document.getElementById('bgen-progress-label').textContent='Complete';
      document.getElementById('bgen-footer-msg').textContent=ok+' generated, '+failed+' failed';
      document.getElementById('bgen-start-btn').innerHTML='<i class="bi bi-check-lg"></i> Done';
      document.getElementById('bgen-start-btn').disabled=false;
      document.getElementById('bgen-start-btn').style.opacity='1';
      document.getElementById('bgen-start-btn').style.background='#16a34a';
      return;
    }
    var epId=ids[idx];
    updateBgenRow(epId,'running');
    document.getElementById('bgen-progress-label').textContent='Generating '+esc(BGEN_DATA[idx].method+' /api/v'+(BGEN_DATA[idx].version||'1')+BGEN_DATA[idx].path)+'…';
    // Scroll row into view
    var row=document.getElementById('bgen-row-'+epId);
    if(row) row.scrollIntoView({block:'nearest',behavior:'smooth'});

    fetch('/web/dataset/call_kw',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({
        jsonrpc:'2.0',method:'call',id:1,
        params:{
          model:'api.endpoint',
          method:'bulk_generate_one',
          args:[[epId]],
          kwargs:{}
        }
      })
    })
    .then(function(r){return r.json();})
    .then(function(d){
      if(BGEN_CANCELLED) return;
      done++; setProgress();
      if(d.result && d.result.ok){
        ok++;
        updateBgenRow(epId,'ok');
      } else {
        failed++;
        updateBgenRow(epId,'err');
      }
      processNext(idx+1);
    })
    .catch(function(){
      if(BGEN_CANCELLED) return;
      done++; failed++; setProgress();
      updateBgenRow(epId,'err');
      processNext(idx+1);
    });
  }
  processNext(0);
});

// ── IMPORT CUSTOM CODE ──
document.getElementById('import-code-btn').addEventListener('click',function(){
  document.getElementById('import-file-input').value='';
  document.getElementById('import-file-input').click();
});

document.getElementById('import-file-input').addEventListener('change',function(){
  var file=this.files[0];
  if(!file) return;
  var btn=document.getElementById('import-code-btn');
  btn.disabled=true;
  btn.innerHTML='<i class="bi bi-hourglass-split"></i> Importing…';
  var fd=new FormData();
  fd.append('file',file);
  fd.append('csrf_token','__NEXUS_CSRF_TOKEN__');
  fetch('/api/import-custom-code',{method:'POST',body:fd})
    .then(function(r){return r.json();})
    .then(function(d){
      btn.disabled=false;
      btn.innerHTML='<i class="bi bi-upload"></i> Import Code';
      if(d.error){
        showImportToast('error','Import failed',d.error);
      } else {
        var lines=[];
        if(d.updated) lines.push(d.updated+' endpoint'+(d.updated===1?'':'s')+' updated');
        if(d.created) lines.push(d.created+' endpoint'+(d.created===1?'':'s')+' created');
        if(d.skipped) lines.push(d.skipped+' skipped (no custom code)');
        showImportToast('ok','Import complete',lines.join(' · ') || 'Nothing changed');
      }
    })
    .catch(function(e){
      btn.disabled=false;
      btn.innerHTML='<i class="bi bi-upload"></i> Import Code';
      showImportToast('error','Import failed',e.message||'Unknown error');
    });
});

function showImportToast(type,title,body){
  var toast=document.getElementById('import-toast');
  var icon=document.getElementById('import-toast-icon');
  var t=document.getElementById('import-toast-title');
  var b=document.getElementById('import-toast-body');
  if(type==='ok'){
    icon.className='bi bi-check-circle-fill';
    icon.style.color='#22c55e';
  } else {
    icon.className='bi bi-exclamation-triangle-fill';
    icon.style.color='#f87171';
  }
  t.textContent=title;
  b.textContent=body;
  toast.style.display='block';
  clearTimeout(toast._hideTimer);
  toast._hideTimer=setTimeout(function(){toast.style.display='none';},6000);
}
</script>
<script src="/odoo_nexus/static/src/js/api_agent_chat.js"></script>
</body>
</html>"""
