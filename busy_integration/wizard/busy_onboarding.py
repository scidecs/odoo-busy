# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import UserError

from ..models.busy_instance import DIRECTIONS


class BusyOnboarding(models.TransientModel):
    """Three questions, then a connection ready for the agent."""
    _name = "busy.onboarding.wizard"
    _description = "Connect Odoo to Busy"

    name = fields.Char(required=True, default=lambda self: _("Busy – %s") % self.env.company.name)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    start = fields.Selection([
        ("busy_first", "Busy has my data; read it into Odoo first"),
        ("odoo_first", "Odoo has my data; send it to Busy"),
        ("both", "Keep both in step from today"),
    ], string="Where is your data now?", required=True, default="busy_first",
        help="Sets the starting directions; every one can be changed later on the connection.")
    dir_sale = fields.Selection(DIRECTIONS, string="Sales invoices", default="odoo_to_busy", required=True)
    dir_purchase = fields.Selection(DIRECTIONS, string="Purchase bills", default="odoo_to_busy", required=True)
    scan_from = fields.Date(string="Read Busy vouchers from",
                            help="Leave empty to start from 1 April of this financial year.")

    def action_create(self):
        self.ensure_one()
        Instance = self.env["busy.instance"]
        if Instance.search_count([("company_id", "=", self.company_id.id), ("active", "=", True)]):
            raise UserError(_("%s already has an active Busy connection.") % self.company_id.name)
        masters = {
            "busy_first": {"dir_ledger": "busy_to_odoo", "dir_party": "busy_to_odoo", "dir_item": "busy_to_odoo"},
            "odoo_first": {"dir_ledger": "none", "dir_party": "odoo_to_busy", "dir_item": "odoo_to_busy"},
            "both": {"dir_ledger": "busy_to_odoo", "dir_party": "both", "dir_item": "both"},
        }[self.start]
        vals = dict(masters, name=self.name, company_id=self.company_id.id,
                    dir_sale=self.dir_sale, dir_purchase=self.dir_purchase)
        if self.scan_from:
            vals["scan_from"] = self.scan_from
        instance = Instance.create(vals)
        instance.action_generate_token()
        instance.action_request_probe()
        return {
            "type": "ir.actions.act_window",
            "res_model": "busy.instance",
            "res_id": instance.id,
            "view_mode": "form",
            "target": "current",
        }
