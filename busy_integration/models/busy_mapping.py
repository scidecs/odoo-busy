# -*- coding: utf-8 -*-
from odoo import api, fields, models

from .compat import sql_constraints

ENTITY_SELECTION = [
    ("ledger", "Ledger"),
    ("party", "Party"),
    ("item", "Item"),
    ("sale", "Sales invoice"),
    ("purchase", "Purchase bill"),
]


class BusyMapping(models.Model):
    """One Odoo record <-> one Busy object.

    Busy identifies a master by ``Master1.Code`` and a voucher by
    ``Tran1.VchCode``; both are allocated by Busy when the agent saves the XML,
    and come back in the agent's acknowledgement. ``content_hash`` is the last
    payload Odoo sent (identical re-pushes are skipped); ``inbound_hash`` is
    the last Busy XML seen for the object (an identical scan is an echo).
    """
    _name = "busy.mapping"
    _description = "Busy <-> Odoo link"
    _order = "write_date desc, id desc"
    _rec_name = "busy_name"

    instance_id = fields.Many2one("busy.instance", string="Connection", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="instance_id.company_id", store=True, index=True)
    entity = fields.Selection(ENTITY_SELECTION, string="Type", required=True, index=True)
    odoo_model = fields.Char(required=True, index=True)
    odoo_res_id = fields.Integer(required=True, index=True)
    busy_code = fields.Char(string="Busy code", index=True,
                            help="Master1.Code for masters, Tran1.VchCode for vouchers.")
    busy_name = fields.Char(string="Name in Busy", index=True)
    busy_vch_no = fields.Char(string="Busy voucher no.")
    content_hash = fields.Char(help="Hash of the last XML Odoo sent to Busy.")
    inbound_hash = fields.Char(help="Hash of the last Busy XML seen for this object.")
    last_origin = fields.Selection([("odoo", "Odoo"), ("busy", "Busy")], string="Last change from")
    last_sync = fields.Datetime(string="Last sync")

    sql_constraints(
        locals(),
        ("busy_code_uniq", "UNIQUE(instance_id, entity, busy_code)",
         "This Busy object is already linked."),
        ("odoo_record_uniq", "UNIQUE(instance_id, entity, odoo_model, odoo_res_id)",
         "This Odoo record is already linked."),
    )

    @api.model
    def for_record(self, instance, entity, record):
        return self.sudo().search([
            ("instance_id", "=", instance.id), ("entity", "=", entity),
            ("odoo_model", "=", record._name), ("odoo_res_id", "=", record.id)], limit=1)

    @api.model
    def for_busy(self, instance, entity, busy_code):
        if not busy_code:
            return self.browse()
        return self.sudo().search([
            ("instance_id", "=", instance.id), ("entity", "=", entity),
            ("busy_code", "=", str(busy_code))], limit=1)

    @api.model
    def for_busy_name(self, instance, entities, name):
        if not name:
            return self.browse()
        return self.sudo().search([
            ("instance_id", "=", instance.id), ("entity", "in", list(entities)),
            ("busy_name", "=ilike", name.strip())], limit=1)

    def record(self):
        self.ensure_one()
        return self.env[self.odoo_model].sudo().browse(self.odoo_res_id).exists()

    @api.model
    def bind(self, instance, entity, record, **vals):
        mapping = self.for_record(instance, entity, record)
        vals = dict(vals, last_sync=fields.Datetime.now())
        if vals.get("busy_code") is not None:
            vals["busy_code"] = str(vals["busy_code"])
            # Another Odoo record may hold this Busy code (e.g. it was deleted
            # and re-created in Odoo): the Busy object now belongs to this one.
            stale = self.for_busy(instance, entity, vals["busy_code"])
            if stale and stale != mapping:
                stale.unlink()
        if mapping:
            mapping.write(vals)
            return mapping
        return self.sudo().create(dict(vals, instance_id=instance.id, entity=entity,
                                       odoo_model=record._name, odoo_res_id=record.id))

    def action_open_record(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": self.odoo_model,
                "res_id": self.odoo_res_id, "view_mode": "form"}
