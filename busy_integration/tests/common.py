# -*- coding: utf-8 -*-
from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class BusyCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        india = cls.env.ref("base.in")
        cls.ka = cls.env["res.country.state"].search(
            [("country_id", "=", india.id), ("code", "=", "KA")], limit=1)
        cls.mh = cls.env["res.country.state"].search(
            [("country_id", "=", india.id), ("code", "=", "MH")], limit=1)
        cls.company.write({"state_id": cls.ka.id, "country_id": india.id})
        Tax = cls.env["account.tax"]
        cls.gst18_sale = Tax.create({"name": "GST 18%", "amount": 18, "amount_type": "percent",
                                     "type_tax_use": "sale", "company_id": cls.company.id})
        cls.igst18_sale = Tax.create({"name": "IGST 18%", "amount": 18, "amount_type": "percent",
                                      "type_tax_use": "sale", "company_id": cls.company.id})
        cls.gst18_purchase = Tax.create({"name": "GST 18% (P)", "amount": 18, "amount_type": "percent",
                                         "type_tax_use": "purchase", "company_id": cls.company.id})
        cls.env["busy.instance"].search([("company_id", "=", cls.company.id)]).write({"active": False})
        cls.token = "busy-test-token-0123456789abcdef"
        cls.instance = cls.env["busy.instance"].create({
            "name": "Busy test",
            "company_id": cls.company.id,
            "agent_token": cls.token,
            "dir_ledger": "busy_to_odoo",
            "dir_party": "both",
            "dir_item": "both",
            "dir_sale": "both",
            "dir_purchase": "both",
            "scan_from": "2020-04-01",
        })
        cls.Queue = cls.env["busy.sync.queue"]
        cls.Mapping = cls.env["busy.mapping"]

    def queued(self, entity, record=None, state=("pending",)):
        domain = [("instance_id", "=", self.instance.id), ("entity", "=", entity),
                  ("state", "in", list(state))]
        if record is not None:
            domain += [("odoo_model", "=", record._name), ("odoo_res_id", "=", record.id)]
        return self.Queue.search(domain)

    def ack(self, item, busy_code, xml=None, vch_no=None):
        """Simulate the agent: lease the item, then acknowledge it."""
        from odoo import fields
        item.write({"state": "sent", "sent_at": fields.Datetime.now()})
        Mapping = self.Mapping
        record = self.env[item.odoo_model].browse(item.odoo_res_id)
        if item.operation == "delete":
            Mapping.search([("instance_id", "=", self.instance.id), ("entity", "=", item.entity),
                            ("odoo_model", "=", item.odoo_model),
                            ("odoo_res_id", "=", item.odoo_res_id)]).unlink()
        else:
            from ..services import busy_xml
            Mapping.bind(self.instance, item.entity, record, busy_code=busy_code,
                         content_hash=item.payload_hash, last_origin="odoo",
                         busy_vch_no=vch_no or False,
                         inbound_hash=busy_xml.content_hash(xml) if xml else False)
        item.write({"state": "done"})
