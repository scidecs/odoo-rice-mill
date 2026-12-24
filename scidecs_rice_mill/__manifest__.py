# -*- coding: utf-8 -*-
{
    "name": "Rice & Flour Mill ERP",
    "summary": "Paddy purchase to rice sale, with yield and by-products",
    "description": """
Rice & Flour Mill ERP
=====================
Paddy purchase to rice sale, with yield and by-products. Free, for Odoo 18, 19 and 20, Community and Enterprise.
""",
    "version": "19.0.1.0.0",
    "category": "Manufacturing/Manufacturing",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-rice-mill",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "mail", "purchase_stock", "sale_stock", "mrp", "account"],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
