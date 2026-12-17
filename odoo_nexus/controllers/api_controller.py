import json
import logging
import random
import re
import time
import traceback
from datetime import datetime

import psycopg2
import psycopg2.errors

from werkzeug.exceptions import Forbidden

from odoo import http, _, SUPERUSER_ID
from odoo.http import request, Response
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)


def _require_system_user():
    """Endpoint code is Python that runs as the superuser, so the routes that write, scan or reveal it are
    for system administrators only. auth="user" alone would let in any logged-in user, portal included."""
    if not request.env.user.has_group("base.group_system"):
        raise Forbidden()


# ─── Concurrency retry helper ────────────────────────────────────────────────
#
# Why this exists
# ---------------
# The /api/v1.0/<path> endpoints route through user-defined custom code or
# generic model.create / model.write.  Under load (e.g. two clients posting
# to /services or /bookings at the same instant) PostgreSQL can abort the
# inner statement with
#
#     psycopg2.errors.SerializationFailure:
#         could not serialize access due to concurrent update
#
# at REPEATABLE READ isolation (Odoo's default).  The call site already
# wraps work in `with env.cr.savepoint()` which prevents the OUTER
# transaction from being poisoned, but the request still bubbles up as
#
#     {"success": false, "error": "Custom code error: could not serialize
#      access due to concurrent update"}
#
# to the client.  We want the controller to silently retry these transient
# errors with backoff before giving up.
#
# We intentionally avoid importing fweza_core's concurrency helpers here so
# that odoo_nexus stays a self-contained base addon (its manifest does NOT
# depend on fweza_core, and inverting that layering would be wrong).  The
# logic below is the same shape as fweza_core.tools.concurrency, just
# inlined.

# PostgreSQL SQLSTATEs we treat as transient (worth retrying).
_RETRYABLE_SQLSTATES = frozenset({
    '40001',  # serialization_failure
    '40P01',  # deadlock_detected
})


def _operation_env():
    """Environment for running endpoint operations, as user 1 (OdooBot).

    On auth="none" routes Odoo 20 sets the transaction's default environment to
    a user-less one (ir_http._auth_method_none), and pending writes are flushed
    in that default environment (e.g. when a savepoint closes). Flushing a
    monetary field then runs an access check on env.user, which is empty, and
    fails with "Expected singleton: res.users()". Making this environment the
    transaction's default makes those flushes run as the same user.
    """
    env = request.env(user=SUPERUSER_ID)
    env.transaction.default_env = env
    return env


def _is_retryable_pg_error(exc):
    """True iff `exc` is a transient pg error worth retrying."""
    if isinstance(exc, (psycopg2.errors.SerializationFailure,
                        psycopg2.errors.DeadlockDetected)):
        return True
    if isinstance(exc, psycopg2.OperationalError):
        return getattr(exc, 'pgcode', None) in _RETRYABLE_SQLSTATES
    return False


def _retry_on_serialization(call, max_attempts=4, base_delay=0.05,
                            max_delay=0.6, log_label=''):
    """
    Run `call` and retry it on transient PostgreSQL serialization /
    deadlock errors with exponential backoff + jitter.

    `call` MUST be a no-arg callable that does its own savepoint / re-read
    every attempt — i.e. it must be safe to invoke from scratch.  The
    typical shape is::

        def _attempt():
            with env.cr.savepoint():
                return some_code_that_writes()

        result = _retry_on_serialization(_attempt, log_label='/services')

    `max_attempts` is total attempts including the first.  Jitter (±30 %)
    prevents two racing workers from re-colliding in lockstep.
    """
    last_exc = None
    delay = base_delay
    for attempt in range(1, max_attempts + 1):
        try:
            return call()
        except Exception as exc:
            if not _is_retryable_pg_error(exc):
                raise
            last_exc = exc
            if attempt >= max_attempts:
                _logger.error(
                    "%s_retry_on_serialization: giving up after %d attempts: %s",
                    f"[{log_label}] " if log_label else '',
                    attempt, exc,
                )
                raise
            sleep_for = min(delay, max_delay) * (1.0 + random.uniform(-0.3, 0.3))
            sleep_for = max(0.0, sleep_for)
            _logger.warning(
                "%s_retry_on_serialization: attempt %d/%d failed "
                "(%s) — retrying in %.3fs",
                f"[{log_label}] " if log_label else '',
                attempt, max_attempts, exc, sleep_for,
            )
            time.sleep(sleep_for)
            delay *= 2
    # Defensive: should be unreachable.
    if last_exc:
        raise last_exc


