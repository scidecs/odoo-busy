# -*- coding: utf-8 -*-
"""Agent tests with a fake Busy and a fake Odoo (runs anywhere: python3 -m unittest)."""
import os
import tempfile
import unittest

import busy_agent


class FakeBusy:
    company = "Comp0001"

    def __init__(self):
        self.masters = {"11": {"Code": 11, "MasterType": 2, "Name": "Ravi"},
                        "12": {"Code": 12, "MasterType": 6, "Name": "Bolt"}}
        self.vouchers = {"901": {"VchCode": 901, "VchType": 9, "Date": "2026-12-01", "VchAmtBaseCur": 100}}
        self.next_code = 100
        self.calls = []
        self.queries = []

    def add_master(self, master_type, xml, name):
        if "<Name>Bad</Name>" in xml:
            raise busy_agent.BusyError("Group 'Nowhere' not found")
        self.next_code += 1
        self.masters[str(self.next_code)] = {"Code": self.next_code, "MasterType": master_type, "Name": name}
        self.calls.append(("add_master", master_type, name))
        return str(self.next_code), ""

    def modify_master(self, code, xml):
        self.calls.append(("modify_master", code))
        return str(code), ""

    def master_xml(self, code):
        from xml.sax.saxutils import escape
        return "<Account><Name>%s</Name></Account>" % escape(self.masters[str(code)]["Name"])

    def add_voucher(self, vch_type, xml):
        self.next_code += 1
        self.vouchers[str(self.next_code)] = {"VchCode": self.next_code, "VchType": vch_type}
        self.calls.append(("add_voucher", vch_type))
        return str(self.next_code), ""

    def modify_voucher(self, vch_type, code, xml):
        self.calls.append(("modify_voucher", vch_type, code))
        return str(code), ""

    def delete_voucher(self, code):
        self.vouchers.pop(str(code), None)
        self.calls.append(("delete_voucher", code))
        return str(code), ""

    def voucher_xml(self, code):
        return "<Sale><VchType>9</VchType><VchNo>S-%s</VchNo></Sale>" % code

    def voucher_no(self, code):
        return "S-%s" % code

    def query(self, sql):
        self.queries.append(sql)
        if "FROM Master1" in sql:
            rows = sorted(self.masters.values(), key=lambda r: r["Code"])
            return rows[-1:] if "TOP 1" in sql else rows
        if "FROM Tran1" in sql:
            rows = sorted(self.vouchers.values(), key=lambda r: r["VchCode"])
            return rows[-1:] if "TOP 1" in sql else rows
        return []

    def date_literal(self, iso):
        return "#%s#" % iso


class FakeOdoo:
    def __init__(self, items=None, probe=False, rescan=0):
        self.items = list(items or [])
        self.probe = probe
        self.rescan = rescan
        self.acks, self.pushes, self.probes = [], [], []

    def call(self, path, **params):
        if path == "/busy/agent/heartbeat":
            return {"ok": True, "poll_interval": 30, "rescan": self.rescan,
                    "scan": {"masters": True, "master_types": [2, 6], "vouchers": True,
                             "vch_types": [9, 2], "since": "2026-04-01"},
                    "probe": {"requested": self.probe}}
        if path == "/busy/agent/pull":
            items, self.items = self.items, []
            return {"items": items}
        if path == "/busy/agent/ack":
            self.acks.extend(params["results"])
            return {"ok": True}
        if path == "/busy/agent/push":
            self.pushes.append(params["records"])
            return {"ok": True, "processed": len(params["records"])}
        if path == "/busy/agent/probe":
            self.probes.append(params["samples"])
            self.probe = False
            return {"ok": True}
        raise AssertionError(path)


