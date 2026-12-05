# MCP server with tools for Sri Lankan public data:
# dengue cases and forecasts, weather, and World Food Programme food prices.
# run:  python server.py            (stdio, for Claude Desktop / Cursor / VS Code)
#       python server.py --http     (streamable HTTP on port 8000)
import re
import sys
import threading
from pathlib import Path
from typing import Literal

import duckdb
import pandas as pd
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

HERE = Path(__file__).parent
DB = HERE / "data" / "srilanka.duckdb"
FORECAST = HERE / "data" / "dengue_forecast.csv"
MAX_ROWS = 200
TIMEOUT_S = 10

mcp = MCPServer("srilanka-data", instructions=(
    "Tools for Sri Lankan public data: weekly dengue cases per district (late 2006 to Sept 2026), "
    "a 4-week dengue forecast, weekly weather per district, and monthly food prices in 44 markets "
    "(2004 to Sept 2025). Prefer the specific tools; use run_sql only when none of them fits. "
    "Always mention the data source and period in answers."))

_con = duckdb.connect(str(DB), read_only=True)
_con.execute("SET enable_external_access = false").fetchall()
_lock = threading.Lock()

DISTRICTS = [r[0] for r in _con.execute("SELECT district FROM districts ORDER BY district").fetchall()]
ALIASES = {"nuwaraeliya": "Nuwara Eliya", "hambanthota": "Hambantota", "moneragala": "Monaragala",
           "mullattivu": "Mullaitivu", "kalmune": "Kalmunai"}
FORECAST_NAMES = {"NuwaraEliya": "Nuwara Eliya", "Hambanthota": "Hambantota", "Kalmune": "Kalmunai"}


# tool errors are written so the calling model can fix its next call
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def _query(sql, params=None):
    with _lock:
        cur = _con.cursor()
        timer = threading.Timer(TIMEOUT_S, cur.interrupt)
        timer.start()
        try:
            cur.execute(sql, params or [])
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(MAX_ROWS + 1)
        finally:
            timer.cancel()
            cur.close()
    return pd.DataFrame(rows[:MAX_ROWS], columns=cols), len(rows) > MAX_ROWS


def _table(df):
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]) or df[c].map(lambda v: hasattr(v, "isoformat")).any():
            df[c] = df[c].astype(str)
    return df.to_dict(orient="records")


def _district(name):
    if name is None:
        return None
    key = re.sub(r"[^a-z]", "", name.lower().replace("district", ""))
    if key in ALIASES:
        return ALIASES[key]
    for d in DISTRICTS:
        if re.sub(r"[^a-z]", "", d.lower()) == key:
            return d
    raise ToolError(f"Unknown district '{name}'. Valid districts: {', '.join(DISTRICTS)}.")


def _years(year_from, year_to, lo, hi):
    year_from = year_from or lo
    year_to = year_to or hi
    if year_from > year_to:
        raise ToolError("year_from must be less than or equal to year_to.")
    if year_to < lo or year_from > hi:
        raise ToolError(f"This data covers {lo} to {hi}.")
    return max(year_from, lo), min(year_to, hi)


@mcp.tool(annotations=READ_ONLY)
def get_data_guide() -> str:
    """Describe the database: tables, columns, what each field means, the time periods covered and
    the data sources. Call this first if you are unsure which data exists or how to write SQL for run_sql."""
    return (HERE / "data_guide.md").read_text(encoding="utf-8")


