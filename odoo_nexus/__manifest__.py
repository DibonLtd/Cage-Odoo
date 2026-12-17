{
    "name": "Odoo Nexus",
    "version": "20.0.0.2.1",
    "summary": "Odoo Nexus - REST API Management for Odoo",
    "description": """
        Odoo Nexus is the core REST API management module for Odoo.

        Part of the Nexus suite of modules:
        • Odoo Nexus (this module) - REST API gateway and documentation
        • Odoo Nexus Module Builder - AI-powered custom endpoint scaffolding
        • Nexa AI Assistant - Global agentic AI assistant for Odoo

        Features:
        • API User Management: Create API users and generate secure API keys
        • Endpoint Discovery: Scan installed modules to discover and register API endpoints
        • Bearer Token Authentication: Secure API access using API keys as bearer tokens
        • Automatic CRUD Operations: Built-in support for standard Odoo model operations
        • Request Logging: Track API usage and monitor performance
        • Interactive API Documentation: Browse, explore, and try endpoints in-browser
        • OpenAPI Export: Download full OpenAPI 3.0 specification

        API Endpoints:
        - GET  /api/v1/endpoints   - List all available endpoints
        - GET  /api/v1/{path}      - Read records (with optional filters)
        - POST /api/v1/{path}      - Create new records
        - PUT  /api/v1/{path}      - Update existing records
        - DELETE /api/v1/{path}    - Delete records
        - POST /api/v1/scan        - Trigger module scan to discover endpoints
        - GET  /api/v1/health      - Health check endpoint

        Authentication:
        Use the API key in the Authorization header as a bearer token:
        Authorization: Bearer odoo_xxxxxxxxxxxxxxxxxxxx
    """,
    "author": "Infinicore Innovations",
    "category": "Tools",
    "license": "LGPL-3",
    "website": "",
    "depends": ["base", "mail", "web"],
    "data": [
        "security/groups.xml",
        "data/ai_provider_data.xml",
        "data/cron_data.xml",
        "data/default_settings.xml",
        "views/menu_root.xml",
        "views/ai_provider_views.xml",
        "views/api_user_views.xml",
        "views/api_endpoint_views.xml",
        "views/dashboard_views.xml",
        "views/sandbox_views.xml",
        "views/chat_session_views.xml",
        "views/settings_views.xml",
        'security/ir.access.csv',
    ],
    "assets": {
        "web.assets_backend": [
            "odoo_nexus/static/src/css/api_sandbox.css",
        ],
    },
    "images": [
        "static/description/Nexus-Logo.png"
    ],
    "post_init_hook": "post_init_hook",
    "post_migrate_hook": "post_migrate_hook",
    "installable": True,
    "application": True,
}