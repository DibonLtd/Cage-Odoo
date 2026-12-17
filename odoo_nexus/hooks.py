# -*- coding: utf-8 -*-
"""
odoo_nexus / hooks.py
─────────────────────────────────────────────────────────────────
Post-install / post-migrate hooks for the Odoo Nexus module.

After every install or upgrade we re-run scan_all_modules() so that
any new endpoints defined in api_scanner.py (e.g. fweza/user/info)
are immediately created or updated in the api.endpoint table without
requiring a manual click in the Nexus admin panel.
"""

import logging

_logger = logging.getLogger(__name__)


def _run_scan(env):
    """Run the Nexus endpoint scanner and log the result."""
    try:
        scanner = env["api.scanner"].sudo()
        count = scanner.scan_all_modules()
        _logger.info(
            "Odoo Nexus post-migrate scan complete — %s endpoint(s) created/updated.",
            count,
        )
    except Exception as exc:  # pragma: no cover
        # A scan failure must never abort the migration.
        _logger.warning("Odoo Nexus post-migrate scan failed (non-fatal): %s", exc)


def post_init_hook(env):
    """Runs once after the module is installed for the first time."""
    _run_scan(env)


def post_migrate_hook(env):
    """Runs after every upgrade (including the first install via -u)."""
    _run_scan(env)
