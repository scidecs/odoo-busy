#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Busy <-> Odoo agent (Scidecs Busy Integration).

Runs on the Windows PC where BUSY is installed. It talks to Busy through the
COM component Busy registers with its client (``Busy2L21.CFixedInterface``
for Busy 21) and to Odoo through outbound HTTPS only.

Each cycle:
1. heartbeat  - tell Odoo the agent is alive, receive what to read;
2. pull/ack   - save Odoo's queued XML in Busy, report Busy's codes back;
3. probe      - on request, upload Busy's own XML for one party/item/voucher;
4. scan/push  - send Busy masters and vouchers that are new or changed.

Requirements: 32-bit Python 3.10+ (Busy's COM server is 32-bit) and pywin32
(``py -3-32 -m pip install pywin32``). Busy must be installed on this PC.
The agent holds no accounting logic: Odoo builds and reads every XML.
"""
import argparse
import hashlib
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request

AGENT_VERSION = "1.0.0"
DEFAULT_PROG_ID = "Busy2L21.CFixedInterface"
PUSH_BATCH = 100

_logger = logging.getLogger("busy_agent")


# ---------------------------------------------------------------------- Busy
class BusyError(Exception):
    pass


class BusyClient:
    """Thin wrapper over Busy's COM component.

    Out-parameters (``ByRef p_ErrStr``) come back from pywin32 as extra items
    of a tuple when the type library is available; :meth:`_call` folds them
    into ``(return_value, error_text)``.
    """

    def __init__(self, prog_id, busy_path, company, fy, data_path=None,
                 server=None, sql_user=None, sql_password=None):
        self.prog_id = prog_id
        self.busy_path = busy_path
        self.company = company
        self.fy = int(fy)
        self.data_path = data_path
        self.server = server
        self.sql_user = sql_user
        self.sql_password = sql_password
        self.fi = None

    @property
    def edition(self):
        return "sql" if self.server else "access"

    def open(self):
        import pythoncom  # noqa: F401  (pywin32)
        import win32com.client
        try:
            self.fi = win32com.client.gencache.EnsureDispatch(self.prog_id)
        except Exception:  # noqa: BLE001 - fall back to late binding
            self.fi = win32com.client.Dispatch(self.prog_id)
        if self.server:
            ok = self.fi.OpenCSDBForYear(self.busy_path, self.server, self.sql_user or "sa",
                                         self.sql_password or "", self.company, self.fy)
        else:
            ok = self.fi.OpenDB(self.busy_path, self.data_path, self.company, self.fy)
        if isinstance(ok, tuple):
            ok = ok[0]
        if not ok:
            raise BusyError("Busy refused to open company %s for year %s." % (self.company, self.fy))

    def close(self):
        if self.fi is not None:
            try:
                self.fi.CloseDB()
            except Exception:  # noqa: BLE001
                pass
            self.fi = None

    def _call(self, name, *args):
        result = getattr(self.fi, name)(*args)
        error = ""
        if isinstance(result, tuple):
            outs = result[1:]
            result = result[0]
            error = next((o for o in outs if isinstance(o, str) and o.strip()), "")
        return result, error

    # masters
    def add_master(self, master_type, xml, name):
        result, error = self._call("AddMasterFromXML", int(master_type), xml, "")
        code = _as_code(result)
        if not code and result not in (False, 0, None):
            code = self.master_code(master_type, name)
        if not code:
            raise BusyError(error or "Busy did not save the master and gave no reason.")
        return code, error

    def modify_master(self, code, xml):
        result, error = self._call("ModifyMasterFromXMLByCode", str(code), xml, "")
        if not result:
            raise BusyError(error or "Busy did not save the change and gave no reason.")
        return str(code), error

    def master_xml(self, code):
        result, _error = self._call("GetMasterXML", int(code))
        return result or ""

    def master_code(self, master_type, name):
        safe_name = (name or "").replace("'", "''")
        rows = self.query("SELECT Code FROM Master1 WHERE MasterType=%d AND Name='%s'"
                          % (int(master_type), safe_name))
        return str(rows[0]["Code"]) if rows else ""

    # vouchers
    def add_voucher(self, vch_type, xml):
        result, error = self._call("AddVchFromXML", int(vch_type), xml, "", False, "")
        code = _as_code(result)
        if not code:
            raise BusyError(error or "Busy did not save the voucher and gave no reason.")
        return code, error

    def modify_voucher(self, vch_type, code, xml):
        result, error = self._call("ModifyVchFromXMLByCode", int(vch_type), int(code), xml, "")
        if not result:
            raise BusyError(error or "Busy did not save the change and gave no reason.")
        return str(code), error

    def delete_voucher(self, code):
        result, error = self._call("DeleteVchByCode", int(code), "")
        if not result:
            raise BusyError(error or "Busy did not delete the voucher and gave no reason.")
        return str(code), error

    def voucher_xml(self, code):
        result, _error = self._call("GetVchXML", int(code), False)
        return result or ""

    def voucher_no(self, code):
        result, _error = self._call("GetVchNoFromVchCode", int(code))
        return str(result or "").strip()

    def query(self, sql):
        """Rows of a read-only query, as dicts of plain Python values."""
        rs, _error = self._call("GetRecordset", sql)
        rows = []
        if rs is None:
            return rows
        names = [rs.Fields.Item(i).Name for i in range(rs.Fields.Count)]
        while not rs.EOF:
            rows.append({n: _plain(rs.Fields.Item(n).Value) for n in names})
            rs.MoveNext()
        try:
            rs.Close()
        except Exception:  # noqa: BLE001
            pass
        return rows

    def date_literal(self, iso):
        return "#%s#" % iso if self.edition == "access" else "'%s'" % iso


def _as_code(value):
    if value in (None, False, True, "", 0):
        return ""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return ""
    return str(number) if number > 0 else ""


def _plain(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def fingerprint(row):
    data = json.dumps(row, sort_keys=True, default=str)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------------- Odoo
class OdooClient:

    def __init__(self, url, token, timeout=120):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(self, path, **params):
        body = json.dumps({"jsonrpc": "2.0", "method": "call", "params": params}).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=body, method="POST", headers={
            "Content-Type": "application/json", "X-Busy-Token": self.token,
            "User-Agent": "busy-agent/%s" % AGENT_VERSION})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if payload.get("error"):
            raise RuntimeError("Odoo error on %s: %s" % (path, payload["error"]))
        result = payload.get("result") or {}
        if isinstance(result, dict) and result.get("error"):
            raise RuntimeError("Odoo refused %s: %s" % (path, result["error"]))
        return result


# --------------------------------------------------------------------- agent
class Agent:

    def __init__(self, odoo, busy, state_file):
        self.odoo = odoo
        self.busy = busy
        self.state_file = state_file
        self.state = self._load_state()

    def _load_state(self):
        try:
            with open(self.state_file, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            state = {}
        state.setdefault("masters", {})
        state.setdefault("vouchers", {})
        state.setdefault("rescan", 0)
        return state

    def _save_state(self):
        tmp = self.state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh)
        os.replace(tmp, self.state_file)

    # one cycle --------------------------------------------------------
    def cycle(self):
        beat = self.odoo.call("/busy/agent/heartbeat", busy_company=self.busy.company,
                              agent_version=AGENT_VERSION)
        if int(beat.get("rescan") or 0) != int(self.state.get("rescan") or 0):
            self.state.update(masters={}, vouchers={}, rescan=int(beat.get("rescan") or 0))
            self._save_state()
        self.deliver()
        probe = beat.get("probe") or {}
        if probe.get("requested"):
            self.probe(probe)
        scan = beat.get("scan") or {}
        if scan.get("masters"):
            self.scan_masters(scan.get("master_types") or [])
        if scan.get("vouchers") and scan.get("vch_types"):
            self.scan_vouchers(scan["vch_types"], scan.get("since"))
        return int(beat.get("poll_interval") or 60)

    def deliver(self):
        while True:
            items = self.odoo.call("/busy/agent/pull", limit=50).get("items") or []
            if not items:
                return
            results = [self._apply(item) for item in items]
            self.odoo.call("/busy/agent/ack", results=results)

    def _apply(self, item):
        result = {"id": item["id"], "ok": False}
        try:
            kind, op = item["kind"], item["operation"]
            payload, busy_type, code = item.get("payload") or "", item.get("busy_type"), item.get("busy_code")
            if kind == "master":
                if op == "modify" and code:
                    code, warning = self.busy.modify_master(code, payload)
                else:
                    code, warning = self.busy.add_master(busy_type, payload, _xml_name(payload))
                result["xml"] = self.busy.master_xml(code)
                self.state["masters"].pop(str(code), None)
            elif op == "delete":
                code, warning = self.busy.delete_voucher(code)
                self.state["vouchers"].pop(str(code), None)
            else:
                if op == "modify" and code:
                    code, warning = self.busy.modify_voucher(busy_type, code, payload)
                else:
                    code, warning = self.busy.add_voucher(busy_type, payload)
                result["vch_no"] = self.busy.voucher_no(code)
                result["xml"] = self.busy.voucher_xml(code)
                self.state["vouchers"].pop(str(code), None)
            result.update(ok=True, busy_code=str(code), warning=warning or "")
        except Exception as e:  # noqa: BLE001 - reported to Odoo, never fatal
            result["error"] = str(e) or e.__class__.__name__
        return result

    def probe(self, probe):
        samples = {}
        for key, sql in (
            ("party", "SELECT TOP 1 Code FROM Master1 WHERE MasterType=%d ORDER BY Code DESC"
             % int(probe.get("account_master_type") or 2)),
            ("item", "SELECT TOP 1 Code FROM Master1 WHERE MasterType=%d ORDER BY Code DESC"
             % int(probe.get("item_master_type") or 6)),
            ("sale", "SELECT TOP 1 VchCode FROM Tran1 WHERE VchType=%d ORDER BY VchCode DESC"
             % int(probe.get("sale_vch_type") or 9)),
            ("purchase", "SELECT TOP 1 VchCode FROM Tran1 WHERE VchType=%d ORDER BY VchCode DESC"
             % int(probe.get("purchase_vch_type") or 2)),
        ):
            try:
                rows = self.busy.query(sql)
                if not rows:
                    continue
                code = list(rows[0].values())[0]
                samples[key] = (self.busy.master_xml(code) if key in ("party", "item")
                                else self.busy.voucher_xml(code))
            except Exception as e:  # noqa: BLE001
                samples[key] = "<!-- agent could not read a sample: %s -->" % e
        self.odoo.call("/busy/agent/probe", samples=samples)

    def scan_masters(self, master_types):
        types = ",".join(str(int(t)) for t in master_types if t)
        if not types:
            return
        rows = self.busy.query("SELECT * FROM Master1 WHERE MasterType IN (%s) ORDER BY Code" % types)
        changed = []
        for row in rows:
            code = str(row.get("Code"))
            fp = fingerprint(row)
            if self.state["masters"].get(code) != fp:
                changed.append((code, int(row.get("MasterType") or 0), fp))
        self._push(changed, "master", self.busy.master_xml, self.state["masters"])

    def scan_vouchers(self, vch_types, since):
        types = ",".join(str(int(t)) for t in vch_types if t)
        sql = "SELECT * FROM Tran1 WHERE VchType IN (%s)" % types
        if since:
            sql += " AND [Date] >= %s" % self.busy.date_literal(str(since)[:10])
        rows = self.busy.query(sql + " ORDER BY VchCode")
        changed = []
        for row in rows:
            code = str(row.get("VchCode"))
            fp = fingerprint(row)
            if self.state["vouchers"].get(code) != fp:
                changed.append((code, int(row.get("VchType") or 0), fp))
        self._push(changed, "voucher", self.busy.voucher_xml, self.state["vouchers"])

    def _push(self, changed, kind, reader, seen):
        for start in range(0, len(changed), PUSH_BATCH):
            batch = changed[start:start + PUSH_BATCH]
            records = []
            for code, busy_type, _fp in batch:
                try:
                    xml = reader(code)
                except Exception as e:  # noqa: BLE001
                    _logger.warning("Could not read Busy %s %s: %s", kind, code, e)
                    continue
                if xml:
                    records.append({"kind": kind, "busy_type": busy_type, "busy_code": code, "xml": xml})
            if records:
                stats = self.odoo.call("/busy/agent/push", records=records)
                _logger.info("Sent %s Busy %s(s): %s", len(records), kind, stats)
            for code, _busy_type, fp in batch:
                seen[code] = fp
            self._save_state()


def _xml_name(xml):
    start = xml.find("<Name>")
    end = xml.find("</Name>")
    if start < 0 or end < 0:
        return ""
    import html
    return html.unescape(xml[start + 6:end])


# ----------------------------------------------------------------------- CLI
def parse_args(argv=None):
    env = os.environ.get
    p = argparse.ArgumentParser(description="Busy <-> Odoo agent")
    p.add_argument("--odoo-url", default=env("ODOO_URL"), required=not env("ODOO_URL"))
    p.add_argument("--token", default=env("BUSY_AGENT_TOKEN"), required=not env("BUSY_AGENT_TOKEN"))
    p.add_argument("--prog-id", default=env("BUSY_PROG_ID", DEFAULT_PROG_ID))
    p.add_argument("--busy-path", default=env("BUSY_PATH", r"C:\Busy"))
    p.add_argument("--data-path", default=env("BUSY_DATA_PATH", r"C:\Busy\DATA"),
                   help="Busy data folder (Access edition).")
    p.add_argument("--server", default=env("BUSY_SQL_SERVER"),
                   help="SQL Server name or address (client-server edition). Leave empty for Access.")
    p.add_argument("--sql-user", default=env("BUSY_SQL_USER", "sa"))
    p.add_argument("--sql-password", default=env("BUSY_SQL_PASSWORD", ""))
    p.add_argument("--company", default=env("BUSY_COMPANY"), required=not env("BUSY_COMPANY"),
                   help="Busy company code, for example Comp0001.")
    p.add_argument("--fy", default=env("BUSY_FY"), required=not env("BUSY_FY"),
                   help="Financial year Busy opens, for example 2026.")
    p.add_argument("--state-file", default=env("BUSY_AGENT_STATE", "busy_agent_state.json"))
    p.add_argument("--once", action="store_true", help="Run one cycle and exit.")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if sys.maxsize > 2 ** 32:
        _logger.warning("This is 64-bit Python. Busy's COM component is 32-bit: use 'py -3-32'.")
    odoo = OdooClient(args.odoo_url, args.token)
    busy = BusyClient(args.prog_id, args.busy_path, args.company, args.fy, data_path=args.data_path,
                      server=args.server, sql_user=args.sql_user, sql_password=args.sql_password)
    agent = Agent(odoo, busy, args.state_file)
    while True:
        wait = 60
        try:
            busy.open()
            wait = agent.cycle()
        except (urllib.error.URLError, OSError) as e:
            _logger.warning("Odoo not reachable: %s", e)
        except Exception as e:  # noqa: BLE001 - keep the service alive
            _logger.exception("Cycle failed: %s", e)
        finally:
            busy.close()
        if args.once:
            return 0
        time.sleep(max(int(wait), 15))


if __name__ == "__main__":
    sys.exit(main())
