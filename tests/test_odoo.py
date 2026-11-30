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
