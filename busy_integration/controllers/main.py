# -*- coding: utf-8 -*-
"""HTTP endpoints for the on-premise Busy agent.

The agent runs on the Windows PC where Busy is installed, calls Busy's COM
component locally and makes outbound-only HTTPS requests here, so nothing on
the Busy side is exposed to the internet. Every route checks the
``X-Busy-Token`` header against the connection's agent token.
"""
import hmac

from odoo import fields, http
from odoo.http import request

from ..models.compat import JSON_ROUTE
from ..services import busy_xml
from ..services.sync_engine import SyncEngine

LEASE_MINUTES = 10
MAX_BATCH = 500
MAX_XML_BYTES = 2 * 1024 * 1024


class BusyAgentController(http.Controller):

    def _instance(self):
        token = request.httprequest.headers.get("X-Busy-Token") or ""
        if len(token) < 20:
            return None
        instance = request.env["busy.instance"].sudo().search(
            [("agent_token", "=", token), ("active", "=", True)], limit=1)
        if not instance or not hmac.compare_digest(instance.agent_token or "", token):
            return None
        return instance

    @http.route("/busy/agent/heartbeat", type=JSON_ROUTE, auth="public", methods=["POST"], csrf=False)
    def heartbeat(self, busy_company=None, agent_version=None, **kw):
        instance = self._instance()
        if not instance:
            return {"error": "unauthorized"}
        vals = {"agent_last_seen": fields.Datetime.now()}
        if busy_company and busy_company != instance.busy_company:
            vals["busy_company"] = str(busy_company)[:64]
        if agent_version:
            vals["agent_version"] = str(agent_version)[:32]
        instance.write(vals)
        return instance.heartbeat_payload()

    @http.route("/busy/agent/pull", type=JSON_ROUTE, auth="public", methods=["POST"], csrf=False)
    def pull(self, limit=50, **kw):
        """Lease pending Odoo -> Busy work: masters first, one item per record."""
        instance = self._instance()
        if not instance:
            return {"error": "unauthorized"}
        Queue = request.env["busy.sync.queue"].sudo()
        Mapping = request.env["busy.mapping"].sudo()
        cutoff = fields.Datetime.subtract(fields.Datetime.now(), minutes=LEASE_MINUTES)
        # Work leased by an agent that stopped before acknowledging it.
        Queue.search([("instance_id", "=", instance.id), ("state", "=", "sent"),
                      "|", ("sent_at", "=", False), ("sent_at", "<", cutoff)]).write(
            {"state": "pending", "sent_at": False})
        limit = min(max(int(limit or 50), 1), 200)
        busy = {(q.entity, q.odoo_model, q.odoo_res_id) for q in Queue.search(
            [("instance_id", "=", instance.id), ("state", "=", "sent")])}
        candidates = Queue.search([
            ("instance_id", "=", instance.id),
            "|", ("state", "=", "pending"),
            "&", ("state", "=", "failed"), ("attempts", "<", instance.MAX_ATTEMPTS),
        ], order="priority, id")
        items, leased = [], Queue.browse()
        for item in candidates:
            key = (item.entity, item.odoo_model, item.odoo_res_id)
            if key in busy:
                continue  # an earlier change of this record is still with the agent
            busy.add(key)
            if item.operation != "delete":
                # The record may have reached Busy since this item was queued.
                record = request.env[item.odoo_model].sudo().browse(item.odoo_res_id).exists() \
                    if item.odoo_model else None
                mapping = Mapping.for_record(instance, item.entity, record) if record else Mapping
                if mapping and mapping.busy_code:
                    item.write({"operation": "modify", "busy_code": mapping.busy_code})
                elif item.operation == "modify" and not item.busy_code:
                    item.operation = "add"
            leased |= item
            items.append({
                "id": item.id,
                "entity": item.entity,
                "kind": "master" if item.is_master() else "voucher",
                "operation": item.operation,
                "busy_type": item.busy_type,
                "busy_code": item.busy_code or False,
                "payload": item.payload or "",
            })
            if len(items) >= limit:
                break
        leased.write({"state": "sent", "sent_at": fields.Datetime.now()})
        return {"items": items}

    @http.route("/busy/agent/ack", type=JSON_ROUTE, auth="public", methods=["POST"], csrf=False)
    def ack(self, results=None, **kw):
        """Agent reports each leased item: ``{id, ok, busy_code, vch_no, xml, error}``."""
        instance = self._instance()
        if not instance:
            return {"error": "unauthorized"}
        Queue = request.env["busy.sync.queue"].sudo()
        Mapping = request.env["busy.mapping"].sudo()
        Log = request.env["busy.sync.log"].sudo()
        done = 0
        for res in (results or [])[:MAX_BATCH]:
            item = Queue.browse(int(res.get("id") or 0)).exists()
            if not item or item.instance_id != instance or item.state != "sent":
                continue
            if not res.get("ok"):
                error = str(res.get("error") or "Busy refused the change without a reason.")[:4000]
                item.write({"state": "failed", "attempts": item.attempts + 1, "error": error,
                            "sent_at": False})
                Log.log(instance, "odoo_to_busy", item.entity, "error",
                        "%s: %s" % (item.record_name, error), busy_ref=item.busy_code)
                continue
            mapping = Mapping.search([
                ("instance_id", "=", instance.id), ("entity", "=", item.entity),
                ("odoo_model", "=", item.odoo_model), ("odoo_res_id", "=", item.odoo_res_id)], limit=1)
            if item.operation == "delete":
                mapping.unlink()
            else:
                record = request.env[item.odoo_model].sudo().browse(item.odoo_res_id)
                vals = {
                    "busy_code": str(res.get("busy_code") or item.busy_code or "") or None,
                    "content_hash": item.payload_hash,
                    "last_origin": "odoo",
                }
                if res.get("vch_no"):
                    vals["busy_vch_no"] = str(res["vch_no"]).strip()
                xml = res.get("xml")
                vals["inbound_hash"] = busy_xml.content_hash(xml) if xml and len(xml) < MAX_XML_BYTES else False
                if vals["busy_code"] is None:
                    vals.pop("busy_code")
                Mapping.bind(instance, item.entity, record, **vals)
            item.write({"state": "done", "attempts": item.attempts + 1, "error": False,
                        "sent_at": False, "done_at": fields.Datetime.now()})
            done += 1
        return {"ok": True, "done": done}

    @http.route("/busy/agent/push", type=JSON_ROUTE, auth="public", methods=["POST"], csrf=False)
    def push(self, records=None, **kw):
        """Agent sends Busy masters / vouchers that are new or changed."""
        instance = self._instance()
        if not instance:
            return {"error": "unauthorized"}
        records = records or []
        if len(records) > MAX_BATCH:
            return {"error": "batch_too_large", "maximum": MAX_BATCH}
        records = [r for r in records if isinstance(r, dict) and r.get("xml")
                   and len(r["xml"]) < MAX_XML_BYTES]
        stats = SyncEngine(request.env, instance).process(records)
        return dict(stats, ok=True, received=len(records))

    @http.route("/busy/agent/probe", type=JSON_ROUTE, auth="public", methods=["POST"], csrf=False)
    def probe(self, samples=None, **kw):
        """Agent uploads Busy's own XML for one party, item and voucher."""
        instance = self._instance()
        if not instance:
            return {"error": "unauthorized"}
        samples = samples or {}

        def clip(key):
            value = samples.get(key)
            return str(value)[:200000] if value else False
        instance.write({
            "probe_requested": False,
            "probe_date": fields.Datetime.now(),
            "probe_party_xml": clip("party"),
            "probe_item_xml": clip("item"),
            "probe_sale_xml": clip("sale"),
            "probe_purchase_xml": clip("purchase"),
        })
        return {"ok": True}
