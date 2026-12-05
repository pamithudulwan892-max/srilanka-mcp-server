# connects to the server over stdio like Claude Desktop does, and checks every tool
# run: python tests/test_server.py   (no API key needed)
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    fails += not ok


def payload(res):
    if getattr(res, "structured_content", None):
        return res.structured_content.get("result", res.structured_content)
    text = "".join(c.text for c in res.content if getattr(c, "type", "") == "text")
    try:
        return json.loads(text)
    except Exception:
        return text


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")], cwd=str(ROOT))
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name: t for t in (await s.list_tools()).tools}
            check("lists 7 tools", len(tools) == 7, ", ".join(sorted(tools)))
            check("all tools marked read-only",
                  all(t.annotations and t.annotations.read_only_hint for t in tools.values()))

            res = payload(await s.call_tool("dengue_cases", {"year_from": 2019, "year_to": 2019}))
            check("national dengue 2019 = 94,780", res["total_cases"] == 94780, res["total_cases"])

            res = payload(await s.call_tool("dengue_cases", {"district": "colombo", "year_from": 2023,
                                                             "year_to": 2023}))
            check("Colombo 2023 = 12,934 (lowercase name works)", res["total_cases"] == 12934, res["total_cases"])

            res = payload(await s.call_tool("dengue_cases", {"district": "Moneragala", "year_from": 2024,
                                                             "year_to": 2024}))
            check("alias Moneragala -> Monaragala", res["area"] == "Monaragala", res["area"])

            res = payload(await s.call_tool("rank_districts", {"metric": "dengue_cases", "year": 2026, "top_n": 3}))
            check("top 3 dengue 2026 starts with Colombo", res["rows"][0]["district"] == "Colombo",
                  [x["district"] for x in res["rows"]])

            res = payload(await s.call_tool("dengue_forecast", {"district": "Matale"}))
            check("forecast for Matale is High risk", res["result"]["risk"] == "High", res["result"])

            res = payload(await s.call_tool("food_price_trend", {"commodity": "coconut", "year_from": 2022,
                                                                 "year_to": 2025}))
            plain = [x["year"] for x in res["rows"] if x["commodity"] == "Coconut"]
            check("'coconut' finds every coconut item, plain Coconut has 2022-2025",
                  "Coconut" in res["commodities"] and plain == [2022, 2023, 2024, 2025], (res["commodities"], plain))

            res = payload(await s.call_tool("list_commodities", {}))
            check("list_commodities returns many items", len(res["commodities"]) > 30, len(res["commodities"]))

            res = payload(await s.call_tool("run_sql", {"query": "SELECT COUNT(*) AS n FROM markets"}))
            check("run_sql counts 44 markets", res["rows"][0]["n"] == 44, res["rows"])

            guide = payload(await s.call_tool("get_data_guide", {}))
            check("data guide returned", "dengue_cases" in str(guide))

            # errors should be helpful and should never change data
            for name, args, want in [
                ("dengue_cases", {"district": "Atlantis"}, "Valid districts"),
                ("food_price_trend", {"commodity": "pizza"}, "list_commodities"),
                ("run_sql", {"query": "DROP TABLE markets"}, "Only SELECT"),
                ("run_sql", {"query": "SELECT 1; DELETE FROM markets"}, "one statement"),
                ("run_sql", {"query": "SELECT * FROM read_csv('C:/Windows/win.ini')"}, "SQL error"),
            ]:
                res = await s.call_tool(name, args)
                text = "".join(c.text for c in res.content if getattr(c, "type", "") == "text")
                check(f"{name} {args} is refused with a helpful error", res.is_error and want in text, text[:90])

            res = payload(await s.call_tool("run_sql", {"query": "SELECT COUNT(*) AS n FROM markets"}))
            check("data unchanged after the bad calls", res["rows"][0]["n"] == 44)

            prompts = [p.name for p in (await s.list_prompts()).prompts]
            check("district_briefing prompt available", "district_briefing" in prompts, prompts)
            resources = [str(x.uri) for x in (await s.list_resources()).resources]
            check("data guide resource available", "srilanka://data-guide" in resources, resources)

    print("\nall server tests passed" if not fails else f"\n{fails} server tests FAILED")
    sys.exit(1 if fails else 0)


asyncio.run(main())
