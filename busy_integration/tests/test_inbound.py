# -*- coding: utf-8 -*-
from odoo.tests import tagged

from ..services.sync_engine import SyncEngine
from .common import BusyCommon

PARTY_XML = ("<Account><Name>Hubli Hardware</Name><ParentGroup>Sundry Debtors</ParentGroup>"
             "<Address1>Station Road</Address1><StateName>Karnataka</StateName>"
             "<Mobile>9800000001</Mobile></Account>")
VENDOR_XML = "<Account><Name>Belgaum Bolts</Name><ParentGroup>Sundry Creditors</ParentGroup></Account>"
LEDGER_XML = "<Account><Name>Freight Inward</Name><ParentGroup>Expenses (Direct/Mfg.)</ParentGroup></Account>"
ITEM_XML = ("<Item><Name>Hex Bolt M8</Name><Alias>HB8</Alias><MainUnit>Units</MainUnit>"
            "<SalePrice>12.5</SalePrice></Item>")
SALE_XML = ("<Sale><VchSeriesName>Main</VchSeriesName><Date>10-12-2026</Date><VchType>9</VchType>"
            "<VchNo>S-101</VchNo><STPTName>L/GST-ItemWise</STPTName><MasterName1>Hubli Hardware"
            "</MasterName1><MasterName2>Main Store</MasterName2><ItemEntries><ItemDetail><SrNo>1</SrNo>"
            "<ItemName>Hex Bolt M8</ItemName><Qty>100</Qty><Price>12.5</Price><Amt>1250</Amt>"
            "<STPercent>18</STPercent><STAmount>225</STAmount></ItemDetail></ItemEntries></Sale>")


