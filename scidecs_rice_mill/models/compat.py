# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
from odoo import models, release

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 17 and 18. Both forms yield the same PostgreSQL constraint name.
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


# Odoo 20 renamed the unit fields to ``uom_id``; purchase lines were already renamed once in 19.
MOVE_UOM = "uom_id" if ODOO_MAJOR >= 20 else "product_uom"
MOVE_LINE_UOM = "uom_id" if ODOO_MAJOR >= 20 else "product_uom_id"
MO_UOM = "uom_id" if ODOO_MAJOR >= 20 else "product_uom_id"
PO_LINE_UOM = {17: "product_uom", 18: "product_uom", 19: "product_uom_id"}.get(ODOO_MAJOR, "uom_id")
MO_LOT = "lot_producing_ids" if ODOO_MAJOR >= 19 else "lot_producing_id"
USER_GROUPS = "group_ids" if ODOO_MAJOR >= 19 else "groups_id"


def same_uom_family(uom, other):
    """True when a quantity can be converted between the two units (unit categories went away in 19)."""
    if not uom or not other:
        return False
    if ODOO_MAJOR >= 19:
        return uom._has_common_reference(other)
    return uom.category_id == other.category_id


def uom_child_values(name, factor, reference):
    """Values of a unit worth ``factor`` times ``reference``."""
    if ODOO_MAJOR >= 19:
        return {"name": name, "relative_factor": factor, "relative_uom_id": reference.id}
    return {"name": name, "category_id": reference.category_id.id, "factor_inv": factor,
            "uom_type": "bigger", "rounding": 0.01}


# SQL: kilograms per unit of the joined ``uom_uom u``, given the kilogram row ``kg``.
SQL_KG_PER_UOM = "(u.factor / kg.factor)" if ODOO_MAJOR >= 19 else "(kg.factor / u.factor)"


def uom_step(env, uom):
    """Smallest quantity a unit can hold (``uom.rounding`` became one shared precision in 20)."""
    if "rounding" in uom._fields:
        return uom.rounding
    return 10 ** -env["decimal.precision"].precision_get("Product Unit")


# Odoo 18 renamed ``group_operator`` to ``aggregator``: ``fields.Float(..., **AVERAGE)``.
_AGGREGATOR = "aggregator" if ODOO_MAJOR >= 18 else "group_operator"
AVERAGE = {_AGGREGATOR: "avg"}
NO_TOTAL = {_AGGREGATOR: None}

# A product kept in stock (``is_storable`` came in 18).
STOCKED = {"type": "consu", "is_storable": True} if ODOO_MAJOR >= 18 else {"type": "product"}


def is_stocked(product):
    return product.is_storable if ODOO_MAJOR >= 18 else product.type == "product"


def check_access(records, operation):
    """Raise unless the user may do ``operation`` (one method for rights and rules came in 18)."""
    if ODOO_MAJOR >= 18:
        records.check_access(operation)
    else:
        records.check_access_rights(operation)
        records.check_access_rule(operation)
