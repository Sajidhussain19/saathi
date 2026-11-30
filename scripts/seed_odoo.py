"""Install the Maintenance + Inventory apps in Odoo and load the demo plant's machines and spares.

Usage (after odoo/docker-compose.yml is running and you created the database in the web UI):
  ODOO_URL=https://... ODOO_DB=saathi ODOO_USER=admin ODOO_API_KEY=... python scripts/seed_odoo.py

Idempotent: safe to run twice.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.integrations.cmms import OdooCMMS  # noqa: E402

seed = json.loads((ROOT / "data/seed.json").read_text(encoding="utf-8"))


async def ensure_module(o: OdooCMMS, name: str) -> None:
    mods = await o.call("ir.module.module", "search_read", [[["name", "=", name]]], {"fields": ["id", "state"]})
    if not mods:
        sys.exit(f"module {name} not found in this Odoo")
    if mods[0]["state"] != "installed":
        print(f"installing {name} ... (can take a minute)")
        await o.call("ir.module.module", "button_immediate_install", [[mods[0]["id"]]])


async def main() -> None:
    o = OdooCMMS(os.environ["ODOO_URL"], os.environ.get("ODOO_DB", "saathi"),
                 os.environ.get("ODOO_USER", "admin"), os.environ["ODOO_API_KEY"], timeout=180)
    await ensure_module(o, "maintenance")
    await ensure_module(o, "stock")

    for e in seed["equipment"]:
        found = await o.call("maintenance.equipment", "search", [[["serial_no", "=", e["code"]]]])
        if not found:
            await o.call("maintenance.equipment", "create",
                         [{"name": e["name"], "serial_no": e["code"], "location": e["location"]}])
            print("equipment +", e["code"])

    loc = await o.call("stock.location", "search", [[["usage", "=", "internal"]]], {"limit": 1})
    for p in seed["parts"]:
        ids = await o.call("product.product", "search", [[["default_code", "=", p["code"]]]])
        if ids:
            pid = ids[0]
        else:
            pid = await o.call("product.product", "create", [{
                "name": p["name"], "default_code": p["code"], "type": "consu", "is_storable": True,  # Odoo 18
                "description": p["location"]}])
            print("part +", p["code"])
        if loc:
            # set on-hand quantity through an inventory adjustment (stock.quant), Odoo 17/18
            ctx = {"context": {"inventory_mode": True}}
            quants = await o.call("stock.quant", "search", [[["product_id", "=", pid], ["location_id", "=", loc[0]]]])
            if quants:
                await o.call("stock.quant", "write", [quants, {"inventory_quantity": p["qty"]}], ctx)
            else:
                quants = [await o.call("stock.quant", "create",
                                       [{"product_id": pid, "location_id": loc[0], "inventory_quantity": p["qty"]}], ctx)]
            await o.call("stock.quant", "action_apply_inventory", [quants], ctx)
    print("done. Try: python -c \"import asyncio;from app.integrations.cmms import get_cmms;"
          "print(asyncio.run(get_cmms().check_spares('BLT')))\"")


if __name__ == "__main__":
    asyncio.run(main())
