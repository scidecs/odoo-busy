# -*- coding: utf-8 -*-
import json

from odoo.tests import HttpCase, tagged

from .test_inbound import PARTY_XML


@tagged("post_install", "-at_install", "busy")
class TestBusyAgentHttp(HttpCase):
    """The cloud Odoo / on-premise agent boundary over real HTTP."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["busy.instance"].search([("company_id", "=", cls.env.company.id)]).write({"active": False})
        cls.token = "busy-http-token-abcdefghijklmnop"
        cls.instance = cls.env["busy.instance"].create({
            "name": "Busy HTTP test", "company_id": cls.env.company.id, "agent_token": cls.token,
            "dir_party": "both", "dir_item": "both", "dir_ledger": "none",
            "dir_sale": "none", "dir_purchase": "none", "probe_requested": True,
        })

    def _post(self, path, params=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Busy-Token"] = token
        response = self.url_open(path, data=json.dumps({"params": params or {}}), headers=headers)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertNotIn("error", payload, payload)
        return payload["result"]

    def test_unauthorized(self):
        self.assertEqual(self._post("/busy/agent/heartbeat"), {"error": "unauthorized"})
        self.assertEqual(self._post("/busy/agent/pull", token="wrong-token-wrong-token-wrong"),
                         {"error": "unauthorized"})

    def test_roundtrip(self):
        beat = self._post("/busy/agent/heartbeat", {"busy_company": "Comp0003", "agent_version": "1.0.0"},
                          token=self.token)
        self.assertTrue(beat["ok"])
        self.assertEqual(beat["scan"]["master_types"], [2, 6])
        self.assertFalse(beat["scan"]["vouchers"])
        self.assertTrue(beat["probe"]["requested"])
        self.assertEqual(beat["rescan"], 0)
        self.instance.action_rescan()
        self.assertEqual(self._post("/busy/agent/heartbeat", token=self.token)["rescan"], 1)
        self.instance.invalidate_recordset()
        self.assertEqual(self.instance.busy_company, "Comp0003")
        self.assertEqual(self.instance.state, "online")

        partner = self.env["res.partner"].create({"name": "HTTP Party", "customer_rank": 1})
        product = self.env["product.product"].create({"name": "HTTP Item"})
        pulled = self._post("/busy/agent/pull", {"limit": 10}, token=self.token)["items"]
        by_entity = {i["entity"]: i for i in pulled}
        self.assertEqual(by_entity["party"]["operation"], "add")
        self.assertEqual(by_entity["party"]["kind"], "master")
        self.assertIn("<Name>HTTP Party</Name>", by_entity["party"]["payload"])
        # Leased work is not handed out twice.
        self.assertEqual(self._post("/busy/agent/pull", token=self.token)["items"], [])

        # A change while the add is with the agent waits for the acknowledgement.
        partner.write({"city": "Hassan"})
        self.assertEqual(self._post("/busy/agent/pull", token=self.token)["items"], [])

        result = self._post("/busy/agent/ack", {"results": [
            {"id": by_entity["party"]["id"], "ok": True, "busy_code": 4101,
             "xml": "<Account><Name>HTTP Party</Name></Account>"},
            {"id": by_entity["item"]["id"], "ok": False, "error": "Unit 'Units' not found in Busy"},
        ]}, token=self.token)
        self.assertEqual(result["done"], 1)
        mapping = self.env["busy.mapping"].search([
            ("instance_id", "=", self.instance.id), ("entity", "=", "party"),
            ("odoo_res_id", "=", partner.id)])
        self.assertEqual(mapping.busy_code, "4101")
        failed = self.env["busy.sync.queue"].browse(by_entity["item"]["id"])
        self.assertEqual((failed.state, failed.attempts), ("failed", 1))
        self.assertIn("Unit", failed.error)

        # The queued change now goes as a modify, and the failed item is retried.
        pulled = self._post("/busy/agent/pull", token=self.token)["items"]
        by_entity = {i["entity"]: i for i in pulled}
        self.assertEqual((by_entity["party"]["operation"], by_entity["party"]["busy_code"]), ("modify", "4101"))
        self.assertIn("item", by_entity)
        self.assertTrue(product)

        pushed = self._post("/busy/agent/push", {"records": [
            {"kind": "master", "busy_type": 2, "busy_code": "4200", "xml": PARTY_XML}]}, token=self.token)
        self.assertEqual((pushed["received"], pushed["processed"]), (1, 1))
        self.assertTrue(self.env["res.partner"].search([("name", "=", "Hubli Hardware")]))

        self._post("/busy/agent/probe", {"samples": {"party": PARTY_XML, "sale": "<Sale/>"}}, token=self.token)
        self.instance.invalidate_recordset()
        self.assertFalse(self.instance.probe_requested)
        self.assertEqual(self.instance.probe_party_xml, PARTY_XML)
