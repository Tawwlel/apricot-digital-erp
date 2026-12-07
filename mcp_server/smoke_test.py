"""End-to-end check of the MCP server. Start the API first, then:
    python smoke_test.py http://127.0.0.1:8000 you@email.com yourpassword 1234
Connects to server.py over stdio exactly like Claude Desktop would and calls real tools."""
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

url, email, password, pin = sys.argv[1:5]


async def main() -> None:
    params = StdioServerParameters(
        command=sys.executable, args=[os.path.join(os.path.dirname(__file__), "server.py")],
        env={**os.environ, "SC_API_URL": url, "SC_EMAIL": email, "SC_PASSWORD": password, "SC_PIN": pin})
    async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        tools = [t.name for t in (await session.list_tools()).tools]
        print(f"{len(tools)} tools:", ", ".join(tools))

        async def call(name: str, **args):
            res = await session.call_tool(name, args)
            if res.isError:
                raise SystemExit(f"FAILED {name}: {res.content[0].text if res.content else ''}")
            data = res.structuredContent
            if data is not None:  # list results are wrapped as {"result": [...]}
                return data["result"] if set(data) == {"result"} else data
            parsed = [json.loads(c.text) for c in res.content]  # plain `dict` tools carry no structured block
            return parsed[0] if len(parsed) == 1 else parsed

        print("health          :", await call("health"))
        low = await call("list_products", low_stock_only=True)
        print("low stock       :", [p["name"] for p in low])
        print("audits          :", (await call("run_audits"))["total_new"], "new findings")
        alerts = await call("list_alerts", status="open")
        print("top alert       :", alerts[0]["severity"], "-", alerts[0]["title"])
        deal = await call("create_quick_deal", order_type="sale_invoice", partner_name="MCP Test Buyer",
                          product_name="Denim Jeans", quantity=5, unit_price=1500)
        print("quick deal      :", deal)
        print("trace batch     :", (await call("trace_batch", batch_serial_number="BATCH-PROD-002"))["remaining"], "left")
        print("ops digest      :", (await call("run_operations"))["digest"].splitlines()[0])
        print("MCP SMOKE TEST PASSED")


asyncio.run(main())
