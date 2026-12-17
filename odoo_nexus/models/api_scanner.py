import logging
import json
from datetime import datetime

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


# Standard CRUD operations mapping
CRUD_OPERATIONS = {
    "create": {"method": "POST", "suffix": "", "description": "Create new record"},
    "read": {"method": "GET", "suffix": "", "description": "Read/list records"},
    "write": {"method": "PUT", "suffix": "/<int:id>", "description": "Update existing record"},
    "unlink": {"method": "DELETE", "suffix": "/<int:id>", "description": "Delete record"},
    "search": {"method": "GET", "suffix": "/search", "description": "Search records with filters"},
    "read_group": {"method": "GET", "suffix": "/read_group", "description": "Read records with grouping"},
}

# Common model patterns and their endpoint mappings
MODEL_ENDPOINT_PATTERNS = {
    # E-commerce patterns
    "product.product": {
        "name": "Products",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "product.template": {
        "name": "Product Templates",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "product.category": {
        "name": "Product Categories",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "sale.order": {
        "name": "Sales Orders",
        "endpoints": ["list", "search", "read", "create", "write", "unlink", "confirm", "cancel"],
    },
    "sale.order.line": {
        "name": "Sales Order Lines",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "account.move": {
        "name": "Invoices/Journal Entries",
        "endpoints": ["list", "search", "read", "create", "write", "unlink", "post", "cancel"],
    },
    "account.payment": {
        "name": "Payments",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "stock.picking": {
        "name": "Stock Pickings",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "stock.move": {
        "name": "Stock Moves",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "res.partner": {
        "name": "Partners/Contacts",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "res.users": {
        "name": "Users",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "res.company": {
        "name": "Companies",
        "endpoints": ["list", "search", "read", "write"],
    },
    "crm.lead": {
        "name": "CRM Leads",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "crm.team": {
        "name": "CRM Teams",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "mrp.production": {
        "name": "Manufacturing Orders",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "mrp.bom": {
        "name": "Bill of Materials",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "purchase.order": {
        "name": "Purchase Orders",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "purchase.order.line": {
        "name": "Purchase Order Lines",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "hr.employee": {
        "name": "Employees",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "hr.department": {
        "name": "Departments",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "project.project": {
        "name": "Projects",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "project.task": {
        "name": "Project Tasks",
        "endpoints": ["list", "search", "read", "create", "write", "unlink"],
    },
    "account.journal": {
        "name": "Accounting Journals",
        "endpoints": ["list", "search", "read"],
    },
    "account.account": {
        "name": "Chart of Accounts",
        "endpoints": ["list", "search", "read"],
    },
    "uom.uom": {
        "name": "Units of Measure",
        "endpoints": ["list", "search", "read"],
    },
    # ── Fweza Core ────────────────────────────────────────────────────────────
    "fweza.org": {
        "name": "Fweza Organisations",
        "endpoints": [
            "list", "search", "read", "create", "write", "unlink",
            "activate_validate", "activate_set_password",
            "activate_resend", "activate_verify_code",
        ],
    },
    "fweza.org.user": {
        "name": "Fweza Org Users",
        "endpoints": ["login", "info"],
    },
}


class ApiScanner(models.AbstractModel):
    """Scanner for detecting installed modules and their functionalities."""
    
    _name = "api.scanner"
    _description = "API Endpoint Scanner"
    
    @api.model
    def get_installed_modules(self):
        """Get all installed modules.
        
        Returns:
            list: List of installed module records
        """
        return self.env["ir.module.module"].search([
            ("state", "=", "installed"),
        ])
    
    @api.model
    def get_all_models(self):
        """Get all available Odoo models.
        
        Returns:
            list: List of ir.model records
        """
        return self.env["ir.model"].search([])
    
    @api.model
    def get_model_endpoints(self, model):
        """Generate API endpoints for a given model.
        
        Args:
            model: ir.model record
            
        Returns:
            list: List of endpoint dictionaries
        """
        endpoints = []
        model_name = model.model
        
        # Check if model matches any known patterns
        pattern_config = MODEL_ENDPOINT_PATTERNS.get(model_name, {})
        endpoint_names = pattern_config.get("endpoints", ["list", "search", "read", "create", "write", "unlink"])
        
        # Generate base path from model name
        base_path = self._model_to_path(model_name)
        
        for endpoint_name in endpoint_names:
            endpoint = self._create_endpoint_config(
                model_name=model_name,
                model=model,
                endpoint_name=endpoint_name,
                base_path=base_path,
            )
            if endpoint:
                endpoints.append(endpoint)
        
        return endpoints
    
    def _model_to_path(self, model_name):
        """Convert model name to API path.
        
        Args:
            model_name: The technical model name
            
        Returns:
            str: The API path
        """
        legacy_aliases = {
            'fweza.order': 'fweza.org.order',
            'fweza.order.line': 'fweza.org.order.line',
            'fweza.commission': 'fweza.org.commission',
            'fweza.commission.line': 'fweza.org.commission.line',
            'fweza.commission.batch': 'fweza.org.commission.batch',
            'fweza.service': 'fweza.org.service',
            'fweza.chair': 'fweza.org.slot',
        }
        model_name = legacy_aliases.get(model_name, model_name)

        # Convert model name to path format
        # e.g., "product.product" -> "/products"
        path = "/" + model_name.replace(".", "/").replace("_", "-")
        # Remove redundant slashes and make singular
        path = path.replace("//", "/")
        # Simple singularization (basic implementation)
        if path.endswith("s") and not path.endswith("ss"):
            path = path[:-1]
        return path
    
    def _create_endpoint_config(self, model_name, model, endpoint_name, base_path):
        """Create endpoint configuration for a model operation.
        
        Args:
            model_name: Technical model name
            model: ir.model record
            endpoint_name: Name of the operation
            base_path: Base API path for the model
            
        Returns:
            dict or None: Endpoint configuration or None if not applicable
        """
        label = model.name or model_name

        if endpoint_name == "list":
            return {
                "name": f"List {label}",
                "path": base_path,
                "method": "GET",
                "model_id": model.id,
                "description": f"List all {label} records",
                "parameters": json.dumps({
                    "domain": {"type": "array", "description": "Odoo domain expression"},
                    "limit": {"type": "integer", "description": "Max records (default 100)"},
                    "offset": {"type": "integer", "description": "Records to skip"},
                    "order": {"type": "string", "description": "Sort field and direction"},
                }),
                "response_format": json.dumps({"success": True, "count": 2, "data": []}),
                "required_permissions": "read",
                "path_params_description": "",
                "sample_request": "",
                "sample_response": json.dumps({
                    "success": True,
                    "count": 2,
                    "data": [{"id": 1, "name": "Example A"}, {"id": 2, "name": "Example B"}],
                }, indent=2),
                "endpoint_notes": (
                    "Supports query parameters:\n"
                    "  domain — Odoo domain filter, e.g. [[\"active\",\"=\",true]]\n"
                    "  limit  — maximum records returned (default 100)\n"
                    "  offset — records to skip for pagination\n"
                    "  order  — sort field, e.g. \"name asc\""
                ),
            }
        elif endpoint_name == "search":
            return {
                "name": f"Search {label}",
                "path": base_path + "/search",
                "method": "GET",
                "model_id": model.id,
                "description": f"Search {label} records with Odoo domain filters",
                "parameters": json.dumps({
                    "domain": {"type": "array", "description": "Odoo domain expression"},
                    "limit": {"type": "integer", "description": "Maximum records"},
                    "offset": {"type": "integer", "description": "Records to skip"},
                }),
                "response_format": json.dumps({"success": True, "count": 1, "data": []}),
                "required_permissions": "read",
                "path_params_description": "",
                "sample_request": "",
                "sample_response": json.dumps({
                    "success": True,
                    "count": 1,
                    "data": [{"id": 1, "name": "Matching Record"}],
                }, indent=2),
                "endpoint_notes": "Pass domain as a URL query parameter using Odoo domain syntax.",
            }
        elif endpoint_name == "read":
            return {
                "name": f"Read {label}",
                "path": base_path + "/<int:id>",
                "method": "GET",
                "model_id": model.id,
                "description": f"Retrieve a single {label} record by its ID",
                "parameters": json.dumps({
                    "id": {"type": "integer", "description": "Record ID", "required": True},
                }),
                "response_format": json.dumps({"success": True, "data": {}}),
                "required_permissions": "read",
                "path_params_description": "/{id}  integer  Required — the record ID to retrieve",
                "sample_request": "",
                "sample_response": json.dumps({
                    "success": True,
                    "data": {"id": 42, "name": "Example Record"},
                }, indent=2),
                "endpoint_notes": "Returns the full record with all readable fields.",
            }
        elif endpoint_name == "create":
            return {
                "name": f"Create {label}",
                "path": base_path,
                "method": "POST",
                "model_id": model.id,
                "description": f"Create a new {label} record",
                "parameters": json.dumps({
                    "data": {"type": "object", "description": "Field values for the new record"},
                }),
                "response_format": json.dumps({"success": True, "id": 42, "data": {}}),
                "required_permissions": "create",
                "path_params_description": "",
                "sample_request": json.dumps({"data": {"name": "New Record"}}, indent=2),
                "sample_response": json.dumps({
                    "success": True,
                    "id": 42,
                    "data": {"id": 42, "name": "New Record"},
                }, indent=2),
                "endpoint_notes": (
                    "Wrap the field values inside a 'data' key in the request body.\n"
                    "Required fields depend on the model's constraints."
                ),
            }
        elif endpoint_name == "write":
            return {
                "name": f"Update {label}",
                "path": base_path + "/<int:id>",
                "method": "PUT",
                "model_id": model.id,
                "description": f"Update an existing {label} record",
                "parameters": json.dumps({
                    "id": {"type": "integer", "description": "Record ID", "required": True},
                    "data": {"type": "object", "description": "Fields to update"},
                }),
                "response_format": json.dumps({"success": True, "id": 42}),
                "required_permissions": "write",
                "path_params_description": "/{id}  integer  Required — the record ID to update",
                "sample_request": json.dumps({"data": {"name": "Updated Name"}}, indent=2),
                "sample_response": json.dumps({"success": True, "id": 42}, indent=2),
                "endpoint_notes": (
                    "Only send the fields you want to change inside the 'data' key.\n"
                    "Omitted fields are left unchanged."
                ),
            }
        elif endpoint_name == "unlink":
            return {
                "name": f"Delete {label}",
                "path": base_path + "/<int:id>",
                "method": "DELETE",
                "model_id": model.id,
                "description": f"Permanently delete a {label} record",
                "parameters": json.dumps({
                    "id": {"type": "integer", "description": "Record ID", "required": True},
                }),
                "response_format": json.dumps({"success": True, "id": 42}),
                "required_permissions": "unlink",
                "path_params_description": "/{id}  integer  Required — the record ID to delete",
                "sample_request": "",
                "sample_response": json.dumps({"success": True, "id": 42}, indent=2),
                "endpoint_notes": "This action is irreversible. Ensure the record is not referenced elsewhere.",
            }
        elif endpoint_name in ["confirm", "cancel", "post"]:
            return {
                "name": f"{endpoint_name.title()} {label}",
                "path": base_path + "/<int:id>/" + endpoint_name,
                "method": "POST",
                "model_id": model.id,
                "description": f"{endpoint_name.title()} a {label} record",
                "parameters": json.dumps({
                    "id": {"type": "integer", "description": "Record ID", "required": True},
                }),
                "response_format": json.dumps({"success": True, "id": 42, "result": {}}),
                "required_permissions": "write",
                "path_params_description": f"/{{id}}  integer  Required — the record ID to {endpoint_name}",
                "sample_request": "",
                "sample_response": json.dumps({"success": True, "id": 42}, indent=2),
                "endpoint_notes": f"Triggers the '{endpoint_name}' workflow action on the specified record.",
            }

        # ── Fweza activation endpoints ─────────────────────────────────────────
        elif endpoint_name == "activate_validate":
            custom_code = '''def execute(env, data, record_id=None):
    """Validate a Fweza org admin activation token (single-use, from welcome email)."""
    token = (data.get("token") or "").strip()
    if not token:
        raise ValueError("Token is required")
    org = env["fweza.org"].sudo().search([("admin_activation_token", "=", token)], limit=1)
    if not org:
        raise ValueError("Invalid or expired activation token")
    admin_user = org.org_admin_id
    if not admin_user:
        raise ValueError("No admin user associated with this organisation")
    return {
        "org_id":     org.id,
        "org_name":   org.name,
        "org_code":   org.org_code,
        "email":      admin_user.email or admin_user.login,
        "org_status": org.org_status,
    }
'''
            return {
                "name": "Validate Org Activation Token",
                "path": base_path + "/activate/validate",
                "method": "GET",
                "model_id": model.id,
                "description": "Validate a single-use org admin activation token from the welcome email.",
                "parameters": json.dumps({
                    "token": {"type": "string", "description": "Activation token from welcome email URL", "required": True},
                }),
                "response_format": json.dumps({
                    "success": True,
                    "data": {
                        "org_id": 1, "org_name": "Acme", "org_code": "ORG-0001",
                        "email": "admin@example.com", "org_status": "trial",
                    },
                }),
                "required_permissions": "none",
                "authenticated_only": False,
                "use_custom_code": True,
                "custom_code": custom_code,
                "force_update_custom_code": True,
                "sample_request": "GET /api/v1.0/fweza/org/activate/validate?token=<activation_token>",
                "sample_response": '{"success": true, "data": {"org_name": "Acme", "email": "admin@acme.com"}}',
                "endpoint_notes": "Called by the /auth/set-password page on load. Token is single-use and cleared after set-password succeeds.",
            }

        elif endpoint_name == "activate_set_password":
            custom_code = '''def execute(env, data, record_id=None):
    """Set org admin password using activation token, then activate the org."""
    token            = (data.get("token") or "").strip()
    password         = data.get("password") or ""
    confirm_password = data.get("confirm_password") or ""
    if not token or not password or not confirm_password:
        raise ValueError("token, password and confirm_password are required")
    if password != confirm_password:
        raise ValueError("Passwords do not match")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    # Search including inactive users so we don't miss accounts created without passwords
    org = env["fweza.org"].sudo().search([("admin_activation_token", "=", token)], limit=1)
    if not org:
        raise ValueError("Invalid or expired activation token")
    admin_user = env["res.users"].sudo().with_context(active_test=False).browse(org.org_admin_id.id)
    if not admin_user or not admin_user.exists():
        raise ValueError("No admin user found for this organisation")
    # Set password + ensure account is active.
    # fweza_activation=True in context signals our res.users extension to
    # suppress the Odoo "Security Update: Password Changed" notification email.
    admin_user.sudo().with_context(fweza_activation=True).write({
        "active":   True,
        "password": password,
    })
    # Clear the single-use token and code
    org.sudo().write({"admin_activation_token": False, "activation_code": False, "activation_code_expiry": False})
    # Transition org to active
    if org.org_status in ("registered", "trial"):
        org.sudo().action_activate()
    return {
        "org_name":   org.name,
        "org_code":   org.org_code,
        "email":      admin_user.email or admin_user.login,
        "org_status": org.org_status,
        "message":    "Password set successfully. You can now log in to your dashboard.",
    }
'''
            return {
                "name": "Activate Org - Set Admin Password",
                "path": base_path + "/activate/set-password",
                "method": "POST",
                "model_id": model.id,
                "description": "Set the org admin password from the activation token, then mark the org active.",
                "parameters": json.dumps({
                    "token":            {"type": "string", "description": "Activation token", "required": True},
                    "password":         {"type": "string", "description": "New password (min 8 chars)", "required": True},
                    "confirm_password": {"type": "string", "description": "Must match password", "required": True},
                }),
                "response_format": json.dumps({
                    "success": True,
                    "data": {
                        "org_name": "Acme", "org_code": "ORG-0001",
                        "email": "admin@acme.com", "org_status": "active",
                        "message": "Password set successfully.",
                    },
                }),
                "required_permissions": "none",
                "authenticated_only": False,
                "use_custom_code": True,
                "custom_code": custom_code,
                "force_update_custom_code": True,
                "sample_request": 'POST /api/v1.0/fweza/org/activate/set-password\n{"token":"...","password":"...","confirm_password":"..."}',
                "sample_response": '{"success": true, "data": {"org_status": "active", "message": "Password set successfully."}}',
                "endpoint_notes": "Single-use: token is cleared after a successful call. Activates the org automatically.",
            }

        elif endpoint_name == "activate_resend":
            custom_code = '''def execute(env, data, record_id=None):
    """Resend activation email with a fresh token and 6-digit code."""
    import secrets, random
    from datetime import timedelta
    from odoo import fields as F
    email = (data.get("email") or "").strip().lower()
    if not email:
        raise ValueError("Email address is required")
    org = env["fweza.org"].sudo().search([
        ("org_admin_id.email", "=", email),
        ("org_status", "in", ("registered", "trial")),
    ], limit=1)
    if not org:
        return {"message": "If this email is registered and pending activation, you will receive a new link shortly."}
    new_token = secrets.token_urlsafe(32)
    org.write({"admin_activation_token": new_token})
    template = env.ref("fweza_core.mail_template_fweza_org_admin_welcome", raise_if_not_found=False)
    if template:
        template.sudo().send_mail(org.id, force_send=True)
    return {"message": "A new activation link and 6-digit code have been sent to your email."}
'''
            return {
                "name": "Resend Org Activation Email",
                "path": base_path + "/activate/resend",
                "method": "POST",
                "model_id": model.id,
                "description": "Resend the admin activation email with a fresh token and 6-digit code.",
                "parameters": json.dumps({
                    "email": {"type": "string", "description": "Admin email address", "required": True},
                }),
                "response_format": json.dumps({"success": True, "data": {"message": "..."}}),
                "required_permissions": "none",
                "authenticated_only": False,
                "use_custom_code": True,
                "custom_code": custom_code,
                "force_update_custom_code": True,
                "sample_request": 'POST /api/v1.0/fweza/org/activate/resend\n{"email":"admin@example.com"}',
                "sample_response": '{"success": true, "data": {"message": "A new activation link has been sent."}}',
                "endpoint_notes": "Safe to call even if email is not registered (returns same message for security).",
            }

        elif endpoint_name == "activate_verify_code":
            custom_code = '''def execute(env, data, record_id=None):
    """Verify a 6-digit activation code and return the token to proceed with set-password."""
    from odoo import fields as F
    email = (data.get("email") or "").strip().lower()
    code  = (data.get("code")  or "").strip()
    if not email or not code:
        raise ValueError("Email and code are required")
    org = env["fweza.org"].sudo().search([
        ("org_admin_id.email", "=", email),
        ("activation_code", "=", code),
    ], limit=1)
    if not org:
        raise ValueError("Invalid activation code. Please check your email or request a new link.")
    if org.activation_code_expiry and org.activation_code_expiry < F.Datetime.now():
        raise ValueError("This code has expired. Please request a new activation link.")
    admin_user = org.org_admin_id
    return {
        "token":    org.admin_activation_token,
        "email":    admin_user.email or admin_user.login,
        "org_name": org.name,
        "org_code": org.org_code,
    }
'''
            return {
                "name": "Verify Org Activation Code",
                "path": base_path + "/activate/verify-code",
                "method": "GET",
                "model_id": model.id,
                "description": "Verify the 6-digit activation code and return the token for set-password.",
                "parameters": json.dumps({
                    "email": {"type": "string", "description": "Admin email", "required": True},
                    "code":  {"type": "string", "description": "6-digit code from email", "required": True},
                }),
                "response_format": json.dumps({"success": True, "data": {"token": "...", "email": "...", "org_name": "..."}}),
                "required_permissions": "none",
                "authenticated_only": False,
                "use_custom_code": True,
                "custom_code": custom_code,
                "force_update_custom_code": True,
                "sample_request": "GET /api/v1.0/fweza/org/activate/verify-code?email=admin@example.com&code=123456",
                "sample_response": '{"success": true, "data": {"token": "...", "email": "admin@example.com"}}',
                "endpoint_notes": "After successful code verification, use the returned token to call set-password.",
            }

        # ── Fweza user login ───────────────────────────────────────────────────
        elif endpoint_name == "login":
            custom_code = '''def execute(env, data, record_id=None):
    """
    Fweza Login — authenticate a user and return their org context.

    Uses the Nexus API key (no Odoo DB name needed in the request).
    Verifies the password using passlib against the stored hash so we
    never store or transmit credentials in plain text.

    Returns a rich payload the Next.js login route can sign into a JWT.
    """
    from passlib.context import CryptContext as _CC
    _ctx = _CC(schemes=["pbkdf2_sha512", "plaintext"], deprecated=["plaintext"])

    email    = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        raise ValueError("Email and password are required")

    # Find user (search inactive too — they may be activating right now)
    user = env["res.users"].sudo().with_context(active_test=False).search(
        [("login", "=", email)], limit=1
    )
    if not user:
        raise ValueError("Invalid email or password")

    if not user.active:
        raise ValueError("Account not activated yet. Please complete activation using the link in your welcome email.")

    # Fetch hashed password directly (avoids triggering any ORM notification)
    env.cr.execute(
        "SELECT password FROM res_users WHERE id = %s", (user.id,)
    )
    row = env.cr.fetchone()
    if not row or not row[0]:
        raise ValueError("Password not set. Please complete your activation first.")

    if not _ctx.verify(password, row[0]):
        raise ValueError("Invalid email or password")

    # Gather org memberships
    org_users = env["fweza.org.user"].sudo().search([
        ("user_id", "=", user.id),
        ("user_status", "=", "active"),
    ], order="id asc")

    orgs = []
    for ou in org_users:
        org = ou.org_id
        # Gather subscription caps so the frontend can gate menus
        try:
            caps = org.get_caps()
        except Exception:
            caps = {}
        # Always return the machine plan code (e.g. "team"), not the
        # human-readable label ("Team Plan") that org.subscription_plan stores.
        plan_code = caps.get("plan_code", "free_trial") if caps else "free_trial"
        orgs.append({
            "org_id":              org.id,
            "org_name":            org.name,
            "org_code":            org.org_code,
            "org_slug":            org.org_slug,
            "org_status":          org.org_status,
            "subscription_plan":   plan_code,
            "caps":                caps,
            "role":                ou.role,
            "is_all_branches":     ou.is_all_branches,
            "branches": [
                {"id": b.id, "name": b.name, "code": b.branch_code}
                for b in ou.branch_ids
            ],
        })

    primary = orgs[0] if orgs else {}

    return {
        "uid":               user.id,
        "name":              user.name,
        "email":             user.email or user.login,
        "company_id":        user.company_id.id,
        "company_name":      user.company_id.name,
        "org_id":            primary.get("org_id"),
        "org_name":          primary.get("org_name"),
        "org_code":          primary.get("org_code"),
        "org_slug":          primary.get("org_slug"),
        "org_status":        primary.get("org_status"),
        "subscription_plan": primary.get("subscription_plan", "free_trial"),
        "caps":              primary.get("caps", {}),
        "role":              primary.get("role"),
        "orgs":              orgs,
    }
'''
            return {
                "name": "Fweza User Login",
                "path": "/fweza/user/login",
                "method": "POST",
                "model_id": model.id,
                "description": "Authenticate a Fweza user and return their org context. Uses API key — no DB name needed.",
                "parameters": json.dumps({
                    "email":    {"type": "string", "description": "User login email", "required": True},
                    "password": {"type": "string", "description": "User password",   "required": True},
                }),
                "response_format": json.dumps({
                    "success": True,
                    "data": {
                        "uid": 42, "name": "Jane", "email": "jane@example.com",
                        "org_id": 1, "org_name": "Acme", "org_code": "ORG-0001",
                        "role": "org_admin", "orgs": [],
                    },
                }),
                "required_permissions": "none",
                "authenticated_only": False,
                "use_custom_code": True,
                "custom_code": custom_code,
                "force_update_custom_code": True,
                "sample_request": '{"email":"admin@example.com","password":"secret123"}',
                "sample_response": '{"success":true,"data":{"uid":42,"org_name":"Acme","role":"org_admin"}}',
                "endpoint_notes": (
                    "Does NOT require the Odoo DB name. "
                    "Verifies password with passlib — same hash used by Odoo internally. "
                    "Returns the primary org context plus a full orgs array for multi-org users."
                ),
            }

        # ── Fweza user info (by UID — no password) ────────────────────────────
        elif endpoint_name == "info":
            custom_code = '''def execute(env, data, record_id=None):
    """
    Fweza User Info — return live org + subscription context for a UID.

    Called by /api/auth/me (Next.js) to refresh subscription_plan and caps
    in the client session without requiring a re-login.  Takes a uid from
    the JWT-decoded payload (the Next.js route enforces auth; Odoo trusts it).

    Returns exactly the same shape as /fweza/user/login so the frontend
    can use a single parser for both responses.
    """
    uid = data.get("uid")
    if not uid:
        raise ValueError("uid is required")

    user = env["res.users"].sudo().browse(int(uid))
    if not user.exists() or not user.active:
        raise ValueError("User not found or inactive")

    org_users = env["fweza.org.user"].sudo().search([
        ("user_id", "=", user.id),
        ("user_status", "=", "active"),
    ], order="id asc")

    orgs = []
    for ou in org_users:
        org = ou.org_id
        try:
            caps = org.get_caps()
        except Exception:
            caps = {}
        plan_code = caps.get("plan_code", "free_trial") if caps else "free_trial"
        orgs.append({
            "org_id":              org.id,
            "org_name":            org.name,
            "org_code":            org.org_code,
            "org_slug":            org.org_slug,
            "org_status":          org.org_status,
            "subscription_plan":   plan_code,
            "caps":                caps,
            "role":                ou.role,
            "is_all_branches":     ou.is_all_branches,
            "branches": [
                {"id": b.id, "name": b.name, "code": b.branch_code}
                for b in ou.branch_ids
            ],
        })

    primary = orgs[0] if orgs else {}

    return {
        "uid":               user.id,
        "name":              user.name,
        "email":             user.email or user.login,
        "company_id":        user.company_id.id,
        "company_name":      user.company_id.name,
        "org_id":            primary.get("org_id"),
        "org_name":          primary.get("org_name"),
        "org_code":          primary.get("org_code"),
        "org_slug":          primary.get("org_slug"),
        "org_status":        primary.get("org_status"),
        "subscription_plan": primary.get("subscription_plan", "free_trial"),
        "caps":              primary.get("caps", {}),
        "role":              primary.get("role"),
        "orgs":              orgs,
    }
'''
            return {
                "name": "Fweza User Info",
                "path": "/fweza/user/info",
                "method": "POST",
                "model_id": model.id,
                "description": "Return live org + subscription context for an authenticated user by UID. No password required — the caller must already hold a valid session token.",
                "parameters": json.dumps({
                    "uid": {"type": "integer", "description": "Odoo user ID (from JWT)", "required": True},
                }),
                "response_format": json.dumps({
                    "success": True,
                    "data": {
                        "uid": 42, "name": "Jane", "email": "jane@example.com",
                        "org_id": 1, "org_name": "Acme", "org_code": "ORG-0001",
                        "subscription_plan": "team", "caps": {},
                        "role": "org_admin", "orgs": [],
                    },
                }),
                "required_permissions": "none",
                # Returns any user's details for a uid taken from the request body, so it needs an API key.
                "authenticated_only": True,
                "use_custom_code": True,
                "custom_code": custom_code,
                "force_update_custom_code": True,
                "sample_request": '{"uid": 42}',
                "sample_response": '{"success":true,"data":{"uid":42,"subscription_plan":"team","caps":{"plan_code":"team","has_team":true}}}',
                "endpoint_notes": (
                    "Called by /api/auth/me after a plan upgrade to refresh subscription_plan and caps "
                    "without a full re-login.  Returns the same shape as /fweza/user/login."
                ),
            }

        return None

    @api.model
    def scan_all_modules(self):
        """Scan all installed modules and create/update API endpoints.
        
        Returns:
            int: Number of endpoints created/updated
        """
        endpoint_model = self.env["api.endpoint"]
        module_model = self.env["ir.module.module"]
        
        # Get installed modules
        modules = self.get_installed_modules()
        models = self.get_all_models()
        
        endpoints_created = 0
        endpoints_updated = 0
        
        for model in models:
            try:
                # Get endpoints for this model
                endpoint_configs = self.get_model_endpoints(model)
                
                for config in endpoint_configs:
                    # Check if endpoint already exists
                    existing = endpoint_model.search([
                        ("path", "=", config["path"]),
                        ("method", "=", config["method"]),
                    ], limit=1)
                    
                    _spec_fields = {
                        "path_params_description": config.get("path_params_description") or "",
                        "sample_request": config.get("sample_request") or "",
                        "sample_response": config.get("sample_response") or "",
                        "endpoint_notes": config.get("endpoint_notes") or "",
                    }

                    if existing:
                        # Update existing endpoint (only populate spec fields if still empty)
                        write_vals = {
                            "name": config["name"],
                            "model_id": config.get("model_id"),
                            "description": config.get("description"),
                            "parameters": config.get("parameters"),
                            "response_format": config.get("response_format"),
                            "required_permissions": config.get("required_permissions"),
                            "scan_date": fields.Datetime.now(),
                        }
                        for sf, sv in _spec_fields.items():
                            if not getattr(existing, sf, None):
                                write_vals[sf] = sv
                        # Force-update custom code when explicitly requested
                        if config.get("force_update_custom_code") and config.get("custom_code"):
                            write_vals["custom_code"] = config["custom_code"]
                            write_vals["use_custom_code"] = True
                        if "authenticated_only" in config:
                            write_vals["authenticated_only"] = config["authenticated_only"]
                        existing.write(write_vals)
                        endpoints_updated += 1
                    else:
                        # Create new endpoint
                        _create_vals = {
                            "name": config["name"],
                            "path": config["path"],
                            "method": config["method"],
                            "model_id": config.get("model_id"),
                            "module_id": config.get("module_id"),
                            "description": config.get("description"),
                            "parameters": config.get("parameters"),
                            "response_format": config.get("response_format"),
                            "required_permissions": config.get("required_permissions"),
                            "scan_date": fields.Datetime.now(),
                            **_spec_fields,
                        }
                        # Preserve pre-written custom code and auth flags when provided
                        if config.get("custom_code"):
                            _create_vals["custom_code"] = config["custom_code"]
                        if config.get("use_custom_code"):
                            _create_vals["use_custom_code"] = config["use_custom_code"]
                        if "authenticated_only" in config:
                            _create_vals["authenticated_only"] = config["authenticated_only"]
                        endpoint_model.create(_create_vals)
                        endpoints_created += 1
                        
            except Exception as e:
                _logger.error(f"Error processing model {model.model}: {e}")
                continue
        
        _logger.info(f"Scan complete: {endpoints_created} created, {endpoints_updated} updated")
        return endpoints_created + endpoints_updated
    
    @api.model
    def scan_specific_module(self, module_name):
        """Scan a specific module and create/update its API endpoints.
        
        Args:
            module_name: Technical name of the module
            
        Returns:
            int: Number of endpoints created/updated
        """
        endpoint_model = self.env["api.endpoint"]
        module_model = self.env["ir.module.module"]
        
        module = module_model.search([
            ("name", "=", module_name),
            ("state", "=", "installed"),
        ], limit=1)
        
        if not module:
            raise UserError(_(f"Module '{module_name}' is not installed"))
        
        # Get models from this module
        models = self.env["ir.model"].search([
            ("model", "ilike", module_name.replace("module_", "")),
        ])
        
        if not models:
            # Try to get models that have views from this module
            models = self.env["ir.model"].search([])
        
        endpoints_created = 0
        endpoints_updated = 0
        
        for model in models:
            try:
                endpoint_configs = self.get_model_endpoints(model)
                
                for config in endpoint_configs:
                    config["module_id"] = module.id
                    
                    existing = endpoint_model.search([
                        ("path", "=", config["path"]),
                        ("method", "=", config["method"]),
                    ], limit=1)
                    
                    if existing:
                        existing.write({
                            "name": config["name"],
                            "description": config.get("description"),
                            "parameters": config.get("parameters"),
                            "response_format": config.get("response_format"),
                            "required_permissions": config.get("required_permissions"),
                        })
                        endpoints_updated += 1
                    else:
                        endpoint_model.create(config)
                        endpoints_created += 1
            except Exception as e:
                _logger.warning(
                    "api_scanner: error processing model %s: %s", model.model, e
                )

        return {
            'created': endpoints_created,
            'updated': endpoints_updated,
        }
