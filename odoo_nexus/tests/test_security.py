import json

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "odoo_nexus")
class TestNexusSecurity(TransactionCase):
    """Endpoint code runs as the superuser and API keys unlock it, so both stay with administrators."""

    def setUp(self):
        super().setUp()
        self.employee = new_test_user(self.env, login="nexus.employee", groups="base.group_user")
        self.endpoint = self.env["api.endpoint"].create(
            {"name": "Security test", "path": "/security/test", "method": "GET"}
        )

    def test_employees_cannot_read_or_write_endpoint_code(self):
        endpoint = self.endpoint.with_user(self.employee)
        with self.assertRaises(AccessError):
            endpoint.read(["custom_code"])
        with self.assertRaises(AccessError):
            endpoint.write({"custom_code": "def execute(env, data, record_id=None):\n    return {}"})
        with self.assertRaises(AccessError):
            self.env["api.endpoint"].with_user(self.employee).create(
                {"name": "Mine", "path": "/mine", "method": "GET"}
            )

    def test_employees_cannot_see_or_create_api_keys(self):
        api_user = self.env["api.user"].create({"name": "Integration"})
        self.assertTrue(api_user.api_key)
        with self.assertRaises(AccessError):
            api_user.with_user(self.employee).read(["api_key"])
        with self.assertRaises(AccessError):
            self.env["api.user"].with_user(self.employee).create({"name": "Mine"})
        with self.assertRaises(AccessError):
            self.env["api.sandbox"].with_user(self.employee).get_request_config(self.endpoint.id, api_user.id)
        admin = self.env.ref("base.user_admin")
        self.assertEqual(
            self.env["api.sandbox"].with_user(admin).get_request_config(self.endpoint.id, api_user.id),
            {"bearer_token": api_user.api_key},
        )

    def test_ai_provider_keys_are_admin_only(self):
        provider = self.env["ai.provider"].create({"name": "Test", "code": "test", "api_key": "sk-secret"})
        with self.assertRaises(AccessError):
            provider.with_user(self.employee).read(["api_key"])

    def test_path_cannot_carry_code(self):
        for path in ('/x"""\nimport os', "/a'b", "no-leading-slash", "/with space"):
            with self.subTest(path=path), self.assertRaises(ValidationError):
                self.endpoint.path = path
        self.endpoint.path = "/sale/order/<int:id>"

    def test_generated_code_keeps_the_endpoint_name_in_a_comment(self):
        self.endpoint.name = "Orders\nimport os"
        self.endpoint.action_generate_code()
        self.assertNotIn("\nimport os", self.endpoint.custom_code)
        self.assertIn("# Custom code for Orders import os", self.endpoint.custom_code)


@tagged("post_install", "-at_install", "odoo_nexus")
class TestNexusAdminRoutes(HttpCase):
    def setUp(self):
        super().setUp()
        new_test_user(self.env, login="nexus.employee", groups="base.group_user")
        new_test_user(self.env, login="nexus.portal", groups="base.group_portal")

    def test_code_routes_refuse_everyone_but_administrators(self):
        for login in ("nexus.employee", "nexus.portal"):
            self.authenticate(login, login)
            for path in ("/api/custom-code.py", "/api/bulk-generate/preview"):
                with self.subTest(login=login, path=path):
                    self.assertEqual(self.url_open(path).status_code, 403)
            with self.subTest(login=login, path="/api/v1/generate"):
                response = self.url_open(
                    "/api/v1/generate",
                    data=json.dumps({"model": "res.partner", "path": "/partners"}),
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(response.status_code, 403)

    def test_generate_only_accepts_json(self):
        """A page on another site can post a form or plain text without a preflight, but not JSON."""
        self.authenticate("admin", "admin")
        response = self.url_open(
            "/api/v1/generate",
            data=json.dumps({"model": "res.partner", "path": "/partners"}),
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(response.status_code, 415)
