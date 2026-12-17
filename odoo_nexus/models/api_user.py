import hashlib
import json
import re
import secrets
import logging
import traceback
from datetime import datetime, timedelta

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


def _json_default(obj):
    """JSON serializer for types not handled by the standard encoder."""
    import datetime as _dt, base64 as _b64
    if isinstance(obj, (_dt.datetime, _dt.date, _dt.time)):
        return obj.isoformat()
    if isinstance(obj, bytes):
        return _b64.b64encode(obj).decode('ascii')
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


class ApiUser(models.Model):
    """API User model for managing API access credentials."""
    
    _name = "api.user"
    _description = "API User"
    _order = "create_date desc"
    
    name = fields.Char(
        string="Name",
        required=True,
        help="Human-readable name for the API user",
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Related Partner",
        ondelete="set null",
        help="Optional partner association",
    )
    api_key = fields.Char(
        string="API Key",
        readonly=True,
        copy=False,
        groups="base.group_system",
        help="The API key used for authentication",
    )
    api_key_prefix = fields.Char(
        string="API Key Prefix",
        readonly=True,
        help="First 8 characters of the API key for identification",
    )
    active = fields.Boolean(
        string="Active",
        default=True,
        help="If unchecked, the API user will not be able to authenticate",
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        ondelete="set null",
        help="Company this API user belongs to",
    )
    permissions = fields.Many2many(
        comodel_name="api.endpoint",
        string="Allowed Endpoints",
        relation="api_user_endpoint_rel",
        column1="user_id",
        column2="endpoint_id",
        help="Specific endpoints this user can access (leave empty for all)",
    )
    access_all_endpoints = fields.Boolean(
        string="Access All Endpoints",
        default=True,
        help="If checked, the user can access all API endpoints",
    )
    request_count = fields.Integer(
        string="Request Count",
        default=0,
        readonly=True,
        help="Number of requests made by this API user",
    )
    last_request_date = fields.Datetime(
        string="Last Request",
        readonly=True,
        help="Date and time of the last request",
    )
    create_date = fields.Datetime(
        string="Created On",
        readonly=True,
    )
    expire_date = fields.Datetime(
        string="Expiration Date",
        help="Optional expiration date for the API key",
    )
    notes = fields.Text(
        string="Notes",
        help="Internal notes about this API user",
    )
    log_ids = fields.One2many(
        comodel_name="api.endpoint.log",
        inverse_name="user_id",
        string="Request Logs",
        readonly=True,
    )
    
    _api_key_uniq = models.Constraint('UNIQUE(api_key)', 'API key must be unique!')
    
    @api.model
    def _generate_api_key(self):
        """Generate a secure random API key."""
        return "odoo_" + secrets.token_urlsafe(48)
    
    def _prepare_api_key_vals(self, vals):
        """Prepare vals dict with generated API key."""
        vals = dict(vals) if vals else {}
        api_key = self._generate_api_key()
        vals["api_key"] = api_key
        vals["api_key_prefix"] = api_key[:8]
        return vals
    
    @api.model_create_multi
    def create(self, vals_list):
        """Create a new API user and generate API key."""
        return super().create([self._prepare_api_key_vals(vals) for vals in vals_list])
    
    def write(self, vals):
        """Update API user, regenerate key if requested."""
        if vals.get("regenerate_key"):
            vals["api_key"] = self._generate_api_key()
            vals["api_key_prefix"] = vals["api_key"][:8]
            vals.pop("regenerate_key", None)
        return super().write(vals)
    
    def action_regenerate_key(self):
        """Action to regenerate API key."""
        for user in self:
            user.write({"regenerate_key": True})
    
    def action_copy_key(self):
        """Action to copy API key to clipboard."""
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("API Key"),
                "message": _("API Key: %s", self.api_key),
                "type": "info",
                "sticky": True,
            },
        }
    
    def action_scan_modules(self):
        """Action to scan installed modules and create API endpoints."""
        self.ensure_one()
        try:
            scanner = self.env["api.scanner"]
            count = scanner.scan_all_modules()
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Scan Complete"),
                    "message": _("Scanned modules and created/updated %d endpoints", count),
                    "type": "success",
                    "sticky": True,
                },
            }
        except Exception as e:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Scan Failed"),
                    "message": _(str(e)),
                    "type": "danger",
                    "sticky": True,
                },
            }
    
    def action_deactivate(self):
        """Deactivate the API user."""
        self.write({"active": False})
    
    def action_activate(self):
        """Activate the API user."""
        self.write({"active": True})
    
    def check_api_key(self, api_key):
        """Validate API key and return the user if valid.

        Args:
            api_key (str): The API key to validate

        Returns:
            ApiUser or False: The API user if valid, False otherwise

        Concurrency notes
        -----------------
        Every authenticated API call passes through here, and we used to
        do a read-then-write on `request_count`:

            user.write({"request_count": user.request_count + 1, ...})

        Under concurrent load (two requests with the same key arriving in
        the same instant) the ORM's read-modify-write would race and
        Postgres would abort the second writer with SerializationFailure
        (could not serialize access due to concurrent update).  That
        aborts the outer HTTP request transaction, which then poisons
        every downstream `cr.savepoint()` with "current transaction is
        aborted, commands ignored until end of transaction block" — the
        exact failure pattern seen in production logs.

        We replace the read-modify-write with an atomic SQL increment
        (UPDATE … SET request_count = request_count + 1 …).  Postgres
        takes a row-level lock on the affected api_user row; concurrent
        writers wait briefly and serialise naturally, never raising
        SerializationFailure.  We additionally wrap the increment in a
        savepoint as belt-and-braces — if anything else (a constraint,
        a connection blip) does fail, the surrounding HTTP request
        transaction stays usable for logging the response.
        """
        user = self.search([("api_key", "=", api_key), ("active", "=", True)], limit=1)
        if not user:
            return False
        # Expiry check
        if user.expire_date and user.expire_date < datetime.now():
            return False

        # Atomic, race-free counter increment.  We deliberately do NOT
        # use user.write({}) here — that path read-modify-writes and
        # races under concurrency.  We also explicitly maintain
        # write_uid / write_date so audit fields stay consistent with
        # what the ORM would have written.
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute(
                    """
                    UPDATE api_user
                       SET request_count     = COALESCE(request_count, 0) + 1,
                           last_request_date = %s,
                           write_date        = %s,
                           write_uid         = %s
                     WHERE id = %s
                    """,
                    (
                        fields.Datetime.now(),
                        fields.Datetime.now(),
                        self.env.uid or 1,
                        user.id,
                    ),
                )
            # Invalidate cached counter so subsequent reads on this
            # record in the same request see the post-increment value.
            user.invalidate_recordset(["request_count", "last_request_date"])
        except Exception as exc:
            # Counter is metrics, not business-critical.  Log and move
            # on — never block authentication on a stats-update failure.
            _logger.warning(
                "api.user.check_api_key: request_count increment failed for "
                "user_id=%s: %s",
                user.id, exc,
            )
        return user
    
    def can_access_endpoint(self, endpoint):
        """Check if user can access a specific endpoint.
        
        Args:
            endpoint: The endpoint record to check access for
            
        Returns:
            bool: True if user can access the endpoint
        """
        self.ensure_one()
        if self.access_all_endpoints:
            return True
        return endpoint in self.permissions
    
    def _get_authenticated_user(self):
        """Get the authenticated API user from the current request context.
        
        Returns:
            ApiUser or False: The authenticated user
        """
        # Get API key from request headers
        request = self.env.context.get("request")
        if not request:
            return False
        
        auth_header = request.httprequest.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return False
        
        api_key = auth_header[7:]  # Remove "Bearer " prefix
        return self.check_api_key(api_key)


