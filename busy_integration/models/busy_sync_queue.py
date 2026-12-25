# -*- coding: utf-8 -*-
from odoo import fields, models

from .busy_mapping import ENTITY_SELECTION

MASTER_ENTITIES = ("ledger", "party", "item")


class BusySyncQueue(models.Model):
    """Durable Odoo -> Busy work, leased by the agent and acknowledged."""
    _name = "busy.sync.queue"
    _description = "Busy outbound queue"
    _order = "priority, id"
    _rec_name = "record_name"

    instance_id = fields.Many2one("busy.instance", string="Connection", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="instance_id.company_id", store=True)
    entity = fields.Selection(ENTITY_SELECTION, string="Type", required=True, index=True)
    operation = fields.Selection(
        [("add", "Add"), ("modify", "Modify"), ("delete", "Delete")], required=True, default="add")
    priority = fields.Integer(default=20, help="Masters (10) go before vouchers (20).")
    busy_type = fields.Integer(string="Busy type", help="Busy master type or voucher type for the COM call.")
    busy_code = fields.Char(string="Busy code", help="Busy code of the object to modify or delete.")
    odoo_model = fields.Char(string="Odoo model", index=True)
    odoo_res_id = fields.Integer(string="Odoo record ID", index=True)
    record_name = fields.Char(string="Record")
    payload = fields.Text()
    payload_hash = fields.Char()
    state = fields.Selection(
        [("pending", "Pending"), ("sent", "With agent"), ("done", "Done"), ("failed", "Failed")],
        string="Status", default="pending", required=True, index=True)
    attempts = fields.Integer(default=0)
    sent_at = fields.Datetime(string="Given to the agent")
    done_at = fields.Datetime(string="Done on")
    error = fields.Text()

    def is_master(self):
        self.ensure_one()
        return self.entity in MASTER_ENTITIES

    def action_retry(self):
        self.write({"state": "pending", "attempts": 0, "error": False, "sent_at": False})
        return True

    def action_open_record(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": self.odoo_model,
                "res_id": self.odoo_res_id, "view_mode": "form"}