class TestAgent(unittest.TestCase):

    def setUp(self):
        fd, self.state_file = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.unlink(self.state_file)
        self.busy = FakeBusy()

    def tearDown(self):
        for path in (self.state_file, self.state_file + ".tmp"):
            if os.path.exists(path):
                os.unlink(path)

    def test_deliver_and_ack(self):
        odoo = FakeOdoo(items=[
            {"id": 1, "kind": "master", "operation": "add", "busy_type": 2, "busy_code": False,
             "payload": "<Account><Name>Sharma &amp; Sons</Name></Account>"},
            {"id": 2, "kind": "master", "operation": "add", "busy_type": 2, "busy_code": False,
             "payload": "<Account><Name>Bad</Name></Account>"},
            {"id": 3, "kind": "voucher", "operation": "add", "busy_type": 9, "busy_code": False,
             "payload": "<Sale/>"},
            {"id": 4, "kind": "voucher", "operation": "modify", "busy_type": 9, "busy_code": "901",
             "payload": "<Sale/>"},
            {"id": 5, "kind": "voucher", "operation": "delete", "busy_type": 9, "busy_code": "901",
             "payload": ""},
        ])
        agent = busy_agent.Agent(odoo, self.busy, self.state_file)
        self.assertEqual(agent.cycle(), 30)
        acks = {a["id"]: a for a in odoo.acks}
        self.assertTrue(acks[1]["ok"])
        self.assertEqual(acks[1]["busy_code"], "101")
        self.assertIn("Sharma &amp; Sons", acks[1]["xml"])
        self.assertIn(("add_master", 2, "Sharma & Sons"), self.busy.calls)
        self.assertFalse(acks[2]["ok"])
        self.assertIn("Group 'Nowhere'", acks[2]["error"])
        self.assertEqual((acks[3]["busy_code"], acks[3]["vch_no"]), ("102", "S-102"))
        self.assertIn(("modify_voucher", 9, "901"), self.busy.calls)
        self.assertTrue(acks[5]["ok"])
        self.assertNotIn("901", self.busy.vouchers)

    def test_scan_sends_only_changes_and_survives_restart(self):
        odoo = FakeOdoo()
        busy_agent.Agent(odoo, self.busy, self.state_file).cycle()
        sent = [r for batch in odoo.pushes for r in batch]
        self.assertEqual({(r["kind"], r["busy_code"]) for r in sent},
                         {("master", "11"), ("master", "12"), ("voucher", "901")})
        self.assertTrue(any("[Date] >= #2026-04-01#" in q for q in self.busy.queries))
        # A new agent process reads the saved state: nothing is sent again.
        odoo2 = FakeOdoo()
        busy_agent.Agent(odoo2, self.busy, self.state_file).cycle()
        self.assertEqual(odoo2.pushes, [])
        # A change in Busy is picked up.
        self.busy.vouchers["901"]["VchAmtBaseCur"] = 250
        busy_agent.Agent(odoo2, self.busy, self.state_file).cycle()
        self.assertEqual([r["busy_code"] for r in odoo2.pushes[0]], ["901"])
        # Odoo asks for a full re-read.
        odoo3 = FakeOdoo(rescan=1)
        busy_agent.Agent(odoo3, self.busy, self.state_file).cycle()
        self.assertEqual(sum(len(b) for b in odoo3.pushes), 3)

    def test_probe(self):
        odoo = FakeOdoo(probe=True)
        busy_agent.Agent(odoo, self.busy, self.state_file).cycle()
        self.assertEqual(len(odoo.probes), 1)
        self.assertIn("<Name>Bolt</Name>", odoo.probes[0]["item"])
        self.assertIn("<VchNo>S-901</VchNo>", odoo.probes[0]["sale"])

    def test_helpers(self):
        self.assertEqual(busy_agent._as_code(42), "42")
        self.assertEqual(busy_agent._as_code(True), "")
        self.assertEqual(busy_agent._as_code(0), "")
        self.assertEqual(busy_agent._xml_name("<Item><Name>A &lt;B&gt;</Name></Item>"), "A <B>")
        self.assertEqual(busy_agent.fingerprint({"a": 1, "b": 2}), busy_agent.fingerprint({"b": 2, "a": 1}))
        args = busy_agent.parse_args(["--odoo-url", "https://x", "--token", "t", "--company", "Comp0001",
                                      "--fy", "2026"])
        self.assertEqual(args.prog_id, "Busy2L21.CFixedInterface")


if __name__ == "__main__":
    unittest.main()