class ApiEndpoint(models.Model):
    """API Endpoint model for storing discovered API endpoints."""
    
    _name = "api.endpoint"
    _description = "API Endpoint"
    _order = "module_name, method, path"
    
    name = fields.Char(
        string="Name",
        required=True,
        help="Human-readable name for the endpoint",
    )
    path = fields.Char(
        string="Path",
        required=True,
        help="API endpoint path (e.g., /products, /sales/orders)",
    )
    method = fields.Selection(
        selection=[
            ("GET", "GET"),
            ("POST", "POST"),
            ("PUT", "PUT"),
            ("PATCH", "PATCH"),
            ("DELETE", "DELETE"),
        ],
        string="HTTP Method",
        required=True,
        default="GET",
    )
    model_id = fields.Many2one(
        comodel_name="ir.model",
        string="Odoo Model",
        ondelete="set null",
        help="The Odoo model this endpoint operates on",
    )
    model_name = fields.Char(
        string="Model Technical Name",
        related="model_id.model",
        store=True,
        readonly=True,
    )
    module_id = fields.Many2one(
        comodel_name="ir.module.module",
        string="Odoo Module",
        ondelete="set null",
        help="The module that provides this endpoint",
    )
    module_name = fields.Char(
        string="Module Technical Name",
        related="module_id.name",
        store=True,
        readonly=True,
    )
    description = fields.Text(
        string="Description",
        help="Description of what the endpoint does",
    )
    parameters = fields.Text(
        string="Parameters",
        help="JSON string describing accepted parameters",
    )
    response_format = fields.Text(
        string="Response Format",
        help="JSON string describing the response format",
    )
    required_permissions = fields.Char(
        string="Required Permissions",
        help="Comma-separated list of required Odoo access rights",
    )
    active = fields.Boolean(
        string="Active",
        default=True,
        help="If unchecked, the endpoint will not be available",
    )
    authenticated_only = fields.Boolean(
        string="Authentication Required",
        default=True,
        help="If checked, the endpoint requires authentication",
    )
    version = fields.Char(
        string="Version",
        default="1.0",
        help="API version for this endpoint",
    )
    create_date = fields.Datetime(
        string="Created On",
        readonly=True,
    )
    scan_date = fields.Datetime(
        string="Last Scanned",
        readonly=True,
        help="When this endpoint was last detected/scanned",
    )
    # Related logs
    log_ids = fields.One2many(
        comodel_name="api.endpoint.log",
        inverse_name="endpoint_id",
        string="Test History",
        readonly=True,
    )
    # Custom code field for user-defined endpoint logic
    # Custom code runs as the superuser on every call, so only system administrators may read or write it.
    custom_code = fields.Text(
        string="Custom Python Code",
        groups="base.group_system",
        help="Custom Python code for this endpoint. Leave empty to use default CRUD operations.",
    )
    use_custom_code = fields.Boolean(
        string="Use Custom Code",
        default=False,
        groups="base.group_system",
        help="If checked, use custom code instead of default CRUD operations",
    )
    last_test_result = fields.Text(
        string="Last Test Result",
        readonly=True,
        help="Result of the last endpoint test",
    )
    sample_request = fields.Text(
        string="Sample Request Body",
        help="Example JSON body to send with this endpoint (for documentation purposes)",
    )
    sample_response = fields.Text(
        string="Sample Response",
        help="Example JSON response this endpoint returns",
    )
    path_params_description = fields.Text(
        string="Path Parameters",
        help="Description of URL path parameters, e.g. /{id} — the record ID",
    )
    endpoint_notes = fields.Text(
        string="Implementation Notes",
        help="Developer notes, rate limits, caveats, or usage guidelines",
    )
    test_api_user_id = fields.Many2one(
        comodel_name="api.user",
        string="Test API User",
        help="Select an API user to test with authentication",
    )
    test_data = fields.Text(
        string="Test Data (JSON)",
        default="{}",
        help="JSON data to send with the test request",
    )
    
    _path_method_uniq = models.Constraint(
        'UNIQUE(path, method)', 'This path and method combination already exists!'
    )

    @api.constrains('path')
    def _check_path(self):
        # The path is written into generated endpoint code (which runs as the superuser), so it may only
        # hold URL path characters: a quote or newline here could otherwise break out into code.
        for endpoint in self:
            if not re.fullmatch(r'/[A-Za-z0-9_\-./<>:]*', endpoint.path or ''):
                raise ValidationError(_(
                    "The path must start with / and use only letters, digits and _ - . / < > :"
                ))

    @api.model
    def get_endpoint_by_path(self, path, method):
        """Get an endpoint by its path and HTTP method.
        
        Args:
            path (str): The API path
            method (str): The HTTP method
            
        Returns:
            ApiEndpoint or False
        """
        # First try exact match
        endpoint = self.search([
            ("path", "=", path),
            ("method", "=", method),
            ("active", "=", True),
        ], limit=1)
        
        if endpoint:
            return endpoint
        
        # Try pattern matching for dynamic paths like /crm/stage/<int:id>
        # Convert Odoo path pattern to regex
        # <int:id> -> (\\d+), <string:id> -> ([^/]+), etc.
        import re
        
        # Get all active endpoints with the same method
        endpoints = self.search([
            ("method", "=", method),
            ("active", "=", True),
        ])
        
        for ep in endpoints:
            if '/' not in ep.path:
                continue
                
            # Convert path pattern to regex
            # Replace <type:name> with appropriate regex pattern
            pattern = ep.path
            # Match <int:...>, <string:...>, <path:...> converters
            pattern = re.sub(r'<int:[^>]+>', r'(\\d+)', pattern)
            pattern = re.sub(r'<string:[^>]+>', r'([^/]+)', pattern)
            pattern = re.sub(r'<path:[^>]+>', r'(.+)', pattern)
            # Also handle simple <name> without type (Odoo converter default)
            pattern = re.sub(r'<([^>]+)>', r'([^/]+)', pattern)
            
            # Match from start to end of path
            regex = f"^{pattern}$"
            
            match = re.match(regex, path)
            if match:
                return ep
        
        return False
    
    def get_full_endpoint_path(self):
        """Get the full endpoint path including prefix.
        
        Returns:
            str: The full path with /api/v1 prefix
        """
        return f"/api/v1{self.path}"
    
    full_endpoint_url = fields.Char(
        string="Full Endpoint URL",
        compute="_compute_full_endpoint_url",
        store=False,
        help="The complete URL including server base address",
    )
    
    @api.depends('path', 'version')
    def _compute_full_endpoint_url(self):
        """Compute the full endpoint URL including base server address."""
        for record in self:
            base_url = record.env['ir.config_parameter'].sudo().get_str('web.base.url')
            record.full_endpoint_url = f"{base_url}/api/v{record.version}{record.path}"
    
    def action_generate_code(self):
        """Generate code for this endpoint."""
        self.ensure_one()
        model_name = self.model_name or "model.name"
        method = self.method or "GET"
        _logger.info(
            "[api_agent] generate_code: endpoint=%s (id=%d) method=%s model=%s use_custom=%s",
            self.name, self.id, method, model_name, self.use_custom_code,
        )

        # Build method-specific body — never check request.httprequest.method at
        # runtime because when testing from the Odoo UI the transport is always
        # POST (JSON-RPC), which would make a GET endpoint fall into the create
        # branch and attempt to insert a nameless product_template.
        if method == "GET":
            body = f'''\
    model = env["{model_name}"]
    if record_id:
        record = model.browse(int(record_id))
        if not record.exists():
            return {{"success": False, "error": "Record not found"}}
        return {{"success": True, "data": record.read()[0]}}
    domain = data.get("domain", [])
    limit = int(data.get("limit", 100))
    offset = int(data.get("offset", 0))
    order = data.get("order", "id")
    records = model.search(domain, limit=limit, offset=offset, order=order)
    _logger.info("GET {model_name}: found %d records", len(records))
    return {{"success": True, "count": len(records), "data": records.read()}}'''
        elif method == "POST":
            body = f'''\
    model = env["{model_name}"]
    record_data = data.get("data", {{}})
    if not record_data:
        return {{"success": False, "error": "Missing 'data' field in request body"}}
    record = model.create(record_data)
    _logger.info("POST {model_name}: created id=%d", record.id)
    return {{"success": True, "id": record.id, "data": record.read()[0]}}'''
        elif method in ("PUT", "PATCH"):
            body = f'''\
    model = env["{model_name}"]
    if not record_id:
        return {{"success": False, "error": "Record ID required in URL path"}}
    record = model.browse(int(record_id))
    if not record.exists():
        return {{"success": False, "error": "Record not found"}}
    record.write(data.get("data", {{}}))
    _logger.info("{method} {model_name}: updated id=%s", record_id)
    return {{"success": True, "id": record_id}}'''
        else:  # DELETE
            body = f'''\
    model = env["{model_name}"]
    if not record_id:
        return {{"success": False, "error": "Record ID required in URL path"}}
    record = model.browse(int(record_id))
    if not record.exists():
        return {{"success": False, "error": "Record not found"}}
    record.unlink()
    _logger.info("DELETE {model_name}: deleted id=%s", record_id)
    return {{"success": True, "id": record_id}}'''

        # One line only: a newline in the name would end the comment and start code.
        title = " ".join((self.name or "").split())
        default_code = f'''# Custom code for {title}
# Method: {method}
# Path: {self.path}
# Model: {model_name}

def execute(env, data, record_id=None):
    """
    Execute custom endpoint logic.

    Args:
        env: Odoo environment
        data: Request data dictionary
        record_id: Optional record ID from URL path

    Returns:
        dict: Response data
    """
{body}
'''
        self.write({"custom_code": default_code, "use_custom_code": True})
        _logger.info(
            "[api_agent] generate_code: template written for endpoint=%s (%d chars)",
            self.name, len(default_code),
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Code Generated"),
                "message": _("Default code template has been generated. Edit as needed."),
                "type": "success",
            },
        }
    
    def action_test_endpoint(self, test_data=None):
        """Test this endpoint with sample data."""
        self.ensure_one()
        _logger.info(
            "[api_agent] test_endpoint: START endpoint=%s (id=%d) method=%s path=%s use_custom=%s",
            self.name, self.id, self.method, self.path, self.use_custom_code,
        )
        try:
            from odoo.http import request
            import json
            env = request.env

            # Get API key from selected test user
            api_user = self.test_api_user_id
            api_key = api_user.api_key if api_user else None
            auth_info = f"Bearer {api_key[:20]}..." if api_key else "No authentication"
            
            # Parse test data from field if not provided
            if test_data is None and self.test_data:
                try:
                    test_data = json.loads(self.test_data)
                except:
                    test_data = {}
            
            # Execute based on configuration
            if self.use_custom_code and self.custom_code:
                # Execute custom code inside a savepoint so that any DB error
                # (e.g. constraint violation) is rolled back without aborting
                # the outer transaction, allowing us to persist the test result.
                try:
                    namespace = {
                        'env': env,
                        'data': test_data,
                        'record_id': None,
                        'logging': __import__('logging'),
                        '_logger': __import__('logging').getLogger('odoo.addons.api_agent.custom_code'),
                    }
                    exec(self.custom_code, namespace)

                    if 'execute' in namespace:
                        with env.cr.savepoint():
                            result = namespace['execute'](env, test_data, None)
                        result_message = json.dumps({"success": True, "data": result}, default=_json_default)
                    else:
                        result_message = json.dumps({"success": False, "error": "Custom code must define an 'execute' function"})

                except Exception as e:
                    result_message = json.dumps({
                        "success": False,
                        "error": f"Custom code error: {str(e)}",
                        "traceback": traceback.format_exc()
                    })
                    
            elif self.model_name:
                # Use standard model operations
                model = env[self.model_name]
                
                if self.method == "GET":
                    records = model.search([], limit=10)
                    result = {
                        "success": True,
                        "count": len(records),
                        "results": records.read(),
                    }
                    result_message = json.dumps(result)
                    
                elif self.method == "POST":
                    result = {"success": True, "message": "POST method - create record"}
                    result_message = json.dumps(result)
                    
                elif self.method in ["PUT", "PATCH"]:
                    result = {"success": True, "message": "PUT/PATCH method - update record"}
                    result_message = json.dumps(result)
                    
                elif self.method == "DELETE":
                    result = {"success": True, "message": "DELETE method - delete record"}
                    result_message = json.dumps(result)
                    
                else:
                    result_message = json.dumps({"success": False, "error": "Unsupported method"})
                    
            else:
                result_message = json.dumps({"success": True, "message": "No model configured", "auth_used": auth_info})
            
            # Save full result to field
            self.write({"last_test_result": result_message})
            _logger.info(
                "[api_agent] test_endpoint: DONE endpoint=%s result_len=%d result_preview=%.200s",
                self.name, len(result_message), result_message,
            )

            # Build a short summary for the popup — the full JSON is in the field
            try:
                parsed = json.loads(result_message)
                if parsed.get("success"):
                    data = parsed.get("data", {})
                    if isinstance(data, dict) and "count" in data:
                        summary = _("Success — %d record(s) returned") % data["count"]
                    elif isinstance(data, dict) and "id" in data:
                        summary = _("Success — record ID %s") % data["id"]
                    else:
                        summary = _("Test passed successfully")
                else:
                    summary = parsed.get("error", _("Test failed"))[:200]
            except Exception:
                summary = _("Test completed")

            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Test Result"),
                    "message": summary,
                    "type": "success" if parsed.get("success") else "warning",
                    "sticky": False,
                },
            }

        except Exception as e:
            error_result = json.dumps({
                "success": False,
                "error": str(e),
                "traceback": traceback.format_exc()
            })
            self.write({"last_test_result": error_result})
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Test Error"),
                    "message": str(e)[:200],
                    "type": "danger",
                    "sticky": True,
                },
            }


    def action_ai_chat(self, message, history=None):
        """AI assistant chat for this endpoint. Called via JSON-RPC from the frontend."""
        self.ensure_one()
        if history is None:
            history = []

        _logger.info(
            "[api_agent] ai_chat: REQUEST endpoint=%s (id=%d) message_len=%d history_turns=%d",
            self.name, self.id, len(message), len(history),
        )

        # Special command: run the test, then ask AI to explain the result
        if message == '__RUN_TEST__':
            try:
                self.action_test_endpoint()
            except Exception as run_err:
                _logger.warning("action_ai_chat: test run failed: %s", run_err)
            self.invalidate_recordset(['last_test_result'])
            message = (
                "I just ran the test endpoint. Here is the new result. "
                "Please explain whether it succeeded or failed and what it means, "
                "then suggest any fixes if needed."
            )

        system_prompt = (
            "You are Nexa, an expert Odoo developer assistant created by Gasine First. "
            "You are helping a user work on an "
            "API endpoint configuration. When writing Python code always wrap it in "
            "```python ... ``` blocks. Keep responses concise and practical.\n\n"
            "=== ENDPOINT CONTEXT ===\n"
            f"Name: {self.name or '(unnamed)'}\n"
            f"Path: {self.path or '(none)'}\n"
            f"HTTP Method: {self.method or '(none)'}\n"
            f"Model: {self.model_name or '(none)'}\n"
            f"Use Custom Code: {self.use_custom_code}\n"
            "\n--- Custom Code ---\n"
            f"{self.custom_code or '(no custom code set)'}\n"
            "\n--- Last Test Result ---\n"
            f"{(self.last_test_result or '(no test run yet)')[:1000]}\n"
            "========================"
        )

        # Concatenate history into a single prompt string (works with all 4 providers)
        parts = []
        for turn in history:
            prefix = "User" if turn.get('role') == 'user' else "Assistant"
            parts.append(f"{prefix}: {turn.get('content', '')}")
        history_text = "\n".join(parts)
        if history_text:
            full_prompt = f"{system_prompt}\n\n=== CONVERSATION ===\n{history_text}\n====================\n\nUser: {message}"
        else:
            full_prompt = f"{system_prompt}\n\nUser: {message}"

        factory = self.env['ai.service.factory'].sudo()
        ai_response = None
        used_provider = None
        last_error = "No AI provider configured."

        for provider_code in ['anthropic', 'openai', 'google', 'mistral']:
            try:
                service = factory.get_service(provider_code)
                ai_models = self.env['ai.model'].sudo().search([
                    ('provider_id.code', '=', provider_code),
                    ('active', '=', True),
                ], limit=1)
                if not ai_models:
                    _logger.debug("[api_agent] ai_chat: provider=%s skipped (no active model)", provider_code)
                    continue
                model_name = ai_models[0].technical_name
                _logger.info(
                    "[api_agent] ai_chat: CALLING provider=%s model=%s prompt_len=%d",
                    provider_code, model_name, len(full_prompt),
                )
                ai_response = service.generate_text(
                    prompt=full_prompt,
                    model_name=model_name,
                )
                used_provider = provider_code
                _logger.info(
                    "[api_agent] ai_chat: RESPONSE provider=%s response_len=%d",
                    provider_code, len(ai_response) if ai_response else 0,
                )
                break
            except Exception as e:
                last_error = str(e)
                _logger.warning("[api_agent] ai_chat: provider=%s FAILED: %s", provider_code, e)

        if ai_response is None:
            _logger.error("[api_agent] ai_chat: all providers failed. last_error=%s", last_error)
            return {'success': False, 'response': f"All AI providers failed. Last error: {last_error}",
                    'extracted_code': None, 'provider': None}

        # Extract the last/longest ```python ... ``` block (the complete replacement code)
        code_matches = re.findall(r'```python\s*(.*?)```', ai_response, re.DOTALL)
        extracted_code = max(code_matches, key=len).strip() if code_matches else None

        _logger.info(
            "[api_agent] ai_chat: COMPLETE endpoint=%s provider=%s code_extracted=%s",
            self.name, used_provider, bool(extracted_code),
        )
        return {
            'success': True,
            'response': ai_response,
            'extracted_code': extracted_code,
            'provider': used_provider,
        }


    @api.model
    def chat_global(self, message, history=None, context_info=None):
        """
        Module-wide AI assistant chat — no specific endpoint record required.
        Called from any API Agent page (dashboard, users list, etc.) via JSON-RPC.
        
        Now with AGENTIC capabilities - can execute actions based on user requests!

        Args:
            message: User message
            history: Prior conversation turns [{'role': ..., 'content': ...}]
            context_info: Optional dict with page context (page_title, url, etc.)
        """
        if history is None:
            history = []
        if context_info is None:
            context_info = {}

        _logger.info(
            "[api_agent] chat_global: REQUEST message_len=%d history_turns=%d context=%s",
            len(message), len(history), context_info,
        )
        
        # Check if this is an agentic action request
        action_result = self._handle_agentic_action(message, context_info)
        if action_result:
            return action_result

        # Get custom instructions from settings
        custom_instructions = self.env['ir.config_parameter'].sudo().get_str(
            'odoo_nexus.ai_custom_instructions', ''
        )

        # Build a module-level system prompt
        try:
            ep_count     = self.search_count([('active', '=', True)])
            user_count   = self.env['api.user'].search_count([('active', '=', True)])
            stats_text   = f"Active endpoints: {ep_count}. Active API users: {user_count}."
        except Exception:
            stats_text   = ""

        page_ctx = ""
        if context_info.get('page_title'):
            page_ctx = f"\nCurrent page: {context_info['page_title']}"

        system_prompt = (
            "You are Nexa, a helpful, friendly AI assistant created by Gasine First for the Odoo Nexus module - Odoo's REST API management system. "
            "You communicate in a clear, conversational way while remaining technically precise.\n\n"
            "You can help users with:\n"
            "• Understanding and configuring API endpoints\n"
            "• Writing custom Python code for endpoints (def execute(env, data, record_id=None))\n"
            "• Troubleshooting authentication and permission issues\n"
            "• Testing and debugging REST API calls\n"
            "• Setting up AI providers (Anthropic, OpenAI, Google, Mistral)\n"
            "• Creating new API endpoints\n"
            "• Scanning modules to discover endpoints\n\n"
            "IMPORTANT: You have AGENTIC capabilities! When users ask you to:\n"
            "- 'list/show endpoints' - I'll show them all available endpoints\n"
            "- 'scan modules' - I'll scan installed modules to discover new endpoints\n"
            "- 'test endpoint' - I'll help test an endpoint\n"
            "- 'generate code' - I'll generate Python code for an endpoint\n"
            "- 'create endpoint' - I'll help create a new API endpoint\n\n"
            f"Current stats: {stats_text}{page_ctx}\n\n"
        )

        # Add custom instructions if present
        if custom_instructions:
            system_prompt += f"Custom Instructions: {custom_instructions}\n\n"

        system_prompt += (
            "RESPONSE STYLE:\n"
            "- Be conversational but technically accurate\n"
            "- When providing code, use ```python ... ``` blocks\n"
            "- Keep explanations concise but complete\n"
            "- If something is unclear, ask follow-up questions\n"
            "- When I detect you're asking me to do something (like listing endpoints), I'll take action automatically!\n"
        )

        parts = []
        for turn in history:
            prefix = "User" if turn.get('role') == 'user' else "Assistant"
            parts.append(f"{prefix}: {turn.get('content', '')}")
        history_text = "\n".join(parts)
        if history_text:
            full_prompt = f"{system_prompt}\n\n=== CONVERSATION ===\n{history_text}\n====================\n\nUser: {message}"
        else:
            full_prompt = f"{system_prompt}\n\nUser: {message}"

        # Create or get chat session
        session = self._get_or_create_chat_session(context_info)

        # Save user message
        if session:
            self.env['api.chat.message'].create({
                'session_id': session.id,
                'role': 'user',
                'content': message,
            })

        factory = self.env['ai.service.factory'].sudo()
        ai_response = None
        used_provider = None
        last_error = "No AI provider configured."

        for provider_code in ['anthropic', 'openai', 'google', 'mistral']:
            try:
                service = factory.get_service(provider_code)
                ai_models = self.env['ai.model'].sudo().search([
                    ('provider_id.code', '=', provider_code),
                    ('active', '=', True),
                ], limit=1)
                if not ai_models:
                    continue
                model_name = ai_models[0].technical_name
                _logger.info("[api_agent] chat_global: CALLING provider=%s model=%s", provider_code, model_name)
                ai_response = service.generate_text(prompt=full_prompt, model_name=model_name)
                used_provider = provider_code
                _logger.info("[api_agent] chat_global: RESPONSE provider=%s len=%d", provider_code, len(ai_response or ''))
                break
            except Exception as e:
                last_error = str(e)
                _logger.warning("[api_agent] chat_global: provider=%s FAILED: %s", provider_code, e)

        if ai_response is None:
            _logger.error("[api_agent] chat_global: all providers failed: %s", last_error)
            return {'success': False, 'response': f"All AI providers failed. Last error: {last_error}",
                    'extracted_code': None, 'provider': None}

        code_matches = re.findall(r'```python\s*(.*?)```', ai_response, re.DOTALL)
        extracted_code = max(code_matches, key=len).strip() if code_matches else None

        # Save AI response
        if session and ai_response:
            self.env['api.chat.message'].create({
                'session_id': session.id,
                'role': 'assistant',
                'content': ai_response,
            })
            # Update message count
            session.message_count = session.message_ids.search_count([('session_id', '=', session.id)])

        return {
            'success': True,
            'response': ai_response,
            'extracted_code': extracted_code,
            'provider': used_provider,
        }

    def _get_or_create_chat_session(self, context_info):
        """
        Get or create a chat session based on context.
        
        Args:
            context_info: Dict with page_title and page_url
            
        Returns:
            api.chat.session recordset
        """
        page_url = context_info.get('page_url', '/')
        page_title = context_info.get('page_title', 'Unknown')
        user = self.env.user
        
        # Try to find existing session for this page within the last hour
        session = self.env['api.chat.session'].search([
            ('page_url', '=', page_url),
            ('user_id', '=', user.id),
            ('create_date', '>=', fields.Datetime.now() - timedelta(hours=1)),
        ], order='create_date desc', limit=1)
        
        if not session:
            # Create new session
            session = self.env['api.chat.session'].create({
                'name': f"Chat - {page_title}",
                'user_id': user.id,
                'page_title': page_title,
                'page_url': page_url,
            })
        
        return session

    @api.model
    def _handle_agentic_action(self, message, context_info=None):
        """
        Handle agentic actions - execute code, create endpoints, test endpoints, etc.
        
        This method detects action requests in the message and executes them.
        
        Args:
            message: User message that may contain an action request
            context_info: Context information
            
        Returns:
            Dict with action result or None if no action detected
        """
        if context_info is None:
            context_info = {}
            
        message_lower = message.lower().strip()
        
        # Action patterns to detect
        action_patterns = {
            'create_endpoint': [
                'create endpoint', 'create an endpoint', 'make new endpoint',
                'add endpoint', 'add a new endpoint', 'register endpoint'
            ],
            'update_code': [
                'update code', 'change code', 'modify code', 'edit code',
                'update the code', 'change the code', 'modify the code'
            ],
            'test_endpoint': [
                'test endpoint', 'test the endpoint', 'test my endpoint',
                'run test', 'check endpoint', 'verify endpoint'
            ],
            'scan_modules': [
                'scan modules', 'scan for endpoints', 'discover endpoints',
                'find endpoints', 'detect endpoints'
            ],
            'list_endpoints': [
                'list endpoints', 'show endpoints', 'get endpoints',
                'what endpoints', 'show me endpoints', 'all endpoints'
            ],
            'generate_code': [
                'generate code', 'write code', 'create code',
                'code for', 'implement'
            ],
        }
        
        # Detect action type
        action_type = None
        for action, patterns in action_patterns.items():
            for pattern in patterns:
                if pattern in message_lower:
                    action_type = action
                    break
            if action_type:
                break
        
        if not action_type:
            return None  # No action detected, let normal chat handle it
        
        _logger.info(f"[api_agent] Agentic action detected: {action_type}")
        
        # Execute the action
        try:
            if action_type == 'list_endpoints':
                return self._action_list_endpoints()
            elif action_type == 'scan_modules':
                return self._action_scan_modules()
            elif action_type == 'test_endpoint':
                return self._action_test_endpoint(message)
            elif action_type == 'generate_code':
                return self._action_generate_code(message)
            elif action_type == 'create_endpoint':
                return self._action_create_endpoint(message)
            elif action_type == 'update_code':
                return self._action_update_code(message)
        except Exception as e:
            _logger.error(f"[api_agent] Agentic action error: {e}", exc_info=True)
            return {
                'success': False,
                'response': f"I encountered an error while trying to {action_type.replace('_', ' ')}: {str(e)}",
                'action': action_type,
                'error': str(e)
            }
        
        return None

    def _action_list_endpoints(self):
        """List all active endpoints."""
        endpoints = self.env['api.endpoint'].search([('active', '=', True)])
        if not endpoints:
            return {
                'success': True,
                'response': "No active API endpoints found. Run a module scan to discover endpoints.",
                'action': 'list_endpoints',
                'endpoints': []
            }
        
        endpoint_list = []
        for ep in endpoints[:20]:  # Limit to 20
            endpoint_list.append({
                'id': ep.id,
                'name': ep.name,
                'path': ep.path,
                'method': ep.method,
                'model': ep.model_name,
                'module': ep.module_name,
            })
        
        response = f"Found {len(endpoints)} active endpoints. Showing first {len(endpoint_list)}:\n\n"
        for ep in endpoint_list:
            response += f"• [{ep['method']}] {ep['path']} - {ep['name']} ({ep['model']})\n"
        
        if len(endpoints) > 20:
            response += f"\n...and {len(endpoints) - 20} more. Use the API Docs page to see all."
        
        return {
            'success': True,
            'response': response,
            'action': 'list_endpoints',
            'endpoints': endpoint_list
        }

    def _action_scan_modules(self):
        """Scan modules for API endpoints."""
        scanner = self.env['api.scanner']
        try:
            count = scanner.scan_all_modules()
            return {
                'success': True,
                'response': f"Successfully scanned modules and created/updated {count} API endpoints.",
                'action': 'scan_modules',
                'endpoint_count': count
            }
        except Exception as e:
            return {
                'success': False,
                'response': f"Error scanning modules: {str(e)}",
                'action': 'scan_modules',
                'error': str(e)
            }

    def _action_test_endpoint(self, message):
        """Test an endpoint."""
        # Extract endpoint info from message
        import re
        
        # Try to find endpoint ID or path in message
        endpoint_id_match = re.search(r'endpoint[:\s]+(\d+)', message, re.IGNORECASE)
        endpoint_path_match = re.search(r'path[:\s]+[/\w]+', message, re.IGNORECASE)
        
        endpoint = None
        if endpoint_id_match:
            endpoint = self.env['api.endpoint'].browse(int(endpoint_id_match.group(1)))
        elif endpoint_path_match:
            path = endpoint_path_match.group(1).split(':', 1)[-1].strip()
            endpoint = self.env['api.endpoint'].search([('path', '=', path)], limit=1)
        
        if not endpoint:
            # List available endpoints
            endpoints = self.env['api.endpoint'].search([('active', '=', True)], limit=5)
            opts = "\n".join([f"{ep.id}: [{ep.method}] {ep.path} - {ep.name}" for ep in endpoints])
            return {
                'success': True,
                'response': f"Which endpoint would you like to test? Here are some options:\n{opts}\n\nJust say 'test endpoint [ID]' or 'test [path]'",
                'action': 'test_endpoint'
            }
        
        # Get test user
        test_user = self.env['api.user'].search([('active', '=', True)], limit=1)
        if not test_user:
            return {
                'success': False,
                'response': "No active API user available for testing. Please create an API user first.",
                'action': 'test_endpoint'
            }
        
        # Build the test URL
        base_url = self.env['ir.config_parameter'].sudo().get_str('web.base.url', '')
        test_url = f"{base_url}/api/v1{endpoint.path}"
        
        return {
            'success': True,
            'response': f"Ready to test endpoint:\n\n"
                       f"**[{endpoint.method}]** {endpoint.path}\n"
                       f"Name: {endpoint.name}\n"
                       f"Model: {endpoint.model_name}\n\n"
                       f"Test URL: {test_url}\n"
                       f"Test User: {test_user.name}\n\n"
                       f"You can test this from the API Docs page by selecting this endpoint and clicking 'Try It'.",
            'action': 'test_endpoint',
            'endpoint': {
                'id': endpoint.id,
                'name': endpoint.name,
                'path': endpoint.path,
                'method': endpoint.method,
                'test_url': test_url,
                'test_user': test_user.name
            }
        }

    def _action_generate_code(self, message):
        """Generate code for an endpoint."""
        import re
        
        # Try to extract model name from message
        model_match = re.search(r'model[:\s]+(\w+\.\w+)', message, re.IGNORECASE)
        method_match = re.search(r'method[:\s]+(get|post|put|patch|delete)', message, re.IGNORECASE)
        path_match = re.search(r'path[:\s]+[/\w/]+', message, re.IGNORECASE)
        
        model_name = model_match.group(1) if model_match else 'res.partner'
        method = method_match.group(1).upper() if method_match else 'GET'
        path = path_match.group(1).split(':', 1)[-1].strip() if path_match else '/partners'
        
        # Generate the code
        code = self._generate_endpoint_code(model_name, method, path)
        
        return {
            'success': True,
            'response': f"Here's generated code for a {method} endpoint on {model_name}:\n\n```python\n{code}\n```\n\n"
                       f"Would you like me to create this endpoint in the system? Just say 'create endpoint'",
            'action': 'generate_code',
            'generated_code': code
        }

    def _generate_endpoint_code(self, model_name, method, path):
        """Generate endpoint code."""
        if method == 'GET':
            return f'''def execute(env, data, record_id=None):
    """Get records from {model_name}"""
    model = env["{model_name}"]
    if record_id:
        # Get single record
        record = model.browse(int(record_id))
        if not record.exists():
            return {{"success": False, "error": "Record not found"}}
        return {{"success": True, "data": record.read()[0]}}
    else:
        # Get list of records
        limit = data.get('limit', 100)
        offset = data.get('offset', 0)
        records = model.search([], limit=limit, offset=offset)
        return {{"success": True, "data": records.read(), "count": len(records)}}'''
        elif method in ('POST', 'PUT', 'PATCH'):
            return f'''def execute(env, data, record_id=None):
    """Create or update {model_name}"""
    model = env["{model_name}"]
    if record_id and method in ('PUT', 'PATCH'):
        # Update existing record
        record = model.browse(int(record_id))
        if not record.exists():
            return {{"success": False, "error": "Record not found"}}
        record.write(data)
        return {{"success": True, "data": record.read()[0]}}
    else:
        # Create new record
        new_record = model.create(data)
        return {{"success": True, "data": new_record.read()[0]}}'''
        else:  # DELETE
            return f'''def execute(env, data, record_id=None):
    """Delete {model_name} record"""
    if not record_id:
        return {{"success": False, "error": "Record ID required"}}
    model = env["{model_name}"]
    record = model.browse(int(record_id))
    if not record.exists():
        return {{"success": False, "error": "Record not found"}}
    record.unlink()
    return {{"success": True, "message": "Record deleted"}}'''

    def bulk_generate_one(self):
        """Generate custom code for this endpoint using the standard template.
        Called one at a time from the API Hub bulk-generate feature.
        Returns {'ok': bool}
        """
        self.ensure_one()
        try:
            self.action_generate_code()
            return {'ok': True}
        except Exception as e:
            _logger.warning('Bulk generate failed for endpoint %s: %s', self.id, e)
            return {'ok': False, 'error': str(e)}

    def _action_create_endpoint(self, message):
        """Create a new endpoint."""
        return {
            'success': True,
            'response': "To create a new endpoint, I need some information:\n\n"
                       "1. **Path**: What URL path? (e.g., /products)\n"
                       "2. **Method**: What HTTP method? (GET, POST, PUT, PATCH, DELETE)\n"
                       "3. **Model**: Which Odoo model? (e.g., res.partner, product.product)\n"
                       "4. **Name**: What's a friendly name?\n\n"
                       "Example: Create a GET endpoint for res.partner at /partners",
            'action': 'create_endpoint',
            'requires_input': True
        }

    def _action_update_code(self, message):
        """Update endpoint code."""
        return {
            'success': True,
            'response': "To update endpoint code, please provide:\n\n"
                       "1. **Endpoint ID**: Which endpoint do you want to modify?\n"
                       "2. **New code**: The Python code you want to use\n\n"
                       "I can show you the current code for an endpoint if you say 'show code for endpoint [ID]'",
            'action': 'update_code',
            'requires_input': True
        }


