"""Published CPCA content over the Odoo Nexus REST API (``/api/v1.0/cpca/...``).

The website backend calls these with the Nexus API key it already uses for CRM
(``Authorization: Bearer <key>``), so it needs no database header and no second
Odoo credential. Each route is also an ``api.endpoint`` record
(data/cpca_nexus_endpoints.xml), so Nexus's per-key permissions and request log
apply: a key gets these routes when it has "Access all endpoints" or when the
endpoints are ticked on it. Archiving an endpoint record switches its route off.

These routes are declared here, not run through Nexus's catch-all
``/api/v1.0/<path:subpath>``: werkzeug matches the static ``cpca`` segment before
the ``<path:>`` converter, and the catch-all can't pass path parameters
(kind, slug, key) to endpoint code.

Bodies are the same JSON the JSON-2 calls returned (``cpca_active_list``,
``cpca_published_list``, ``cpca_published_get``, ``cpca_published_file``), including
``false`` with status 200 when an article or file is not published. Only auth and
parameter errors use Nexus's ``{"success": false, "error": ...}`` shape.

The methods run as the superuser: the Nexus key belongs to an ``api.user``, not to
an Odoo user, so there is no user whose access rights could apply. The methods
filter on ``state = 'published'`` themselves (and ``active`` for the taxonomies),
which is what keeps drafts out; tests/test_nexus_api.py checks it through these routes.
"""

import json
import logging
import time

from odoo import SUPERUSER_ID, http
from odoo.http import Response, request

_logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1.0/cpca"
BOOL_PARAMS = {"1": True, "true": True, "0": False, "false": False}


def _superuser_env():
    """Superuser environment, made the transaction's default one.

    On auth="none" routes the default environment has no user, and pending writes
    (the Nexus request counter, the request log) are flushed in it; odoo_nexus's
    ``_operation_env`` does the same for its own routes.
    """
    env = request.env(user=SUPERUSER_ID, su=True)
    env.transaction.default_env = env
    return env


def _json_response(payload, status=200):
    return Response(json.dumps(payload), status=status, mimetype="application/json")


def _error(status, message):
    return _json_response({"success": False, "error": message}, status=status)


def _optional_bool(value, name):
    """None for a missing or empty query parameter, else a boolean; ValueError otherwise."""
    if value in (None, ""):
        return None
    try:
        return BOOL_PARAMS[value.strip().lower()]
    except KeyError:
        raise ValueError(f"'{name}' must be true, false, 1 or 0") from None


class CpcaNexusApi(http.Controller):
    def _serve(self, endpoint_xmlid, call):
        """Authenticate the Nexus key for this endpoint, run ``call(env)`` and log the request."""
        start = time.time()
        env = _superuser_env()
        endpoint = env.ref(f"cpca_articles.{endpoint_xmlid}", raise_if_not_found=False)
        if not endpoint or not endpoint.active:
            return _error(404, "Endpoint not found")

        auth_header = request.httprequest.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return _error(401, "Authentication required. Use 'Authorization: Bearer <api_key>'.")
        api_user = env["api.user"].check_api_key(auth_header[len("Bearer "):])
        if not api_user:
            return _error(401, "Invalid or expired API key")
        if not api_user.can_access_endpoint(endpoint):
            self._log(env, endpoint, api_user, 403, start, "API key not allowed on this endpoint")
            return _error(403, f"Access denied to endpoint: GET {endpoint.path}")

        try:
            result = call(env)
        except ValueError as e:
            self._log(env, endpoint, api_user, 400, start, str(e))
            return _error(400, str(e))
        self._log(env, endpoint, api_user, 200, start)
        return _json_response(result)

    def _log(self, env, endpoint, api_user, status, start, error=None):
        """Nexus request log entry; a logging failure never fails the request."""
        httprequest = request.httprequest
        try:
            with env.cr.savepoint():
                env["api.endpoint.log"].create(
                    {
                        "endpoint_id": endpoint.id,
                        "user_id": api_user.id,
                        "request_method": httprequest.method,
                        "request_path": httprequest.full_path.rstrip("?"),
                        "response_status": status,
                        "response_time_ms": (time.time() - start) * 1000,
                        "ip_address": httprequest.remote_addr,
                        "user_agent": httprequest.headers.get("User-Agent", "")[:500],
                        "error_message": error,
                    }
                )
        except Exception:
            _logger.exception("Could not log CPCA API request %s", httprequest.path)

    @http.route(f"{API_PREFIX}/categories", type="http", auth="none", methods=["GET"], csrf=False, save_session=False)
    def categories(self, **kwargs):
        return self._serve("nexus_endpoint_categories", lambda env: env["cpca.article.category"].cpca_active_list())

    @http.route(f"{API_PREFIX}/resource-types", type="http", auth="none", methods=["GET"], csrf=False, save_session=False)
    def resource_types(self, **kwargs):
        return self._serve("nexus_endpoint_resource_types", lambda env: env["cpca.resource.type"].cpca_active_list())

    @http.route(f"{API_PREFIX}/articles", type="http", auth="none", methods=["GET"], csrf=False, save_session=False)
    def articles(self, kind=None, featured=None, **kwargs):
        def call(env):
            return env["cpca.article"].cpca_published_list(
                kind=kind or None, featured=_optional_bool(featured, "featured")
            )

        return self._serve("nexus_endpoint_articles", call)

    @http.route(
        f"{API_PREFIX}/articles/<string:kind>/<string:slug>",
        type="http", auth="none", methods=["GET"], csrf=False, save_session=False,
    )
    def article(self, kind, slug, **kwargs):
        return self._serve("nexus_endpoint_article", lambda env: env["cpca.article"].cpca_published_get(kind, slug))

    @http.route(
        f"{API_PREFIX}/articles/<string:kind>/<string:slug>/files/<string:key>",
        type="http", auth="none", methods=["GET"], csrf=False, save_session=False,
    )
    def article_file(self, kind, slug, key, **kwargs):
        return self._serve(
            "nexus_endpoint_article_file", lambda env: env["cpca.article"].cpca_published_file(kind, slug, key)
        )
