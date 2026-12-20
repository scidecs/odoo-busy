# -*- coding: utf-8 -*-
from odoo import api, models

from . import outbound

ITEM_FIELDS = {
    "name", "default_code", "list_price", "lst_price", "standard_price", "uom_id",
    "l10n_in_hsn_code", "sale_ok", "purchase_ok",
}


def _enqueue_products(env, products):
    if env.context.get("busy_no_sync"):
        return
    Instance = env["busy.instance"].sudo()
    for product in products:
        if not (product.sale_ok or product.purchase_ok) or not product.active:
            continue
        companies = product.company_id or env["res.company"].sudo().search([])
        for company in companies:
            instance = Instance.for_company(company, "item", push=True)
            if instance:
                outbound.safe(instance, "item", product, outbound.enqueue_item, product)


class ProductTemplate(models.Model):
    _inherit = "product.template"

    def write(self, vals):
        res = super().write(vals)
        if ITEM_FIELDS.intersection(vals):
            _enqueue_products(self.env, self.product_variant_ids)
        return res


class ProductProduct(models.Model):
    _inherit = "product.product"

    @api.model_create_multi
    def create(self, vals_list):
        products = super().create(vals_list)
        _enqueue_products(self.env, products)
        return products

    def write(self, vals):
        res = super().write(vals)
        if ITEM_FIELDS.intersection(vals):
            _enqueue_products(self.env, self)
        return res