@mcp.tool(annotations=READ_ONLY)
def dengue_cases(district: str | None = None, year_from: int | None = None, year_to: int | None = None,
                 group_by: Literal["year", "month", "district"] = "year") -> dict:
    """Reported dengue cases in Sri Lanka from the Epidemiology Unit weekly reports (late 2006 to Sept 2026).

    district: one district name (e.g. 'Colombo', 'Nuwara Eliya'), or leave empty for the whole country.
    year_from / year_to: inclusive range of report years. Leave empty for all years.
    group_by: 'year' for yearly totals, 'month' for monthly totals, 'district' to compare districts
    over the chosen years (ignores the district filter)."""
    d = _district(district)
    y0, y1 = _years(year_from, year_to, 2006, 2026)
    where, params = ["year BETWEEN ? AND ?"], [y0, y1]
    if d and group_by != "district":
        where.append("district = ?")
        params.append(d)
    w = " AND ".join(where)
    if group_by == "year":
        sql = f"SELECT year, SUM(cases) AS cases FROM dengue_cases WHERE {w} GROUP BY year ORDER BY year"
    elif group_by == "month":
        sql = (f"SELECT year, MONTH(week_end) AS month, SUM(cases) AS cases FROM dengue_cases WHERE {w} "
               "GROUP BY year, month ORDER BY year, month")
    else:
        sql = (f"SELECT district, SUM(cases) AS cases FROM dengue_cases WHERE {w} "
               "GROUP BY district ORDER BY cases DESC")
    df, _ = _query(sql, params)
    return {"area": d or "Sri Lanka (all districts)", "years": [y0, y1], "group_by": group_by,
            "total_cases": int(df["cases"].sum()), "rows": _table(df),
            "source": "Epidemiology Unit weekly reports via denguedatahub"}


@mcp.tool(annotations=READ_ONLY)
def dengue_forecast(district: str | None = None) -> dict:
    """Forecast of dengue cases for the next 4 weeks after the latest report week (13 Sept 2026), from a
    Random Forest model trained on 20 years of district cases and weather (about 30% more accurate than
    repeating the last 4 weeks). Risk is 'High' when the forecast is above the district's usual high level
    (75th percentile of 2006-2022). Leave district empty to get all districts sorted by forecast."""
    f = pd.read_csv(FORECAST)
    f["district"] = f["district"].replace(FORECAST_NAMES)
    f["risk"] = f.apply(lambda r: "High" if r.forecast > r.alert_level else
                        ("Rising" if r.forecast > 1.2 * r.last4 else "Normal"), axis=1)
    cols = ["district", "last4", "forecast", "alert_level", "risk"]
    if district:
        d = _district(district)
        row = f[f.district == d]
        if row.empty:
            raise ToolError(f"No forecast for {d}.")
        out = row[cols].iloc[0].to_dict()
    else:
        out = f.sort_values("forecast", ascending=False)[cols].to_dict(orient="records")
    return {"forecast_for": "4 weeks after 2026-09-13", "fields": {
        "last4": "cases in the last 4 reported weeks", "forecast": "forecast cases in the next 4 weeks",
        "alert_level": "the district's usual high level"}, "result": out}


@mcp.tool(annotations=READ_ONLY)
def rank_districts(metric: Literal["dengue_cases", "rainfall_mm", "avg_temperature_c"], year: int,
                   top_n: int = 5, order: Literal["highest", "lowest"] = "highest") -> dict:
    """Rank Sri Lankan districts for one year by total dengue cases, total rainfall (mm) or average
    temperature (C). Use this for 'which district had the most/least ...' questions."""
    _years(year, year, 2006, 2026)
    top_n = max(1, min(top_n, 26))
    direction = "DESC" if order == "highest" else "ASC"
    if metric == "dengue_cases":
        sql = "SELECT district, SUM(cases) AS value FROM dengue_cases WHERE year = ? GROUP BY district"
    elif metric == "rainfall_mm":
        sql = ("SELECT district, ROUND(SUM(rain_mm), 1) AS value FROM weather_weekly "
               "WHERE YEAR(week_end) = ? GROUP BY district")
    else:
        sql = ("SELECT district, ROUND(AVG(avg_temp_c), 2) AS value FROM weather_weekly "
               "WHERE YEAR(week_end) = ? GROUP BY district")
    df, _ = _query(f"{sql} ORDER BY value {direction} LIMIT ?", [year, top_n])
    return {"metric": metric, "year": year, "order": order, "rows": _table(df)}


@mcp.tool(annotations=READ_ONLY)
def list_commodities() -> dict:
    """List the food commodities with prices, their unit, and the years that have retail prices.
    Use this to find the exact commodity name before calling food_price_trend."""
    df, _ = _query("SELECT commodity, ANY_VALUE(unit) AS unit, MIN(YEAR(date)) AS first_year, "
                   "MAX(YEAR(date)) AS last_year, COUNT(*) AS records FROM food_prices "
                   "WHERE price_type = 'Retail' GROUP BY commodity ORDER BY commodity")
    return {"commodities": _table(df)}