class ApiEndpointLog(models.Model):
    """API Endpoint Log model for tracking API requests."""
    
    _name = "api.endpoint.log"
    _description = "API Endpoint Log"
    _order = "create_date desc"
    
    endpoint_id = fields.Many2one(
        comodel_name="api.endpoint",
        string="Endpoint",
        required=True,
        ondelete="cascade",
    )
    user_id = fields.Many2one(
        comodel_name="api.user",
        string="API User",
        ondelete="set null",
    )
    request_method = fields.Char(
        string="Request Method",
        required=True,
    )
    request_path = fields.Char(
        string="Request Path",
        required=True,
    )
    request_body = fields.Text(
        string="Request Body",
    )
    response_status = fields.Integer(
        string="Response Status",
        required=True,
    )
    response_time_ms = fields.Float(
        string="Response Time (ms)",
    )
    ip_address = fields.Char(
        string="IP Address",
    )
    user_agent = fields.Char(
        string="User Agent",
    )
    error_message = fields.Text(
        string="Error Message",
    )
    create_date = fields.Datetime(
        string="Created On",
        readonly=True,
    )


class ApiChatSession(models.Model):
    """Chat session model for storing AI chat conversations."""
    
    _name = "api.chat.session"
    _description = "AI Chat Session"
    _order = "create_date desc"
    
    name = fields.Char(
        string="Session Name",
        required=True,
        default=lambda self: f"Chat {fields.Datetime.now()}",
    )
    user_id = fields.Many2one(
        comodel_name="res.users",
        string="User",
        default=lambda self: self.env.user,
    )
    page_title = fields.Char(
        string="Page Title",
        help="The page title where the chat was initiated",
    )
    page_url = fields.Char(
        string="Page URL",
        help="The URL where the chat was initiated",
    )
    message_count = fields.Integer(
        string="Message Count",
        default=0,
    )
    create_date = fields.Datetime(
        string="Created On",
        readonly=True,
    )
    write_date = fields.Datetime(
        string="Last Updated",
        readonly=True,
    )
    
    # Related messages
    message_ids = fields.One2many(
        comodel_name="api.chat.message",
        inverse_name="session_id",
        string="Messages",
    )
    
    def _compute_display_name(self):
        for record in self:
            record.display_name = f"{record.name} ({record.message_count} messages)"


class ApiChatMessage(models.Model):
    """Chat message model for storing individual chat messages."""
    
    _name = "api.chat.message"
    _description = "AI Chat Message"
    _order = "create_date asc"
    
    session_id = fields.Many2one(
        comodel_name="api.chat.session",
        string="Session",
        required=True,
        ondelete="cascade",
    )
    role = fields.Selection(
        selection=[
            ("user", "User"),
            ("assistant", "AI Assistant"),
        ],
        string="Role",
        required=True,
    )
    content = fields.Text(
        string="Message Content",
        required=True,
    )
    create_date = fields.Datetime(
        string="Created On",
        readonly=True,
    )
