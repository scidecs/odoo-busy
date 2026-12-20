# -*- coding: utf-8 -*-
from odoo.tests import tagged

from ..services import busy_xml
from .common import BusyCommon


@tagged("post_install", "-at_install", "busy")
class TestBusyOutbound(BusyCommon):

    def _invoice(self, partner, taxes, move_type="out_invoice", price=1000.0, qty=2):
        return self.env["account.move"].create({
            "move_type": move_type,
            "partner_id": partner.id,
            "invoice_date": "2026-12-01",
            "ref": "BILL-9" if move_type == "in_invoice" else False,
            "company_id": self.company.id,
            "invoice_line_ids": [(0, 0, {
                "product_id": self.product_a.id, "quantity": qty, "price_unit": price,
                "tax_ids": [(6, 0, taxes.ids)]})],
        })

    def test_party_queued_once_and_modify_after_ack(self):
        partner = self.env["res.partner"].create({
            "name": "Kaveri Agencies", "customer_rank": 1, "vat": "29AAAPL1234C1ZV",
            "street": "4 Market Rd", "city": "Mysuru", "zip": "570001", "state_id": self.ka.id,
            "country_id": self.env.ref("base.in").id, "email": "kaveri@example.com"})
        item = self.queued("party", partner)
        self.assertEqual(len(item), 1)
        self.assertEqual(item.operation, "add")
        self.assertEqual(item.busy_type, 2)
        data = busy_xml.parse_master(item.payload)
        self.assertEqual(data["name"], "Kaveri Agencies")
        self.assertEqual(data["parent_group"], "Sundry Debtors")
        self.assertEqual(data["gstin"], "29AAAPL1234C1ZV")
        self.assertEqual(data["state"], self.ka.name)

        # A second unsent change replaces the pending payload.
        partner.city = "Mandya"
        self.assertEqual(len(self.queued("party", partner)), 1)
        self.assertIn("Mandya", self.queued("party", partner).payload)

        self.ack(self.queued("party", partner), busy_code="1201")
        # Unrelated write: no new delivery.
        partner.write({"comment": "VIP"})
        self.assertFalse(self.queued("party", partner))
        # Same content again: skipped as identical.
        partner.write({"city": "Mandya"})
        self.assertFalse(self.queued("party", partner))
        # A real change after Busy holds it: modify with Busy's code.
        partner.write({"street": "5 Market Rd"})
        item = self.queued("party", partner)
        self.assertEqual((item.operation, item.busy_code), ("modify", "1201"))

    def test_contact_without_rank_not_sent(self):
        partner = self.env["res.partner"].create({"name": "Walk-in visitor"})
        self.assertFalse(self.queued("party", partner))

    def test_vendor_goes_to_creditors(self):
        partner = self.env["res.partner"].create({"name": "Deccan Steel", "supplier_rank": 1})
        data = busy_xml.parse_master(self.queued("party", partner).payload)
        self.assertEqual(data["parent_group"], "Sundry Creditors")

    def test_item_queued(self):
        product = self.env["product.product"].create({
            "name": "Copper Wire", "default_code": "CW-1", "list_price": 250.0})
        item = self.queued("item", product)
        self.assertEqual(item.busy_type, 6)
        data = busy_xml.parse_master(item.payload)
        self.assertEqual((data["name"], data["alias"]), ("[CW-1] Copper Wire", "CW-1"))
        self.assertEqual(data["sale_price"], 250.0)

    def test_sale_invoice_local_gst(self):
        partner = self.env["res.partner"].create({
            "name": "Local Buyer", "state_id": self.ka.id, "country_id": self.env.ref("base.in").id})
        move = self._invoice(partner, self.gst18_sale)
        move.action_post()
        voucher = self.queued("sale", move)
        self.assertEqual(len(voucher), 1)
        self.assertEqual(voucher.priority, 20)
        self.assertTrue(self.queued("party", partner), "the party travels before the voucher")
        self.assertTrue(self.queued("item", self.product_a), "the item travels before the voucher")
        data = busy_xml.parse_voucher(voucher.payload)
        self.assertEqual(data["vch_type"], 9)
        self.assertEqual(data["vch_no"], move.name)
        self.assertEqual(data["stpt_name"], "L/GST-ItemWise")
        self.assertEqual(data["party"], "Local Buyer")
        line = data["items"][0]
        self.assertEqual((line["qty"], line["price"], line["amount"]), (2, 1000, 2000))
        self.assertEqual((line["tax_percent"], line["tax_amount"]), (18, 360))

    def test_sale_invoice_interstate_and_cancel(self):
        partner = self.env["res.partner"].create({
            "name": "Pune Buyer", "state_id": self.mh.id, "country_id": self.env.ref("base.in").id})
        move = self._invoice(partner, self.igst18_sale)
        move.action_post()
        voucher = self.queued("sale", move)
        self.assertEqual(busy_xml.parse_voucher(voucher.payload)["stpt_name"], "I/GST-ItemWise")
        self.ack(voucher, busy_code="88", vch_no="S-0042")
        # Re-posting after reset keeps Busy's own voucher number.
        move.button_draft()
        delete = self.queued("sale", move)
        self.assertEqual((delete.operation, delete.busy_code), ("delete", "88"))
        self.ack(delete, busy_code="88")
        self.assertFalse(self.Mapping.for_record(self.instance, "sale", move))
        move.action_post()
        again = self.queued("sale", move)
        self.assertEqual(again.operation, "add")

    def test_draft_never_sent_leaves_nothing(self):
        partner = self.env["res.partner"].create({"name": "Short Lived", "customer_rank": 1})
        move = self._invoice(partner, self.gst18_sale)
        move.action_post()
        self.assertTrue(self.queued("sale", move))
        move.button_draft()
        self.assertFalse(self.queued("sale", move, state=("pending", "failed", "sent")))
        self.assertFalse(self.Mapping.for_record(self.instance, "sale", move))

    def test_purchase_bill(self):
        vendor = self.env["res.partner"].create({
            "name": "Mysore Mills", "supplier_rank": 1, "state_id": self.ka.id,
            "country_id": self.env.ref("base.in").id})
        move = self._invoice(vendor, self.gst18_purchase, move_type="in_invoice")
        move.action_post()
        data = busy_xml.parse_voucher(self.queued("purchase", move).payload)
        self.assertEqual(data["root"], "Purchase")
        self.assertEqual(data["vch_type"], 2)
        self.assertEqual(data["vch_no"], "BILL-9")

    def test_direction_off_sends_nothing(self):
        self.instance.write({"dir_sale": "busy_to_odoo", "dir_party": "busy_to_odoo"})
        partner = self.env["res.partner"].create({"name": "Quiet Co", "customer_rank": 1})
        self.assertFalse(self.queued("party", partner))
        move = self._invoice(partner, self.gst18_sale)
        move.action_post()
        self.assertFalse(self.queued("sale", move))

    def test_line_without_product(self):
        partner = self.env["res.partner"].create({"name": "Service Client", "customer_rank": 1})
        move = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": partner.id, "invoice_date": "2026-12-01",
            "invoice_line_ids": [(0, 0, {"name": "Consulting", "quantity": 1, "price_unit": 500,
                                         "tax_ids": [(6, 0, self.gst18_sale.ids)]})]})
        move.action_post()  # never blocked by the connector
        self.assertFalse(self.queued("sale", move))
        log = self.env["busy.sync.log"].search([("instance_id", "=", self.instance.id),
                                                ("level", "=", "error")], limit=1)
        self.assertIn("no product", log.message)
        self.instance.service_item = "Services"
        move.button_draft()
        move.action_post()
        data = busy_xml.parse_voucher(self.queued("sale", move).payload)
        self.assertEqual(data["items"][0]["item"], "Services")

    def test_push_masters_action(self):
        self.env["res.partner"].create({"name": "Old Customer", "customer_rank": 3})
        self.Queue.search([("instance_id", "=", self.instance.id)]).unlink()
        self.instance.action_push_masters()
        self.assertTrue(self.queued("party"))
        self.assertTrue(self.queued("item"))
