# -*- coding: utf-8 -*-
import json
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models.scidecs_usage import APP, MODULE, classify_url, version_tuple


@tagged("post_install", "-at_install")
class TestScidecsUsage(TransactionCase):

    def setUp(self):
        super().setUp()
        self.usage = self.env["busy.usage"].with_context(scidecs_usage_test=True)

    def test_classify_url(self):
        self.assertEqual(classify_url("http://localhost:8069"), "localhost")
        self.assertEqual(classify_url("http://127.0.0.1:8069"), "localhost")
        self.assertEqual(classify_url("http://192.168.1.20:8069"), "private-network")
        self.assertEqual(classify_url("https://acme.odoo.com"), "odoo.com")
        self.assertEqual(classify_url("https://acme-main-123.dev.odoo.sh"), "odoo.sh")
        self.assertEqual(classify_url("https://erp.acme.in"), "custom-domain")
        self.assertEqual(version_tuple("19.0.1.2.3"), (1, 2, 3))

    def test_payload(self):
        payload = self.usage._payload("install")
        self.assertEqual(payload["app"], APP)
        self.assertEqual(len(payload["install_id"]), 64)
        self.assertIsInstance(payload["stats"], dict)
        self.assertIn(self.env.company.name, payload["company_names"])
        text = json.dumps(payload)
        for secret in ("api_key", "password", "token"):
            self.assertNotIn(secret, text)

    def test_report_and_notice(self):
        answer = {"ok": True, "latest": "9.9.9", "latest_note": "Newer", "download_url":
                  "https://apps.odoo.com/apps/modules/{serie}/" + MODULE,
                  "advisories": [{"id": "X-1", "severity": "critical", "title": "Bug", "fixed_in": "9.9.9"}]}
        with patch.object(type(self.usage), "_post", return_value=answer) as post:
            self.assertTrue(self.usage._report(force="install"))
        self.assertEqual(post.call_args[0][0]["event"], "install")
        self.assertIsNone(self.usage._due_event())
        notice = self.usage._notice_html()
        self.assertIn("Bug", notice)
        self.assertIn("alert-danger", notice)

    def test_off_switch(self):
        self.usage._set("usage_reporting", "off")
        with patch.object(type(self.usage), "_post") as post:
            self.assertIsNone(self.usage._report(force="heartbeat"))
        post.assert_not_called()
        self.assertFalse(self.usage._notice_html())

    def test_settings_screen(self):
        Settings = self.env["busy.usage.settings"]
        with self.assertRaises(UserError):
            Settings.create({"contact_email": "not-an-email"}).action_save()
        Settings.create({"contact_name": "R", "contact_email": "R@Example.in",
                         "contact_phone": "+91 98765 43210"}).action_save()
        self.assertEqual(self.usage._contact()["email"], "r@example.in")
        self.assertEqual(self.usage._due_event(), "install")
        self.assertTrue(self.env.ref(MODULE + ".cron_scidecs_usage"))
        self.assertTrue(self.env.ref(MODULE + ".menu_scidecs_usage_settings"))
