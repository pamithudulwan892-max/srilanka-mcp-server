# tool-use (trajectory) evaluation: Gemini connects to the MCP server like an AI assistant would,
# answers 30 questions, and every tool call is recorded and scored.
# two designs are compared: all 7 specialised tools vs only run_sql + get_data_guide.
# usage: python evaluate.py [--resume] [--chart-only]
import asyncio
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()
ROOT = Path(__file__).parent
CASES = json.loads((ROOT / "eval" / "cases.json").read_text())
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
MAX_STEPS = 6
DESIGNS = {"specialised": None, "sql_only": {"run_sql", "get_data_guide"}}
SYSTEM = ("You are an assistant with tools for Sri Lankan public data. Use the tools to answer; never guess "
          "numbers. Give a short final answer with the key numbers.")


def gemini(contents, tools):
    body = json.dumps({"systemInstruction": {"parts": [{"text": SYSTEM}]}, "contents": contents,
                       "tools": [{"functionDeclarations": tools}],
                       "generationConfig": {"temperature": 0, "thinkingConfig": {"thinkingLevel": "low"}}}).encode()
    for attempt in range(6):
        req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json",
                                                              "x-goog-api-key": os.environ["GEMINI_API_KEY"]})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)["candidates"][0]["content"]
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="ignore")
            if e.code in (429, 500, 503) and attempt < 5:
                m = re.search(r'"retryDelay":\s*"(\d+)', msg)
                time.sleep((int(m.group(1)) + 1 if m else 2 ** attempt * 3) + random.random())
                continue
            raise RuntimeError(f"Gemini {e.code}: {msg[:200]}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 5:
                time.sleep(2 ** attempt * 2)
                continue
            raise


def result_payload(res):
    if getattr(res, "structured_content", None):
        return res.structured_content
    return {"text": "".join(c.text for c in res.content if getattr(c, "type", "") == "text")}


async def run_case(session, tools, case):
    contents = [{"role": "user", "parts": [{"text": case["question"]}]}]
    calls, t0 = [], time.time()
    for _ in range(MAX_STEPS):
        content = await asyncio.to_thread(gemini, contents, tools)
        contents.append(content)  # keeps thought signatures, which Gemini needs for multi-step tool use
        fcs = [p["functionCall"] for p in content.get("parts", []) if "functionCall" in p]
        if not fcs:
            answer = "".join(p.get("text", "") for p in content.get("parts", []) if not p.get("thought"))
            return calls, answer, round(time.time() - t0, 2)
        responses = []
        for fc in fcs:
            res = await session.call_tool(fc["name"], fc.get("args", {}))
            calls.append({"tool": fc["name"], "args": fc.get("args", {}), "error": bool(res.is_error)})
            responses.append({"functionResponse": {"name": fc["name"], "response": result_payload(res)}})
        contents.append({"role": "user", "parts": responses})
    return calls, "(stopped: too many steps)", round(time.time() - t0, 2)


def score(case, calls, answer):
    norm = answer.replace(",", "").lower()
    hits = [a for a in case["answer"] if a.lower() in norm]
    if case.get("all"):
        correct = len(hits) == len(case["answer"])
    else:
        correct = len(hits) >= case.get("min_hits", 1)
    first = calls[0]["tool"] if calls else None
    return {"correct": correct, "first_tool": first, "right_first_tool": first in case["tools"],
            "steps": len(calls), "tool_errors": sum(c["error"] for c in calls)}


async def evaluate():
    detail_path = ROOT / "eval" / "results_detail.json"
    done = json.loads(detail_path.read_text()) if "--resume" in sys.argv and detail_path.exists() else []
    done_keys = {(d["design"], d["id"]) for d in done if not d.get("failed")}
    rows = [d for d in done if not d.get("failed")]
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")], cwd=str(ROOT))
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            all_tools = (await session.list_tools()).tools
            for design, allowed in DESIGNS.items():
                tools = [{"name": t.name, "description": t.description, "parametersJsonSchema": t.input_schema}
                         for t in all_tools if allowed is None or t.name in allowed]
                for case in CASES:
                    if (design, case["id"]) in done_keys:
                        continue
                    try:
                        calls, answer, secs = await run_case(session, tools, case)
                        row = {"design": design, "id": case["id"], "question": case["question"], "calls": calls,
                               "answer": answer, "seconds": secs, **score(case, calls, answer)}
                    except Exception as e:
                        row = {"design": design, "id": case["id"], "failed": True, "error": str(e)[:200]}
                    rows.append(row)
                    detail_path.write_text(json.dumps(rows, indent=1, default=str))
                    print(design, case["id"], "OK " if row.get("correct") else "BAD",
                          [c["tool"] for c in row.get("calls", [])], row.get("error", ""))
                    await asyncio.sleep(1)
    return rows


def summarise(rows):
    summary = {"model": MODEL, "n_cases": len(CASES), "designs": {}}
    for design in DESIGNS:
        rs = [r for r in rows if r["design"] == design and not r.get("failed")]
        if not rs:
            continue
        n = len(rs)
        summary["designs"][design] = {
            "answered": n,
            "task_success": round(sum(r["correct"] for r in rs) / n, 3),
            "right_first_tool": round(sum(r["right_first_tool"] for r in rs) / n, 3) if design == "specialised" else None,
            "avg_tool_calls": round(sum(r["steps"] for r in rs) / n, 2),
            "avg_seconds": round(sum(r["seconds"] for r in rs) / n, 2),
            "tool_errors": sum(r["tool_errors"] for r in rs),
            "failed_runs": len([r for r in rows if r["design"] == design and r.get("failed")]),
        }
    (ROOT / "eval" / "results.json").write_text(json.dumps(summary, indent=2))
    return summary


def make_chart(summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    d = summary["designs"]
    names = {"specialised": "7 specialised tools", "sql_only": "SQL tool only"}
    keys = [k for k in ["specialised", "sql_only"] if k in d]
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.4))
    for ax, (metric, label) in zip(axes, [("task_success", "Correct answers (%)"),
                                          ("avg_tool_calls", "Tool calls per question"),
                                          ("avg_seconds", "Seconds per question")]):
        vals = [d[k][metric] * (100 if metric == "task_success" else 1) for k in keys]
        bars = ax.bar([names[k] for k in keys], vals, color=["#2E86AB", "#A23B72"][:len(keys)])
        ax.bar_label(bars, fmt="%.0f" if metric == "task_success" else "%.1f")
        ax.set_title(label, fontsize=10)
        ax.tick_params(axis="x", labelsize=8)
        ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle(f"MCP tool-use evaluation, {summary['n_cases']} questions ({summary['model']})", fontsize=11)
    fig.tight_layout()
    Path(ROOT / "assets").mkdir(exist_ok=True)
    fig.savefig(ROOT / "assets" / "eval_results.png", dpi=150)


if __name__ == "__main__":
    if "--chart-only" in sys.argv:
        make_chart(json.loads((ROOT / "eval" / "results.json").read_text()))
        sys.exit()
    rows = asyncio.run(evaluate())
    s = summarise(rows)
    make_chart(s)
    print(json.dumps(s, indent=2))