@tagged("post_install", "-at_install", "busy")
class TestBusyInbound(BusyCommon):

    def push(self, *records):
        return SyncEngine(self.env, self.instance).process(list(records))

    def test_masters_and_echo(self):
        stats = self.push(
            {"kind": "master", "busy_type": 2, "busy_code": "501", "xml": PARTY_XML},
            {"kind": "master", "busy_type": 2, "busy_code": "502", "xml": VENDOR_XML},
            {"kind": "master", "busy_type": 2, "busy_code": "503", "xml": LEDGER_XML},
            {"kind": "master", "busy_type": 6, "busy_code": "601", "xml": ITEM_XML},
        )
        self.assertEqual(stats, {"processed": 4, "skipped": 0, "errors": 0})
        customer = self.Mapping.for_busy(self.instance, "party", "501").record()
        self.assertEqual(customer.name, "Hubli Hardware")
        self.assertEqual(customer.state_id, self.ka)
        self.assertGreater(customer.customer_rank, 0)
        vendor = self.Mapping.for_busy(self.instance, "party", "502").record()
        self.assertGreater(vendor.supplier_rank, 0)
        ledger = self.Mapping.for_busy(self.instance, "ledger", "503").record()
        self.assertEqual(ledger.account_type, "expense_direct_cost")
        product = self.Mapping.for_busy(self.instance, "item", "601").record()
        self.assertEqual((product.default_code, product.list_price), ("HB8", 12.5))
        # Nothing bounced back to Busy.
        self.assertFalse(self.queued("party", customer))
        self.assertFalse(self.queued("item", product))
        # Same XML again: echo, skipped.
        stats = self.push({"kind": "master", "busy_type": 2, "busy_code": "501", "xml": PARTY_XML})
        self.assertEqual(stats["skipped"], 1)
        # Changed in Busy: applied to the same partner.
        stats = self.push({"kind": "master", "busy_type": 2, "busy_code": "501",
                           "xml": PARTY_XML.replace("Station Road", "Club Road")})
        self.assertEqual(stats["processed"], 1)
        self.assertEqual(customer.street, "Club Road")

    def test_first_sighting_of_odoo_record_is_echo(self):
        partner = self.env["res.partner"].create({"name": "Odoo Born", "customer_rank": 1})
        self.ack(self.queued("party", partner), busy_code="777")
        xml = "<Account><Name>Odoo Born</Name><ParentGroup>Sundry Debtors</ParentGroup><Mobile>1</Mobile></Account>"
        stats = self.push({"kind": "master", "busy_type": 2, "busy_code": "777", "xml": xml})
        self.assertEqual(stats["skipped"], 1)
        self.assertFalse(partner.phone)
        mapping = self.Mapping.for_busy(self.instance, "party", "777")
        self.assertTrue(mapping.inbound_hash)

    def test_sale_voucher_creates_draft_invoice(self):
        stats = self.push(
            {"kind": "master", "busy_type": 2, "busy_code": "501", "xml": PARTY_XML},
            {"kind": "voucher", "busy_type": 9, "busy_code": "9001", "xml": SALE_XML},
        )
        self.assertEqual(stats["errors"], 0, self.env["busy.sync.log"].search([]).mapped("message"))
        move = self.Mapping.for_busy(self.instance, "sale", "9001").record()
        self.assertEqual(move.move_type, "out_invoice")
        self.assertEqual(move.state, "draft")
        self.assertEqual(move.ref, "S-101")
        self.assertEqual(move.partner_id.name, "Hubli Hardware")
        self.assertEqual(move.invoice_line_ids.tax_ids, self.gst18_sale)
        self.assertAlmostEqual(move.amount_untaxed, 1250.0)
        self.assertAlmostEqual(move.amount_tax, 225.0)
        # Changed in Busy while still a draft in Odoo: lines rewritten.
        stats = self.push({"kind": "voucher", "busy_type": 9, "busy_code": "9001",
                           "xml": SALE_XML.replace("<Qty>100</Qty>", "<Qty>80</Qty>")
                                          .replace("<Amt>1250</Amt>", "<Amt>1000</Amt>")})
        self.assertEqual(stats["processed"], 1)
        self.assertAlmostEqual(move.amount_untaxed, 1000.0)
        # Posted in Odoo: a later Busy change is only logged.
        move.action_post()
        self.assertFalse(self.queued("sale", move), "posting it unchanged sends nothing back to Busy")
        stats = self.push({"kind": "voucher", "busy_type": 9, "busy_code": "9001",
                           "xml": SALE_XML.replace("<Qty>100</Qty>", "<Qty>1</Qty>")})
        self.assertEqual(stats["skipped"], 1)
        self.assertAlmostEqual(move.amount_untaxed, 1000.0)
        self.assertTrue(self.env["busy.sync.log"].search([
            ("instance_id", "=", self.instance.id), ("level", "=", "warning"),
            ("busy_ref", "=", "9001")]))

    def test_interstate_voucher_picks_igst_and_creates_missing_masters(self):
        xml = SALE_XML.replace("L/GST-ItemWise", "I/GST-ItemWise").replace(
            "Hubli Hardware", "New Delhi Buyer").replace("Hex Bolt M8", "Washer 10mm")
        stats = self.push({"kind": "voucher", "busy_type": 9, "busy_code": "9002", "xml": xml})
        self.assertEqual(stats["processed"], 1)
        move = self.Mapping.for_busy(self.instance, "sale", "9002").record()
        self.assertEqual(move.invoice_line_ids.tax_ids, self.igst18_sale)
        self.assertEqual(move.partner_id.name, "New Delhi Buyer")
        self.assertEqual(move.invoice_line_ids.product_id.name, "Washer 10mm")

    def test_bad_records_are_logged_not_fatal(self):
        stats = self.push(
            {"kind": "voucher", "busy_type": 9, "busy_code": "1", "xml": "<Sale><broken>"},
            {"kind": "voucher", "busy_type": 9, "busy_code": "2",
             "xml": SALE_XML.replace("<STPercent>18</STPercent>", "<STPercent>7</STPercent>")},
            {"kind": "master", "busy_type": 6, "busy_code": "601", "xml": ITEM_XML},
        )
        self.assertEqual(stats, {"processed": 1, "skipped": 0, "errors": 2})
        messages = " ".join(self.env["busy.sync.log"].search(
            [("instance_id", "=", self.instance.id)]).mapped("message"))
        self.assertIn("No sale tax of 7%", messages)

    def test_direction_and_date_filters(self):
        self.instance.dir_sale = "odoo_to_busy"
        stats = self.push({"kind": "voucher", "busy_type": 9, "busy_code": "9003", "xml": SALE_XML})
        self.assertEqual(stats["skipped"], 1)
        self.instance.write({"dir_sale": "both", "scan_from": "2027-04-01"})
        stats = self.push({"kind": "voucher", "busy_type": 9, "busy_code": "9003", "xml": SALE_XML})
        self.assertEqual(stats["skipped"], 1)
        self.assertFalse(self.Mapping.for_busy(self.instance, "sale", "9003"))
