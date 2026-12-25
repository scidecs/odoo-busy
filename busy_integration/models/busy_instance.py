# -*- coding: utf-8 -*-
import secrets
from datetime import date, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..services import busy_xml

DIRECTIONS = [
    ("none", "Off"),
    ("odoo_to_busy", "Odoo → Busy"),
    ("busy_to_odoo", "Busy → Odoo"),
    ("both", "Both ways"),
]
ENTITIES = ("ledger", "party", "item", "sale", "purchase")


def _fy_start(today=None):
    today = today or date.today()
    year = today.year if today.month >= 4 else today.year - 1
    return date(year, 4, 1)


class BusyInstance(models.Model):
    """One Odoo company <-> one Busy company, reached through one agent."""
    _name = "busy.instance"
    _description = "Busy Connection"
    _inherit = ["mail.thread"]
    _order = "name"

    MAX_ATTEMPTS = 5

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True)
    busy_company = fields.Char(
        string="Busy company", tracking=True,
        help="The Busy company the agent opens, as reported by the agent (for example Comp0001).")

    # ------------------------------------------------------------ agent link
    agent_token = fields.Char(string="Agent token", copy=False, groups="account.group_account_manager")
    agent_last_seen = fields.Datetime(string="Agent last seen", readonly=True)
    agent_version = fields.Char(string="Agent version", readonly=True)
    state = fields.Selection(
        [("draft", "Not connected"), ("online", "Online"), ("offline", "Offline")],
        string="Status", compute="_compute_state")
    agent_command = fields.Char(string="Agent command", compute="_compute_agent_command")
    poll_interval = fields.Integer(
        string="Agent cycle (seconds)", default=60, help="Seconds between agent cycles (minimum 15).")
    scan_from = fields.Date(
        string="Read Busy vouchers from", default=lambda self: _fy_start(),
        help="Busy vouchers dated before this day are never read into Odoo.")

    # ------------------------------------------------------------ sync rules
    dir_ledger = fields.Selection(DIRECTIONS, string="Ledgers", default="busy_to_odoo", required=True)
    dir_party = fields.Selection(DIRECTIONS, string="Parties", default="both", required=True)
    dir_item = fields.Selection(DIRECTIONS, string="Items", default="both", required=True)
    dir_sale = fields.Selection(DIRECTIONS, string="Sales invoices", default="odoo_to_busy", required=True)
    dir_purchase = fields.Selection(DIRECTIONS, string="Purchase bills", default="odoo_to_busy", required=True)
    inbound_post = fields.Boolean(
        string="Post invoices read from Busy",
        help="Off: invoices and bills read from Busy arrive as drafts for review.")

    # ----------------------------------------------------- Busy conventions
    sale_vch_type = fields.Integer(default=busy_xml.VCH_TYPE_SALE, required=True)
    purchase_vch_type = fields.Integer(default=busy_xml.VCH_TYPE_PURCHASE, required=True)
    account_master_type = fields.Integer(default=busy_xml.MASTER_TYPE_ACCOUNT, required=True)
    item_master_type = fields.Integer(default=busy_xml.MASTER_TYPE_ITEM, required=True)
    sale_series = fields.Char(default="Main", required=True)
    purchase_series = fields.Char(default="Main", required=True)
    material_centre = fields.Char(default="Main Store")
    local_sale_type = fields.Char(string="Local sale type", default="L/GST-ItemWise")
    interstate_sale_type = fields.Char(string="Inter-state sale type", default="I/GST-ItemWise")
    local_purchase_type = fields.Char(string="Local purchase type", default="L/GST-ItemWise")
    interstate_purchase_type = fields.Char(string="Inter-state purchase type", default="I/GST-ItemWise")
    debtor_groups = fields.Char(default="Sundry Debtors", required=True,
                                help="Comma-separated Busy groups whose accounts are customers.")
    creditor_groups = fields.Char(default="Sundry Creditors", required=True,
                                  help="Comma-separated Busy groups whose accounts are vendors.")
    item_group = fields.Char(string="Item group for new items", default="General")
    service_item = fields.Char(
        string="Item for lines without a product",
        help="Busy item used for invoice lines that have no Odoo product. "
             "Leave empty to refuse such invoices.")
    sale_journal_id = fields.Many2one(
        "account.journal", domain="[('type', '=', 'sale'), ('company_id', '=', company_id)]")
    purchase_journal_id = fields.Many2one(
        "account.journal", domain="[('type', '=', 'purchase'), ('company_id', '=', company_id)]")

    rescan_counter = fields.Integer(readonly=True, copy=False,
                                    help="Raised to make the agent read every Busy record again.")

    # --------------------------------------------------------- format probe
    probe_requested = fields.Boolean(string="Waiting for the agent", readonly=True)
    probe_date = fields.Datetime(string="Received on", readonly=True)
    probe_party_xml = fields.Text(readonly=True)
    probe_item_xml = fields.Text(readonly=True)
    probe_sale_xml = fields.Text(readonly=True)
    probe_purchase_xml = fields.Text(readonly=True)

    # ----------------------------------------------------------- statistics
    queue_ids = fields.One2many("busy.sync.queue", "instance_id")
    mapping_count = fields.Integer(compute="_compute_counts")
    pending_count = fields.Integer(compute="_compute_counts")
    failed_count = fields.Integer(compute="_compute_counts")
    log_count = fields.Integer(compute="_compute_counts")

    @api.depends("agent_last_seen", "poll_interval")
    def _compute_state(self):
        now = fields.Datetime.now()
        for rec in self:
            if not rec.agent_last_seen:
                rec.state = "draft"
            else:
                grace = max(rec.poll_interval or 60, 15) * 3 + 60
                rec.state = "online" if (now - rec.agent_last_seen) <= timedelta(seconds=grace) else "offline"

    def _compute_counts(self):
        Queue = self.env["busy.sync.queue"]
        for rec in self:
            rec.mapping_count = self.env["busy.mapping"].search_count([("instance_id", "=", rec.id)])
            rec.pending_count = Queue.search_count(
                [("instance_id", "=", rec.id), ("state", "in", ("pending", "sent"))])
            rec.failed_count = Queue.search_count(
                [("instance_id", "=", rec.id), ("state", "=", "failed")])
            rec.log_count = self.env["busy.sync.log"].search_count([("instance_id", "=", rec.id)])

    @api.constrains("active", "company_id")
    def _check_one_per_company(self):
        for rec in self.filtered("active"):
            if self.search_count([("company_id", "=", rec.company_id.id), ("active", "=", True),
                                  ("id", "!=", rec.id)]):
                raise ValidationError(_("Only one active Busy connection is allowed per company."))

    @api.constrains("poll_interval")
    def _check_poll(self):
        for rec in self:
            if rec.poll_interval < 15:
                raise ValidationError(_("The agent cycle must be at least 15 seconds."))

    # ----------------------------------------------------------- helpers
    def direction(self, entity):
        self.ensure_one()
        return self["dir_%s" % entity]

    def pushes(self, entity):
        return self.direction(entity) in ("odoo_to_busy", "both")

    def pulls(self, entity):
        return self.direction(entity) in ("busy_to_odoo", "both")

    def _groups(self, field):
        return [g.strip().lower() for g in (self[field] or "").split(",") if g.strip()]

    def party_group(self, partner):
        """Busy group for an Odoo partner: customers first, then vendors."""
        debtors = [g.strip() for g in self.debtor_groups.split(",") if g.strip()]
        creditors = [g.strip() for g in self.creditor_groups.split(",") if g.strip()]
        if partner.supplier_rank and not partner.customer_rank:
            return creditors[0] if creditors else "Sundry Creditors"
        return debtors[0] if debtors else "Sundry Debtors"

    def account_kind(self, parent_group):
        group = (parent_group or "").strip().lower()
        if group in self._groups("debtor_groups"):
            return "customer"
        if group in self._groups("creditor_groups"):
            return "vendor"
        return "ledger"

    @api.model
    def for_company(self, company, entity=None, push=None):
        instance = self.sudo().search(
            [("company_id", "=", company.id), ("active", "=", True)], limit=1)
        if not instance or not entity:
            return instance
        if push is True and not instance.pushes(entity):
            return self.browse()
        if push is False and not instance.pulls(entity):
            return self.browse()
        return instance

    def heartbeat_payload(self):
        self.ensure_one()
        return {
            "ok": True,
            "poll_interval": max(self.poll_interval, 15),
            "scan": {
                "masters": bool(self.pulls("ledger") or self.pulls("party") or self.pulls("item")),
                "master_types": [self.account_master_type, self.item_master_type],
                "vouchers": bool(self.pulls("sale") or self.pulls("purchase")),
                "vch_types": [t for t, e in ((self.sale_vch_type, "sale"),
                                             (self.purchase_vch_type, "purchase")) if self.pulls(e)],
                "since": fields.Date.to_string(self.scan_from) if self.scan_from else False,
            },
            "rescan": self.rescan_counter,
            "probe": {
                "requested": bool(self.probe_requested),
                "account_master_type": self.account_master_type,
                "item_master_type": self.item_master_type,
                "sale_vch_type": self.sale_vch_type,
                "purchase_vch_type": self.purchase_vch_type,
            },
        }

    # ----------------------------------------------------------- actions
    def action_generate_token(self):
        for rec in self:
            rec.sudo().agent_token = secrets.token_urlsafe(32)
            rec.message_post(body=_("A new agent token was generated. The previous token no longer works."))
        return True

    def action_request_probe(self):
        self.write({"probe_requested": True})
        return True

    def action_push_masters(self):
        """Queue every eligible party and item, for a first load into Busy."""
        self.ensure_one()
        from . import outbound
        count = 0
        if self.pushes("party"):
            partners = self.env["res.partner"].search([
                ("parent_id", "=", False),
                "|", ("customer_rank", ">", 0), ("supplier_rank", ">", 0),
                "|", ("company_id", "=", False), ("company_id", "=", self.company_id.id)])
            for partner in partners:
                count += bool(outbound.enqueue_party(self, partner))
        if self.pushes("item"):
            products = self.env["product.product"].search([
                "|", ("sale_ok", "=", True), ("purchase_ok", "=", True),
                "|", ("company_id", "=", False), ("company_id", "=", self.company_id.id)])
            for product in products:
                count += bool(outbound.enqueue_item(self, product))
        self.message_post(body=_("%s master(s) queued for Busy.") % count)
        return True

    def action_rescan(self):
        """Make the agent send every Busy record again on its next cycle
        (records Odoo already holds unchanged are skipped as echoes)."""
        for rec in self:
            rec.rescan_counter += 1
        return True

    def action_retry_failed(self):
        self.env["busy.sync.queue"].search([
            ("instance_id", "in", self.ids), ("state", "=", "failed"),
        ]).write({"state": "pending", "attempts": 0, "error": False})
        return True

    def _open(self, model, name):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": model,
            "view_mode": "list,form",
            "domain": [("instance_id", "=", self.id)],
            "context": {"default_instance_id": self.id},
        }

    def action_open_queue(self):
        return self._open("busy.sync.queue", _("Busy queue"))

    def action_open_mappings(self):
        return self._open("busy.mapping", _("Busy links"))

    def action_open_logs(self):
        return self._open("busy.sync.log", _("Busy sync log"))

    def _compute_agent_command(self):
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url") or ""
        for rec in self:
            rec.agent_command = ('py -3-32 busy_agent.py --odoo-url "%s" --token "<token>" '
                '--busy-path "C:\\Busy" --data-path "C:\\Busy\\DATA" --company Comp0001 --fy 2026') % base