def _json_default(obj):
    """JSON serializer for types not handled by the standard encoder."""
    import datetime as _dt, base64 as _b64
    if isinstance(obj, (_dt.datetime, _dt.date, _dt.time)):
        return obj.isoformat()
    if isinstance(obj, bytes):
        return _b64.b64encode(obj).decode('ascii')
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _build_template_code(model_name, method, path):
    """Build a fallback template execute() function when AI is unavailable."""
    return f'''def execute(env, data, record_id=None):
    """Auto-generated endpoint for {model_name} [{method} {path}]."""
    model = env["{model_name}"]

    if "{method}" == "GET":
        if record_id:
            rec = model.browse(int(record_id))
            if not rec.exists():
                return {{"error": "Record not found", "id": record_id}}
            return rec.read()[0]
        domain = data.get("domain", [])
        limit = int(data.get("limit", 100))
        offset = int(data.get("offset", 0))
        order = data.get("order", "id")
        recs = model.search(domain, limit=limit, offset=offset, order=order)
        return {{"count": len(recs), "results": recs.read()}}

    elif "{method}" == "POST":
        rec = model.create(data.get("data", {{}}))
        return {{"id": rec.id, "data": rec.read()[0]}}

    elif "{method}" in ["PUT", "PATCH"]:
        if not record_id:
            return {{"error": "record_id required in URL path"}}
        rec = model.browse(int(record_id))
        if not rec.exists():
            return {{"error": "Record not found", "id": record_id}}
        rec.write(data.get("data", {{}}))
        return {{"id": record_id, "success": True}}

    elif "{method}" == "DELETE":
        if not record_id:
            return {{"error": "record_id required in URL path"}}
        rec = model.browse(int(record_id))
        if not rec.exists():
            return {{"error": "Record not found", "id": record_id}}
        rec.unlink()
        return {{"id": record_id, "success": True}}

    return {{"error": "Unsupported method: {method}"}}
'''


def _execute_custom_code(env, custom_code, data, record_id=None):
    """Execute custom Python code for an endpoint.

    Args:
        env: Odoo environment
        custom_code: The custom Python code to execute
        data: Request data dictionary
        record_id: Optional record ID from path

    Returns:
        tuple: (success: bool, result: any, error: str or None)
    """
    try:
        import logging as _logging_module
        namespace = {
            'env': env,
            'data': data,
            'record_id': record_id,
            'logging': _logging_module,
            '_logger': _logging_module.getLogger('odoo.addons.odoo_nexus.custom_code'),
        }

        exec(custom_code, namespace)

        if 'execute' not in namespace:
            return False, None, "Custom code must define an 'execute' function"

        # Each attempt re-runs the custom code inside a fresh savepoint.
        # The savepoint isolates any DB error (constraint violation, bad
        # operator, etc.) so it doesn't poison the outer transaction.  The
        # retry wrapper catches transient PostgreSQL serialization /
        # deadlock errors and re-runs with backoff — this is what fixes
        # "Custom code error: could not serialize access due to concurrent
        # update" responses to /api/v1.0/* endpoints under concurrent load.
        def _attempt():
            with env.cr.savepoint():
                return namespace['execute'](env, data, record_id)

        result = _retry_on_serialization(
            _attempt,
            log_label='custom_code',
        )
        return True, result, None

    except Exception as e:
        _logger.error(f"Error executing custom code: {e}")
        _logger.error(traceback.format_exc())
        return False, None, f"Custom code error: {str(e)}"


