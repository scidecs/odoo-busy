# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 18, 19 and 20."""
from odoo import models, release

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


def partner_mobile(partner):
    """``res.partner.mobile`` is gone in recent versions; fall back to phone."""
    mobile = partner.mobile if "mobile" in partner._fields else False
    return mobile or partner.phone or ""


def account_company_vals(env, company):
    """``account.account`` is shared across companies through ``company_ids``
    (Odoo 18+); older layouts used ``company_id``."""
    if "company_ids" in env["account.account"]._fields:
        return {"company_ids": [(6, 0, company.ids)]}
    return {"company_id": company.id}


def account_domain_company(env, company):
    if "company_ids" in env["account.account"]._fields:
        return [("company_ids", "in", company.ids)]
    return [("company_id", "=", company.id)]


def product_hsn(product):
    for name in ("l10n_in_hsn_code", "hsn_code"):
        if name in product._fields:
            return product[name] or ""
    return ""


def goods_type_vals(env):
    """Values for a stockable/goods product on every supported version."""
    vals = {"type": "consu"}
    if "is_storable" in env["product.template"]._fields:
        vals["is_storable"] = False
    return vals
