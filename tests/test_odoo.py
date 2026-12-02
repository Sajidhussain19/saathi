import json

import httpx

from app.integrations.cmms import OdooCMMS


def make(handler):
    o = OdooCMMS("https://odoo.test", "saathi", "admin", "key")
    o._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return o


async def test_create_work_order_calls_real_models():
    calls = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        p = body["params"]
        calls.append((p["service"], p["method"], p["args"][3:6] if p["service"] == "object" else None))
        if p["method"] == "login":
            return httpx.Response(200, json={"result": 2})
        model, method = p["args"][3], p["args"][4]
        if (model, method) == ("maintenance.equipment", "search_read"):
            return httpx.Response(200, json={"result": [{"id": 7, "name": "AC-30", "serial_no": "AC-30"}]})
        if (model, method) == ("maintenance.request", "create"):
            assert p["args"][5][0]["equipment_id"] == 7
            return httpx.Response(200, json={"result": 42})
        return httpx.Response(200, json={"result": None})

    o = make(handler)
    res = await o.create_work_order("ac-30", "AC-30 overheating", "desc", 2)
    assert res["ref"] == "WO-42"
    assert ("common", "login", None) in calls


async def test_odoo_error_is_raised_not_hidden():
    def handler(req):
        p = json.loads(req.content)["params"]
        if p["method"] == "login":
            return httpx.Response(200, json={"result": 2})
        return httpx.Response(200, json={"error": {"message": "Access denied", "data": {"message": "Access denied"}}})

    o = make(handler)
    try:
        await o.check_spares("BLT")
        assert False, "should raise"
    except Exception as e:
        assert "Access denied" in str(e)


async def test_method_returning_none_is_not_an_error():
    """Odoo leaves out "result" when a method returns None (e.g. stock.quant.action_apply_inventory)."""
    def handler(req):
        p = json.loads(req.content)["params"]
        if p["method"] == "login":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": 2})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 2})

    o = make(handler)
    assert await o.call("stock.quant", "action_apply_inventory", [[1]]) is None


async def test_spare_location_html_is_plain_text():
    def handler(req):
        p = json.loads(req.content)["params"]
        if p["method"] == "login":
            return httpx.Response(200, json={"result": 2})
        return httpx.Response(200, json={"result": [{"default_code": "BLT-AC30", "name": "Fan belt",
                                                     "qty_available": 6.0, "description": "<p>Store B, rack&nbsp;3</p>"}]})

    rows = await make(handler).check_spares("BLT-AC30")
    assert rows[0]["location"] == "Store B, rack 3" and rows[0]["qty"] == 6.0


async def test_health_really_contacts_odoo_and_reports_offline():
    """2 Dec: health reused the cached login, so a STOPPED Odoo VM still showed 'Odoo live'."""
    state = {"up": True, "calls": 0}

    def handler(req):
        state["calls"] += 1
        if not state["up"]:
            raise httpx.ConnectError("VM stopped")
        return httpx.Response(200, json={"result": 2})

    o = OdooCMMS("https://odoo.test", "saathi", "admin", "key", health_cache_s=10.0)
    o._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    h = await o.health()
    assert h["ok"] and h["real"] and state["calls"] == 1
    assert (await o.health())["ok"] and state["calls"] == 1          # cached for 10 s

    state["up"] = False
    o._health_at -= 11                                                # cache expired
    h = await o.health()
    assert h == {**h, "ok": False, "real": True} and "VM stopped" in h["error"]
    assert state["calls"] == 2, "must contact Odoo, not reuse the old login"