class ApiAgentController(http.Controller):
    """Controller for API Agent endpoints."""
    
    # Base path for all API endpoints
    _base_path = "/api/v1"
    
    @http.route(
        _base_path + "/endpoints",
        type="http",
        auth="none",
        methods=["GET"],
        csrf=False,
    )
    def list_endpoints(self, **kwargs):
        """List all available API endpoints.
        
        Returns:
            JSON response with all endpoints
        """
        try:
            endpoint_model = request.env["api.endpoint"].sudo()
            endpoints = endpoint_model.search([("active", "=", True)])

            result = {
                "success": True,
                "count": len(endpoints),
                "endpoints": [
                    {
                        "name": ep.name,
                        "path": ep.get_full_endpoint_path(),
                        "method": ep.method,
                        "description": ep.description,
                        "authenticated": ep.authenticated_only,
                    }
                    for ep in endpoints
                ],
            }
            
            return Response(
                json.dumps(result),
                status=200,
                mimetype="application/json",
            )
        except Exception as e:
            _logger.error(f"Error listing endpoints: {e}")
            return Response(
                json.dumps({"success": False, "error": str(e)}),
                status=500,
                mimetype="application/json",
            )
    
    @http.route(
        _base_path + "/endpoints/<string:path>",
        type="http",
        auth="none",
        methods=["GET"],
        csrf=False,
    )
    def get_endpoint_info(self, path, **kwargs):
        """Get information about a specific endpoint.
        
        Args:
            path: The endpoint path
            
        Returns:
            JSON response with endpoint details
        """
        try:
            # Convert path to internal format
            internal_path = "/" + path
            
            endpoint_model = request.env["api.endpoint"].sudo()
            endpoint = endpoint_model.get_endpoint_by_path(internal_path, "GET")
            
            if not endpoint:
                return Response(
                    json.dumps({
                        "success": False,
                        "error": f"Endpoint not found: {internal_path}",
                    }),
                    status=404,
                    mimetype="application/json",
                )
            
            result = {
                "success": True,
                "endpoint": {
                    "name": endpoint.name,
                    "path": endpoint.get_full_endpoint_path(),
                    "method": endpoint.method,
                    "description": endpoint.description,
                    "parameters": json.loads(endpoint.parameters or "{}"),
                    "response_format": json.loads(endpoint.response_format or "{}"),
                    "required_permissions": endpoint.required_permissions,
                    "authenticated": endpoint.authenticated_only,
                },
            }
            
            return Response(
                json.dumps(result),
                status=200,
                mimetype="application/json",
            )
        except Exception as e:
            _logger.error(f"Error getting endpoint info: {e}")
            return Response(
                json.dumps({"success": False, "error": str(e)}),
                status=500,
                mimetype="application/json",
            )
    
    def _authenticate_request(self):
        """Authenticate the request using API key.
        
        Returns:
            tuple: (authenticated: bool, user: api.user record or None, error: str or None)
        """
        # Get Authorization header
        auth_header = request.httprequest.headers.get("Authorization", "")
        
        if not auth_header:
            return False, None, "Missing Authorization header"
        
        if not auth_header.startswith("Bearer "):
            return False, None, "Invalid Authorization header format. Use 'Bearer <api_key>'"
        
        api_key = auth_header[7:]  # Remove "Bearer " prefix
        
        # Check API key — sudo required: route is auth="none", no session user
        api_user_model = request.env["api.user"].sudo()
        user = api_user_model.check_api_key(api_key)
        
        if not user:
            return False, None, "Invalid or expired API key"
        
        return True, user, None
    
    def _log_request(self, endpoint_id, user_id, status, response_time, error_message=None):
        """Log API request.

        Args:
            endpoint_id: ID of the endpoint
            user_id: ID of the API user
            status: HTTP status code
            response_time: Response time in milliseconds
            error_message: Optional error message
        """
        try:
            # Savepoint ensures a logging failure never aborts the outer transaction.
            with request.env.cr.savepoint():
                request.env["api.endpoint.log"].sudo().create({
                    "endpoint_id": endpoint_id,
                    "user_id": user_id,
                    "request_method": request.httprequest.method,
                    "request_path": request.httprequest.path,
                    "request_body": request.httprequest.get_data(as_text=True)[:10000],
                    "response_status": status,
                    "response_time_ms": response_time,
                    "ip_address": request.httprequest.remote_addr,
                    "user_agent": request.httprequest.headers.get("User-Agent", "")[:500],
                    "error_message": error_message,
                })
        except Exception as e:
            _logger.error(f"Error logging request: {e}")
    
    def _execute_model_operation(self, endpoint, user_id, record_id=None, data=None):
        """Execute the operation on the model.
        
        Args:
            endpoint: api.endpoint record
            user_id: API user ID
            record_id: Optional record ID
            data: Optional request data
            
        Returns:
            tuple: (success: bool, result: any, error: str or None)
        """
        try:
            # Use with_user(SUPERUSER_ID) rather than sudo() so env.user resolves
            # to a real user record with a valid partner_id.  sudo() on auth="none"
            # routes leaves env.user.partner_id as False, which breaks
            # mail_thread._compute_message_needaction (integer = boolean SQL error).
            model = _operation_env()[endpoint.model_name]
            
            if endpoint.method == "GET":
                if record_id:
                    # Read single record
                    record = model.browse(record_id)
                    if not record.exists():
                        return False, None, f"Record {record_id} not found"
                    result = record.read()
                    return True, result[0] if result else None, None
                else:
                    # List records
                    domain = []
                    limit = 100
                    offset = 0
                    order = "id"
                    
                    # Parse query parameters
                    if data:
                        if "filters" in data:
                            try:
                                domain = data["filters"]
                            except:
                                pass
                        if "limit" in data:
                            limit = int(data["limit"])
                        if "offset" in data:
                            offset = int(data["offset"])
                        if "order" in data:
                            order = data["order"]
                    
                    records = model.search(domain, limit=limit, offset=offset, order=order)
                    count = len(records)
                    result = {
                        "count": count,
                        "results": records.read(),
                    }
                    return True, result, None
            
            elif endpoint.method == "POST":
                # Create new record.  Wrapped in _retry_on_serialization so a
                # SerializationFailure raised by Postgres under concurrent
                # writes re-runs in a fresh savepoint instead of bubbling up
                # as a 500 to the client.
                if not data or "data" not in data:
                    return False, None, "Missing 'data' field in request body"

                def _do_create():
                    with request.env.cr.savepoint():
                        rec = model.create(data["data"])
                        return rec.id, rec.read()[0]
                rec_id, rec_data = _retry_on_serialization(
                    _do_create, log_label=f"POST {endpoint.path}",
                )
                return True, {"id": rec_id, "data": rec_data}, None

            elif endpoint.method == "PUT":
                # Update record — same retry pattern as POST.  The browse +
                # exists() check is also re-done each attempt because after a
                # savepoint rollback any cached values on `record` are stale.
                if not record_id:
                    return False, None, "Missing record ID in path"
                if not data or "data" not in data:
                    return False, None, "Missing 'data' field in request body"

                def _do_write():
                    with request.env.cr.savepoint():
                        rec = model.browse(record_id)
                        if not rec.exists():
                            raise UserError(_("Record %s not found") % record_id)
                        rec.write(data["data"])
                        return rec.id
                try:
                    _retry_on_serialization(
                        _do_write, log_label=f"PUT {endpoint.path}",
                    )
                except UserError as ue:
                    return False, None, str(ue)
                return True, {"id": record_id, "success": True}, None

            elif endpoint.method == "DELETE":
                # Delete record
                if not record_id:
                    return False, None, "Missing record ID in path"

                record = model.browse(record_id)
                if not record.exists():
                    return False, None, f"Record {record_id} not found"
                
                record.unlink()
                return True, {"id": record_id, "success": True}, None
            
            else:
                return False, None, f"Unsupported method: {endpoint.method}"
                
        except AccessError as e:
            return False, None, f"Access denied: {str(e)}"
        except Exception as e:
            # Log the full traceback: the API response and request log keep only
            # the one-line message, which is not enough to diagnose model errors.
            _logger.exception("Error executing %s %s: %s", endpoint.method, endpoint.path, e)
            return False, None, str(e)
    
    @http.route(
        _base_path + "/<path:subpath>",
        type="http",
        auth="none",
        methods=["GET", "POST", "PUT", "DELETE"],
        csrf=False,
    )
    def handle_api_request(self, subpath, **kwargs):
        """Handle all API requests.
        
        Args:
            subpath: The path after /api/v1/
            
        Returns:
            JSON response
        """
        start_time = time.time()
        
        # Extract the internal path from the subpath
        # Handle both /api/v1/path and /api/v1.0/path formats
        subpath = "/" + subpath
        
        # Remove version prefix from path (e.g., /api/v1.0/ -> /product/template)
        import re
        version_match = re.match(r"^(/api/v[\d.]+)(/.+)$", subpath)
        if version_match:
            # Use the path without the version prefix
            path = version_match.group(2)
        else:
            path = subpath
        
        return self._execute_request(path)
    
    @http.route(
        _base_path + ".0/<path:subpath>",
        type="http",
        auth="none",
        methods=["GET", "POST", "PUT", "DELETE"],
        csrf=False,
    )
    def handle_api_request_v10(self, subpath, **kwargs):
        """Handle all API requests for version 1.0.
        
        Args:
            subpath: The path after /api/v1.0/
            
        Returns:
            JSON response
        """
        start_time = time.time()
        path = "/" + subpath
        return self._execute_request(path, start_time)
    
    def _execute_request(self, path, start_time=None):
        """Execute API request.
        
        Args:
            path: The API path (without version prefix)
            start_time: Optional start time for response time calculation
            
        Returns:
            JSON response
        """
        # Initialize start_time if not provided
        if start_time is None:
            start_time = time.time()
        
        # Parse request data
        try:
            if request.httprequest.method in ["POST", "PUT", "PATCH"]:
                data = json.loads(request.httprequest.get_data(as_text=True) or "{}")
            else:
                data = request.params
        except json.JSONDecodeError as e:
            return Response(
                json.dumps({"success": False, "error": f"Invalid JSON: {str(e)}"}),
                status=400,
                mimetype="application/json",
            )
        
        # Find the endpoint — sudo() required: route is auth="none"
        method = request.httprequest.method
        endpoint_model = request.env["api.endpoint"].sudo()
        endpoint = endpoint_model.get_endpoint_by_path(path, method)
        
        if not endpoint:
            return Response(
                json.dumps({
                    "success": False,
                    "error": f"Endpoint not found: {method} {path}",
                }),
                status=404,
                mimetype="application/json",
            )
        
        # Check if authentication is required - always try to authenticate if API key provided
        user = None
        authenticated = False
        auth_header = request.httprequest.headers.get("Authorization", "")
        has_api_key = auth_header.startswith("Bearer ")
        
        # If endpoint requires authentication OR API key is provided, we need to authenticate
        if endpoint.authenticated_only or has_api_key:
            authenticated, user, error = self._authenticate_request()
            
            # If API key was provided but authentication failed
            if has_api_key and not authenticated:
                return Response(
                    json.dumps({"success": False, "error": error}),
                    status=401,
                    mimetype="application/json",
                )
            
            # If endpoint requires authentication but no key provided
            if endpoint.authenticated_only and not has_api_key:
                return Response(
                    json.dumps({"success": False, "error": "Authentication required. Please provide a valid API key."}),
                    status=401,
                    mimetype="application/json",
                )
        
        # If user is authenticated (via API key), check endpoint permissions
        if user:
            # Check if user can access this endpoint
            if not user.can_access_endpoint(endpoint):
                # Build helpful error message with endpoint info
                endpoint_info = f"{endpoint.method} {endpoint.path}"
                user_name = user.name or 'Unknown User'
                
                # Get available endpoints for this user
                allowed_endpoints = user.permissions.mapped('name') or []
                allowed_list = ', '.join(allowed_endpoints[:5]) if allowed_endpoints else 'none'
                if len(allowed_endpoints) > 5:
                    allowed_list += f' and {len(allowed_endpoints) - 5} more'
                
                error_msg = (
                    f"Access denied to endpoint: {endpoint_info}. "
                    f"Your API key ({user_name}) does not have permission to access this endpoint. "
                    f"Allowed endpoints: {allowed_list}. "
                    f"Please request access from your Odoo administrator."
                )
                return Response(
                    json.dumps({
                        "success": False,
                        "error": error_msg,
                        "endpoint": endpoint_info,
                        "your_permissions": allowed_endpoints,
                    }),
                    status=403,
                    mimetype="application/json",
                )
        
        # Extract record ID from path if present
        record_id = None
        id_match = re.search(r"/(\d+)(?:/|$)", path)
        if id_match:
            record_id = int(id_match.group(1))
        
        # Execute the operation
        # Check if custom code should be used (use checkbox or auto-detect if code is present)
        if (endpoint.use_custom_code or endpoint.custom_code) and endpoint.custom_code:
            # Use with_user(SUPERUSER_ID) rather than sudo() so that env.user
            # resolves to the actual admin user record (with a valid partner_id).
            # sudo() in auth="none" routes leaves env.user.partner_id as False,
            # which breaks mail_thread._compute_message_needaction (integer = boolean).
            execution_env = _operation_env()
            
            # Execute custom code
            success, result, error = _execute_custom_code(
                execution_env,
                endpoint.custom_code,
                data,
                record_id
            )
        elif endpoint.model_name:
            # Use standard model operations
            success, result, error = self._execute_model_operation(
                endpoint, user.id if endpoint.authenticated_only else None,
                record_id, data
            )
        else:
            success, result, error = False, None, "No model configured and no custom code provided"
        
        # Calculate response time
        response_time = (time.time() - start_time) * 1000
        
        # Log the request
        self._log_request(
            endpoint.id,
            user.id if endpoint.authenticated_only else None,
            200 if success else 400,
            response_time,
            error,
        )
        
        if not success:
            return Response(
                json.dumps({"success": False, "error": error}),
                status=400,
                mimetype="application/json",
            )
        
        return Response(
            json.dumps({"success": True, "data": result}, default=_json_default),
            status=200,
            mimetype="application/json",
        )
    
    @http.route(
        _base_path + "/scan",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def trigger_scan(self, module_name=None):
        """Trigger a scan of installed modules to discover endpoints.
        
        Args:
            module_name: Optional specific module to scan
            
        Returns:
            JSON response with scan results
        """
        _require_system_user()
        try:
            scanner = request.env["api.scanner"]
            
            if module_name:
                count = scanner.scan_specific_module(module_name)
            else:
                count = scanner.scan_all_modules()
            
            return {
                "success": True,
                "message": f"Scan complete. {count} endpoints processed.",
            }
        except Exception as e:
            _logger.error(f"Error during scan: {e}")
            return {
                "success": False,
                "error": str(e),
            }
    
    @http.route(
        _base_path + "/openapi.json",
        type="http",
        auth="none",
        methods=["GET"],
        csrf=False,
    )
    def openapi_spec(self, **kwargs):
        """Return an OpenAPI 3.0 spec for all active endpoints.

        GET /api/v1/openapi.json

        Returns:
            JSON response with OpenAPI 3.0 specification
        """
        try:
            endpoint_model = request.env["api.endpoint"].sudo()
            endpoints = endpoint_model.search([("active", "=", True)])

            paths = {}
            for ep in endpoints:
                full_path = ep.get_full_endpoint_path()
                method = ep.method.lower()

                try:
                    params = json.loads(ep.parameters or "{}")
                except Exception:
                    params = {}

                operation = {
                    "summary": ep.name,
                    "description": ep.description or "",
                    "operationId": f"{method}_{ep.path.replace('/', '_').strip('_')}",
                    "tags": [ep.module_name or "general"],
                    "parameters": [],
                    "responses": {
                        "200": {
                            "description": "Successful response",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "success": {"type": "boolean"},
                                            "data": {"type": "object"},
                                        },
                                    }
                                }
                            },
                        },
                        "400": {"description": "Bad Request"},
                        "401": {"description": "Unauthorized - Bearer token required"},
                        "403": {"description": "Forbidden"},
                        "404": {"description": "Not Found"},
                        "500": {"description": "Internal Server Error"},
                    },
                }

                if ep.authenticated_only:
                    operation["security"] = [{"bearerAuth": []}]

                if method in ["post", "put", "patch"] and params:
                    props = {
                        k: {
                            "type": v.get("type", "string"),
                            "description": v.get("description", ""),
                        }
                        for k, v in params.items()
                    }
                    operation["requestBody"] = {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": props}
                            }
                        },
                    }
                elif method == "get" and params:
                    for pname, pinfo in params.items():
                        operation["parameters"].append({
                            "name": pname,
                            "in": "query",
                            "description": pinfo.get("description", ""),
                            "required": pinfo.get("required", False),
                            "schema": {"type": pinfo.get("type", "string")},
                        })

                if full_path not in paths:
                    paths[full_path] = {}
                paths[full_path][method] = operation

            base_url = request.env["ir.config_parameter"].sudo().get_str("web.base.url", "/")

            spec = {
                "openapi": "3.0.0",
                "info": {
                    "title": "Odoo API Agent",
                    "version": "1.0.0",
                    "description": "Auto-generated REST API documentation for Odoo API Agent",
                },
                "servers": [{"url": base_url, "description": "Odoo instance"}],
                "components": {
                    "securitySchemes": {
                        "bearerAuth": {
                            "type": "http",
                            "scheme": "bearer",
                            "bearerFormat": "API Key (odoo_...)",
                        }
                    }
                },
                "paths": paths,
            }

            return Response(
                json.dumps(spec, indent=2),
                status=200,
                mimetype="application/json",
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                },
            )
        except Exception as e:
            _logger.error(f"Error generating OpenAPI spec: {e}")
            return Response(
                json.dumps({"success": False, "error": str(e)}),
                status=500,
                mimetype="application/json",
            )

    @http.route(
        _base_path + "/generate",
        type="http",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def generate_endpoint_code(self, **kwargs):
        """AI-powered endpoint code generation and registration.

        POST /api/v1/generate
        Body (JSON):
            model       (str, required)  - Odoo model technical name (e.g. "sale.order")
            path        (str, required)  - URL path (e.g. "/sales/orders")
            method      (str, default GET) - HTTP method
            description (str, optional) - What the endpoint should do
            provider    (str, default "anthropic") - AI provider code

        Returns:
            JSON with the registered endpoint details
        """
        _require_system_user()
        # Stands in for the CSRF token (csrf=False because callers send JSON): a page on another site
        # cannot send application/json without a CORS preflight, which Odoo never grants.
        if request.httprequest.mimetype != "application/json":
            return Response(
                json.dumps({"success": False, "error": "Content-Type must be application/json"}),
                status=415,
                mimetype="application/json",
            )
        try:
            data = json.loads(request.httprequest.get_data(as_text=True) or "{}")

            model_name = data.get("model", "").strip()
            path = data.get("path", "").strip()
            method = data.get("method", "GET").upper()
            description = data.get("description", "")
            provider_code = data.get("provider", "anthropic")

            if not model_name or not path:
                return Response(
                    json.dumps({"success": False, "error": "'model' and 'path' are required"}),
                    status=400,
                    mimetype="application/json",
                )

            if not path.startswith("/"):
                path = "/" + path

            if method not in ["GET", "POST", "PUT", "PATCH", "DELETE"]:
                return Response(
                    json.dumps({"success": False, "error": f"Invalid method: {method}"}),
                    status=400,
                    mimetype="application/json",
                )

            # Validate model exists in Odoo
            ir_model = request.env["ir.model"].sudo().search(
                [("model", "=", model_name)], limit=1
            )
            if not ir_model:
                return Response(
                    json.dumps({"success": False, "error": f"Model '{model_name}' not found"}),
                    status=404,
                    mimetype="application/json",
                )

            # Build AI prompt for code generation
            prompt = (
                f"Generate production Python code for an Odoo REST API endpoint.\n\n"
                f"Model: {model_name}\n"
                f"HTTP Method: {method}\n"
                f"Path: {path}\n"
                f"Description: {description or f'{method} operation on {model_name}'}\n\n"
                f"Requirements:\n"
                f"- Define a function: def execute(env, data, record_id=None)\n"
                f"- env: Odoo environment; data: dict of request params/body; record_id: int or None\n"
                f"- Return a dict with the result (will be JSON-serialised)\n"
                f"- Use env['{model_name}'] to access the model\n"
                f"- Handle errors gracefully (return dict with 'error' key, do not raise)\n"
                f"- For GET list: use domain/limit/offset from data\n"
                f"- For GET single: browse(record_id).read()[0]\n"
                f"- For POST: model.create(data.get('data', {{}}))\n"
                f"- For PUT/PATCH: model.browse(record_id).write(data.get('data', {{}}))\n"
                f"- For DELETE: model.browse(record_id).unlink()\n\n"
                f"Return ONLY the Python code. No markdown. No explanation."
            )

            generated_code = None
            generation_source = "ai"
            try:
                factory = request.env["ai.service.factory"].sudo()
                service = factory.get_service(provider_code)
                ai_models = request.env["ai.model"].sudo().search([
                    ("provider_id.code", "=", provider_code),
                    ("active", "=", True),
                ])
                model_tech = ai_models[0].technical_name if ai_models else provider_code
                generated_code = service.generate_text(prompt=prompt, model_name=model_tech)
            except Exception as ai_err:
                _logger.warning(f"AI code gen failed ({ai_err}), using template fallback")
                generation_source = "template"

            if not generated_code:
                generated_code = _build_template_code(model_name, method, path)
                generation_source = "template"

            # Upsert the api.endpoint record
            endpoint_model = request.env["api.endpoint"].sudo()
            existing = endpoint_model.search(
                [("path", "=", path), ("method", "=", method)], limit=1
            )
            vals = {
                "name": description or f"{method} {model_name}",
                "path": path,
                "method": method,
                "model_id": ir_model.id,
                "description": description or f"AI-generated endpoint for {model_name}",
                "custom_code": generated_code,
                "use_custom_code": True,
                "active": True,
                "authenticated_only": True,
            }

            if existing:
                existing.write(vals)
                endpoint = existing
                action = "updated"
            else:
                endpoint = endpoint_model.create(vals)
                action = "created"

            return Response(
                json.dumps({
                    "success": True,
                    "action": action,
                    "generation_source": generation_source,
                    "endpoint": {
                        "id": endpoint.id,
                        "name": endpoint.name,
                        "path": endpoint.get_full_endpoint_path(),
                        "method": endpoint.method,
                        "model": model_name,
                        "authenticated": endpoint.authenticated_only,
                        "call_url": endpoint.full_endpoint_url,
                    },
                }),
                status=200,
                mimetype="application/json",
            )
        except Exception as e:
            _logger.error(f"Error in generate_endpoint_code: {e}")
            return Response(
                json.dumps({"success": False, "error": str(e)}),
                status=500,
                mimetype="application/json",
            )

    @http.route(
        _base_path + "/health",
        type="http",
        auth="none",
        methods=["GET"],
        csrf=False,
    )
    def health_check(self, **kwargs):
        """Health check endpoint.
        
        Returns:
            JSON response indicating API status
        """
        return Response(
            json.dumps({
                "success": True,
                "status": "healthy",
                "timestamp": datetime.now().isoformat(),
            }),
            status=200,
            mimetype="application/json",
        )
