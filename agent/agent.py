import asyncio,json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, TypedDict

import socketio
import uvicorn
import json_repair
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp_types import Tool, TextContent
from openai import AsyncOpenAI

from agent.config import ALLOWED_TOOLS, MAX_TOOL_OUTPUT, SYSTEM_PROMPT, MODEL, API_KEY, BASE_URL, \
    EVALUATE_PROMPT, EVALUATION_USER_PROMPT, PANEL_SUMMARY, PLAN_USER_PROMPT_TEMPLATE, PLAN_REPO_PATHS_TEMPLATE, \
    BRIEF_SYSTEM_PROMPT, BRIEF_USER_PROMPT_TEMPLATE, FINAL_ANSWER_NUDGE, BRIEF_MAX_STEPS, PLAN_MAX_STEPS, \
    BRIEF_CONCURRENCY, REPOS_DIR, BRIEF_DIR, SAVE_DIR
from agent.repos import RepoError, RepoRef, parse_repo, remote_head, checkout, load_brief, save_brief


@dataclass
class AgentAuditChat:
    input:str
    output:str
@dataclass
class AgentAudit:
    jd:str=""
    resume:str=""
    repos:list[dict]=field(default_factory=list)
    plan:str=""
    chats:list[AgentAuditChat]=field(default_factory=list)
    eval:str=""
save_id:str=""
sio=socketio.AsyncServer(async_mode="asgi")
app=socketio.ASGIApp(sio)
session:ClientSession
llm:AsyncOpenAI
audit:AgentAudit=AgentAudit()
plan_task:asyncio.Task|None=None

def save_audit():
    if not save_id:
        return
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    with open(SAVE_DIR / f"{save_id}.json", "w", encoding="utf-8") as f:
        json.dump(asdict(audit), f, ensure_ascii=False, indent=2)

async def progress(msg:str):
    print(f"[plan] {msg}")
    await sio.emit("plan_progress", msg)

@sio.event
async def connect(sid:str,environ,auth):
    print(f"connected to {sid}")
@sio.on("prepare_plan")
async def prepare_plan(sid:str, data:dict|None=None):
    global save_id,audit,plan_task
    data = data or {}
    save_id = datetime.now().strftime("%Y_%m_%d_%H_%M_%S")
    audit = AgentAudit(resume=data.get("resume", ""), jd=data.get("jd", ""), repos=data.get("repos", []))
    if plan_task and not plan_task.done():
        plan_task.cancel()
    plan_task = asyncio.create_task(build_plan(audit.resume, audit.jd, audit.repos))
@sio.on("cancel_plan")
async def cancel_plan(sid:str):
    if plan_task and not plan_task.done():
        plan_task.cancel()
@sio.on("transcript")
async def transcript(sid:str,data):
    audit.chats.append(AgentAuditChat(input=data["input"],output=data["output"]))
    save_audit()
@sio.on("end_interview")
async def end_interview(sid:str):
    print("end_interview")
    messages: list[dict] = [
        {"role": "system", "content": EVALUATE_PROMPT},
        {"role": "user", "content": EVALUATION_USER_PROMPT.format(data=json.dumps(asdict(audit), ensure_ascii=False))}
    ]
    stream = await llm.chat.completions.create(model=MODEL, messages=messages,stream=True)
    result=""
    try:
        async for chunk in stream:
            if not chunk.choices or not (d := chunk.choices[0].delta.content):
                continue
            result += d
            await sio.emit("evaluation", result)
    finally:
        await stream.close()
        await sio.emit("done")
    print(result)
    audit.eval=result
    save_audit()
class CallToolResult(TypedDict):
    id:str
    content:str
def mcp_tools_to_openai(tools: list[Tool]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.input_schema
            }
        }
        for t in tools
        if t.name in ALLOWED_TOOLS
    ]


async def call_tool(session:ClientSession,id:str,name:str,args_str)->CallToolResult:
    if name not in ALLOWED_TOOLS:
        return {
            "id":id,
            "content":f"Error: tool '{name}' is not allowed.",
        }
    try:
        args=json.loads(args_str or "{}")
        result=await session.call_tool(name,args)
    except Exception as e:
        return {"id": id, "content": f"Error: {e}"}
    text="\n".join(c.text for c in result.content if isinstance(c,TextContent))
    if result.is_error:
        text="Error:"+text
    if len(text)>MAX_TOOL_OUTPUT:
        text=text[:MAX_TOOL_OUTPUT]+"\n[truncated]"
    return {
            "id":id,
            "content":text,
        }

async def run_agent(system:str, task:str, max_steps:int, label:str) -> str:
    """Tool-using loop. When the steps run out, asks once more for the final answer without tools."""
    tools=mcp_tools_to_openai((await session.list_tools()).tools)
    messages:list[dict]=[
        {"role":"system","content":system},
        {"role":"user","content":task},
    ]
    for step in range(max_steps):
        resp=await llm.chat.completions.create(model=MODEL,messages=messages,tools=tools)
        msg=resp.choices[0].message
        print(f"[{label} step {step}]: tokens={resp.usage.total_tokens if resp.usage else '?'} tool_calls={[tc.function.name for tc in msg.tool_calls or []]} tool_calls_arguments={[tc.function.arguments for tc in msg.tool_calls or []]}")
        if not msg.tool_calls:
            return msg.content or ""
        messages.append({
            "role":"assistant",
            "content":msg.content,
            "tool_calls":[i.model_dump() for i in msg.tool_calls],
        })
        results:list[CallToolResult]=await asyncio.gather(*[
            call_tool(session,tc.id,tc.function.name,tc.function.arguments) for tc in msg.tool_calls])
        for result in results:
            messages.append({
                "role": "tool",
                "tool_call_id": result["id"],
                "content": result["content"],
            })
    messages.append({"role":"user","content":FINAL_ANSWER_NUDGE})
    resp=await llm.chat.completions.create(model=MODEL,messages=messages,tools=tools,tool_choice="none")
    return resp.choices[0].message.content or ""

