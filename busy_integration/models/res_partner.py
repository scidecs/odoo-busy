# -*- coding: utf-8 -*-
from odoo import api, models

from . import outbound

PARTY_FIELDS = {
    "name", "vat", "street", "street2", "city", "zip", "state_id", "country_id", "phone",
    "mobile", "email", "customer_rank", "supplier_rank", "parent_id", "is_company",
    "l10n_in_pan",
}


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.model_create_multi
    def create(self, vals_list):
        partners = super().create(vals_list)
        partners._busy_enqueue()
        return partners

    def write(self, vals):
        res = super().write(vals)
        if PARTY_FIELDS.intersection(vals):
            self._busy_enqueue()
        return res

    def _busy_enqueue(self):
        if self.env.context.get("busy_no_sync"):
            return
        Instance = self.env["busy.instance"].sudo()
        Mapping = self.env["busy.mapping"].sudo()
        done = set()
        for partner in self:
            commercial = partner.commercial_partner_id
            if commercial.id in done or not commercial.name:
                continue
            done.add(commercial.id)
            companies = commercial.company_id or self.env["res.company"].sudo().search([])
            for company in companies:
                instance = Instance.for_company(company, "party", push=True)
                if not instance:
                    continue
                if not (commercial.customer_rank or commercial.supplier_rank
                        or Mapping.for_record(instance, "party", commercial)):
                    continue
                outbound.safe(instance, "party", commercial, outbound.enqueue_party, commercial)