@mcp.tool(annotations=READ_ONLY)
def food_price_trend(commodity: str, district: str | None = None, year_from: int | None = None,
                     year_to: int | None = None) -> dict:
    """Average retail food price in Sri Lankan rupees (LKR) per year, from World Food Programme market
    data (2004 to Sept 2025). commodity can be a loose name like 'rice', 'coconut' or 'eggs'; if it matches
    several items they are all returned. district limits it to that district's markets; leave empty for all."""
    matches = [r[0] for r in _con.cursor().execute(
        "SELECT DISTINCT commodity FROM food_prices WHERE commodity ILIKE ? ORDER BY 1",
        [f"%{commodity.strip()}%"]).fetchall()]
    if not matches:
        raise ToolError(f"No commodity matches '{commodity}'. Call list_commodities to see valid names.")
    if len(matches) > 6:
        raise ToolError(f"'{commodity}' matches {len(matches)} items; be more specific. Matches: "
                        f"{', '.join(matches)}.")
    d = _district(district)
    y0, y1 = _years(year_from, year_to, 2004, 2025)
    marks = ",".join("?" * len(matches))
    sql = (f"SELECT p.commodity, YEAR(p.date) AS year, ROUND(AVG(p.price_lkr), 2) AS avg_price_lkr, "
           f"ANY_VALUE(p.unit) AS unit FROM food_prices p JOIN markets m USING (market_id) "
           f"WHERE p.price_type = 'Retail' AND p.commodity IN ({marks}) AND YEAR(p.date) BETWEEN ? AND ?")
    params = [*matches, y0, y1]
    if d:
        sql += " AND m.district = ?"
        params.append(d)
    df, _ = _query(sql + " GROUP BY p.commodity, year ORDER BY p.commodity, year", params)
    if df.empty:
        raise ToolError(f"No retail prices for {', '.join(matches)} in {d or 'Sri Lanka'} for {y0}-{y1}. "
                        "Try another district or year range (list_commodities shows the years).")
    return {"commodities": matches, "area": d or "all markets", "years": [y0, y1], "rows": _table(df),
            "source": "World Food Programme via HDX"}


FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|pragma|install|load|"
                       r"export|import|call|set|reset|checkpoint|vacuum|truncate|grant|revoke)\b", re.I)


@mcp.tool(annotations=READ_ONLY)
def run_sql(query: str) -> dict:
    """Run one read-only SQL SELECT on the DuckDB database (tables: districts, dengue_cases, weather_weekly,
    markets, food_prices). Only use this when no other tool fits. Call get_data_guide first for the schema.
    At most 200 rows are returned and queries stop after 10 seconds."""
    s = query.strip().rstrip(";").strip()
    if ";" in s:
        raise ToolError("Only one statement is allowed.")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise ToolError("Only SELECT (or WITH ... SELECT) queries are allowed.")
    if FORBIDDEN.search(re.sub(r"'[^']*'", "''", s)):
        raise ToolError("The query contains a blocked keyword. This database is read-only.")
    try:
        df, truncated = _query(s)
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(f"SQL error: {str(e).splitlines()[0][:300]}") from e
    return {"row_count": len(df), "truncated": truncated, "rows": _table(df)}


@mcp.resource("srilanka://data-guide")
def data_guide_resource() -> str:
    """The data guide as a resource."""
    return get_data_guide()


@mcp.prompt()
def district_briefing(district: str) -> str:
    """A ready-made prompt for a short dengue and food price briefing on one district."""
    return (f"Write a short briefing on {district}, Sri Lanka. Use dengue_cases for the last 3 years, "
            f"dengue_forecast for the coming 4 weeks, and food_price_trend for rice and coconut in {district} "
            "for 2023-2025. Give the numbers, say where the data comes from, and keep it under 200 words.")


if __name__ == "__main__":
    if "--http" in sys.argv:
        mcp.run(transport="streamable-http")
    else:
        mcp.run()