def extract_json(text:str) -> Any:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json_repair.loads(text[start:end+1])
    except Exception:
        return None

def valid_plan(plan:Any) -> bool:
    if not isinstance(plan, dict) or not isinstance(plan.get("segments"), list) or not plan["segments"]:
        return False
    return all(isinstance(s, dict) and s.get("type") and isinstance(s.get("slots"), list) and s["slots"]
               for s in plan["segments"])

async def repo_brief(ref:RepoRef, sem:asyncio.Semaphore) -> tuple[dict, str] | None:
    """Brief for the repository's latest commit: from the cache, or by reading the code once."""
    try:
        sha = await remote_head(ref)
    except RepoError as e:
        await progress(f"{ref.name}: {e}, skipped")
        return None
    brief = load_brief(ref, sha)
    if brief:
        await progress(f"{ref.name}: unchanged since last time, using the saved notes")
        return brief, sha
    async with sem:
        try:
            await progress(f"{ref.name}: downloading the latest code")
            sha = await checkout(ref, sha)
        except RepoError as e:
            await progress(f"{ref.name}: {e}, skipped")
            return None
        brief = load_brief(ref, sha)
        if brief:
            return brief, sha
        await progress(f"{ref.name}: reading the code")
        for attempt in range(2):
            answer = await run_agent(BRIEF_SYSTEM_PROMPT,
                                     BRIEF_USER_PROMPT_TEMPLATE.format(name=ref.name, url=ref.url, path=ref.path),
                                     BRIEF_MAX_STEPS, f"brief {ref.key}")
            brief = extract_json(answer)
            if isinstance(brief, dict) and brief.get("summary"):
                save_brief(ref, sha, brief)
                return brief, sha
            print(f"[brief {ref.key}] attempt {attempt+1}: no usable JSON")
        await progress(f"{ref.name}: could not summarise the code, skipped")
        return None

async def build_plan(resume:str, jd:str, repos:list[dict]):
    try:
        refs:list[RepoRef] = []
        for r in repos:
            try:
                refs.append(parse_repo(r.get("url", ""), r.get("name", "")))
            except RepoError as e:
                await progress(str(e))
        sem = asyncio.Semaphore(BRIEF_CONCURRENCY)
        results = await asyncio.gather(*[repo_brief(ref, sem) for ref in refs])
        briefs, paths = [], []
        for ref, res in zip(refs, results):
            if not res:
                continue
            brief, sha = res
            brief = {**brief, "name": ref.name}   # the name typed on the page wins over a cached one
            briefs.append(brief)
            audit_repo = next((r for r in audit.repos if r.get("url") and parse_repo_safe(r["url"]) == ref.key), None)
            if audit_repo is not None:
                audit_repo["commit"] = sha
            if ref.path.is_dir():
                paths.append(f"- {ref.name}: {ref.path}")
        await progress("writing the interview plan")
        system = SYSTEM_PROMPT.format(resume=resume, jd=jd, panel=PANEL_SUMMARY,
                                      briefs=json.dumps(briefs, ensure_ascii=False, indent=1) if briefs else "(none)")
        task = PLAN_USER_PROMPT_TEMPLATE.format(
            repo_paths=PLAN_REPO_PATHS_TEMPLATE.format(paths="\n".join(paths)) if paths else "")
        for attempt in range(2):
            answer = await run_agent(system, task, PLAN_MAX_STEPS, "plan")
            plan = extract_json(answer)
            if valid_plan(plan):
                audit.plan = json.dumps(plan, ensure_ascii=False)
                save_audit()
                print(audit.plan)
                await sio.emit("plan", audit.plan)
                return
            print(f"[plan] attempt {attempt+1}: no usable plan")
        await sio.emit("plan_error", "could not generate an interview plan")
    except asyncio.CancelledError:
        print("[plan] cancelled")
        raise
    except Exception as e:
        print(f"[plan] failed: {e!r}")
        await sio.emit("plan_error", f"plan generation failed: {e}")

def parse_repo_safe(url:str) -> str:
    try:
        return parse_repo(url).key
    except RepoError:
        return ""

async def init():
    global llm,session
    llm=AsyncOpenAI(api_key=API_KEY,base_url=BASE_URL)
    REPOS_DIR.mkdir(parents=True, exist_ok=True)
    BRIEF_DIR.mkdir(parents=True, exist_ok=True)
    # The filesystem server only ever sees the checked-out repositories, and only read tools are exposed.
    server=StdioServerParameters(command="npx",args=["-y","@modelcontextprotocol/server-filesystem",str(REPOS_DIR)])
    async with stdio_client(server) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            config = uvicorn.Config(app, host="127.0.0.1", port=5001)
            await uvicorn.Server(config).serve()

def start():
    asyncio.run(init())
