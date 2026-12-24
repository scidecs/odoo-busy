# -*- coding: utf-8 -*-
{
    "name": "Odoo Busy Integration",
    "summary": "Free BUSY accounting connector for Odoo: two-way sync of parties, items, ledgers "
               "and GST sales and purchase invoices between Busy and Odoo",
    "description": """
Odoo Busy Integration
=====================
A free two-way connector between BUSY Accounting Software (Busy Infotech) and Odoo 18, 19 and 20,
Community or Enterprise. A small agent on the Windows PC where Busy runs calls Busy's own
integration component and talks to Odoo over outbound HTTPS only.

Masters: parties (customers and vendors with GSTIN, state, address), items (HSN, unit, prices)
and ledgers. Vouchers: GST sales invoices and purchase bills, with local and inter-state Busy
sale/purchase types. Durable outbound queue, identity map, echo suppression and a sync log.
""",
    "version": "19.0.1.1.1",
    "category": "Accounting",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-busy",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "mail", "account", "product", "uom"],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/ir_cron_data.xml",
        "views/busy_instance_views.xml",
        "views/busy_sync_views.xml",
        "wizard/busy_onboarding_views.xml",
        "views/busy_menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
