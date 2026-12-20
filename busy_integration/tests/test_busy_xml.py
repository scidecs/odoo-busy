# -*- coding: utf-8 -*-
from datetime import date

from odoo.tests import BaseCase, tagged

from ..services import busy_xml


@tagged("post_install", "-at_install", "busy")
class TestBusyXml(BaseCase):

    def test_voucher_roundtrip(self):
        xml = busy_xml.build_voucher_xml("sale", {
            "series": "Main", "date": date(2026, 12, 5), "vch_type": 9, "vch_no": "INV/2026/0001",
            "stpt_name": "L/GST-ItemWise", "party": "Sharma & Sons", "material_centre": "Main Store",
            "items": [{"item": "Steel Rod <8mm>", "unit": "Kg", "qty": 10, "price": 55.5,
                       "amount": 555, "tax_percent": 18, "tax_amount": 99.9}],
        })
        self.assertTrue(xml.startswith("<Sale>"))
        self.assertIn("<VchType>9</VchType>", xml)
        self.assertIn("<Date>05-12-2026</Date>", xml)
        self.assertIn("Sharma &amp; Sons", xml)
        self.assertIn("Steel Rod &lt;8mm&gt;", xml)
        data = busy_xml.parse_voucher(xml)
        self.assertEqual(data["party"], "Sharma & Sons")
        self.assertEqual(data["date"], date(2026, 12, 5))
        self.assertEqual(data["vch_type"], 9)
        self.assertEqual(data["material_centre"], "Main Store")
        self.assertEqual(len(data["items"]), 1)
        line = data["items"][0]
        self.assertEqual(line["item"], "Steel Rod <8mm>")
        self.assertEqual((line["qty"], line["price"], line["amount"]), (10, 55.5, 555))
        self.assertEqual((line["tax_percent"], line["tax_amount"]), (18, 99.9))

    def test_parse_busy_purchase_order_sample(self):
        """Shape used by a production Busy integration (VchType 13)."""
        xml = ("<PurchaseOrder><VchSeriesName>Main</VchSeriesName><Date>01-04-2026</Date>"
               "<VchType>13</VchType><VchNo>PO-7</VchNo><STPTName>I/GST-Exempt</STPTName>"
               "<MasterName1>Binder Co</MasterName1><MasterName2>Noida Godown</MasterName2>"
               "<ItemEntries><ItemDetail><SrNo>1</SrNo><ItemName>Book A</ItemName><UnitName>Nos"
               "</UnitName><Qty>5</Qty><Price>20</Price><Amt>100</Amt><STAmount>0</STAmount>"
               "<STPercent>0</STPercent><MC>Noida Godown</MC></ItemDetail></ItemEntries>"
               "<PendingOrders><OrderDetail><MasterName1>Book A</MasterName1><MasterName2>Binder Co"
               "</MasterName2></OrderDetail></PendingOrders></PurchaseOrder>")
        data = busy_xml.parse_voucher(xml)
        self.assertEqual(data["party"], "Binder Co")  # not the PendingOrders MasterName1
        self.assertEqual(data["vch_no"], "PO-7")
        self.assertEqual(data["stpt_name"], "I/GST-Exempt")
        self.assertEqual([i["item"] for i in data["items"]], ["Book A"])

    def test_master_tolerant_read(self):
        xml = ("<?xml version='1.0'?><ACCOUNT><NAME>Ravi Traders</NAME><ParentGrp>Sundry Debtors"
               "</ParentGrp><Address><Address1>12 MG Road</Address1><GSTIN>29ABCDE1234F1Z5</GSTIN>"
               "<State>Karnataka</State></Address></ACCOUNT>")
        data = busy_xml.parse_master(xml)
        self.assertEqual(data["name"], "Ravi Traders")
        self.assertEqual(data["parent_group"], "Sundry Debtors")
        self.assertEqual(data["address1"], "12 MG Road")
        self.assertEqual(data["gstin"], "29ABCDE1234F1Z5")
        self.assertEqual(data["state"], "Karnataka")

    def test_master_build_skips_empty_and_requires_name(self):
        xml = busy_xml.build_master_xml("item", {"name": "Widget", "unit": "Nos", "hsn": "",
                                                "sale_price": 12.5})
        self.assertEqual(xml, "<Item><Name>Widget</Name><MainUnit>Nos</MainUnit>"
                              "<SalePrice>12.5</SalePrice></Item>")
        with self.assertRaises(ValueError):
            busy_xml.build_master_xml("account", {"name": ""})

    def test_hash_ignores_whitespace_and_bad_xml_is_reported(self):
        self.assertEqual(busy_xml.content_hash("<a>\n  <b>1</b>\n</a>"),
                         busy_xml.content_hash("<a><b>1</b></a>"))
        with self.assertRaises(ValueError):
            busy_xml.parse_voucher("<Sale><Date>")
        with self.assertRaises(ValueError):
            busy_xml.build_voucher_xml("sale", {"party": "X", "vch_type": 9, "items": []})

    def test_dates(self):
        for text in ("05-12-2026", "05/12/2026", "2026-12-05", "05-Dec-2026"):
            self.assertEqual(busy_xml.parse_date(text), date(2026, 12, 5), text)
        self.assertIsNone(busy_xml.parse_date("not a date"))
