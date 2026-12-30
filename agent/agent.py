import asyncio,json,os,sys
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import TypedDict

import socketio
import uvicorn
import json_repair
from json_repair import repair_json
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp_types import ListToolsResult, Tool, TextContent
from openai import AsyncOpenAI

from agent.config import ALLOWED_TOOLS, MAX_TOOL_OUTPUT, SYSTEM_PROMPT, MAX_STEPS, MODEL, API_KEY, BASE_URL, \
    PATH, EVALUATE_PROMPT, EVALUATION_USER_PROMPT, USER_PROMPT_TEMPLATE, PANEL_SUMMARY


@dataclass
class AgentAuditChat:
    input:str
    output:str
@dataclass
class AgentAudit:
    jd:str=""
    resume:str=""
    plan:str=""
    chats:list[AgentAuditChat]=field(default_factory=list)
    eval:str=""
save_id = datetime.now().strftime("%Y_%m_%d_%H_%M_%S")
resume_content=Path("/Users/sunxin/PycharmProjects/DeskMate/resume").read_text(encoding="utf-8")
jd_content=Path("/Users/sunxin/PycharmProjects/DeskMate/jd").read_text(encoding="utf-8")
system_prompt=SYSTEM_PROMPT.format(resume=resume_content,jd=jd_content,panel=PANEL_SUMMARY)
user_prompt=USER_PROMPT_TEMPLATE
sio=socketio.AsyncServer(async_mode="asgi")
app=socketio.ASGIApp(sio)
session:ClientSession
llm:AsyncOpenAI
audit=AgentAudit(resume=resume_content,jd=jd_content)
@sio.event
async def connect(sid:str,environ,auth):
    print(f"connected to {sid}")
@sio.on("prepare_plan")
async def prepare_plan(sid:str):
    global save_id
    save_id = datetime.now().strftime("%Y_%m_%d_%H_%M_%S")
    asyncio.create_task(agent_loop(session, llm, user_prompt))
@sio.on("transcript")
async def transcript(sid:str,data):
    audit.chats.append(AgentAuditChat(input=data["input"],output=data["output"]))
    json.dump(asdict(audit), open(Path(f'agent/save/{save_id}.json'), 'w'), ensure_ascii=False, indent=2)
@sio.on("end_interview")
async def end_interview(sid:str):
    print("end_interview")
    messages: list[dict] = [
        {"role": "system", "content": EVALUATE_PROMPT},
        {"role": "user", "content": EVALUATION_USER_PROMPT.format(data=json.dumps(asdict(audit)))}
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
    json.dump(asdict(audit), open(Path(f'agent/save/{save_id}.json'), 'w'), ensure_ascii=False, indent=2)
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
    args=json.loads(args_str)
    result=await session.call_tool(name,args)
    text="\n".join(c.text for c in result.content if isinstance(c,TextContent))
    if result.is_error:
        text="Error:"+text
    if len(text)>MAX_TOOL_OUTPUT:
        text=text[:MAX_TOOL_OUTPUT]+"\n[truncated]"
    return {
            "id":id,
            "content":text,
        }

async def agent_loop(session:ClientSession,llm:AsyncOpenAI,task:str):
    answer=""
    tools=mcp_tools_to_openai((await session.list_tools()).tools)
    messages:list[dict]=[
        {"role":"system","content":system_prompt},
        {"role":"user","content":task},
    ]
    for step in range(MAX_STEPS):
        resp=await llm.chat.completions.create(model=MODEL,messages=messages,tools=tools)
        msg=resp.choices[0].message
        print(f"[step {step}]: tokens={resp.usage.total_tokens if resp.usage else '?'} tool_calls={[tc.function.name for tc in msg.tool_calls or []]} tool_calls_arguments={[tc.function.arguments for tc in msg.tool_calls or []]}")
        if not msg.tool_calls:
            answer=msg.content
            break
        messages.append({
            "role":"assistant",
            "content":msg.content,
            "tool_calls":[i.model_dump() for i in msg.tool_calls],
        })
        pending_list=[]
        for tool_call in msg.tool_calls:
            pending_list.append(call_tool(session,tool_call.id,tool_call.function.name,tool_call.function.arguments))
        if len(pending_list)>0:
            results:tuple[CallToolResult]=await asyncio.gather(*pending_list)
            for result in results:
                messages.append({
                    "role": "tool",
                    "tool_call_id": result["id"],
                    "content": result["content"],
                })
    if answer:
        answer=answer[answer.find("{"):answer.rfind("}")+1]
        answer=repair_json(answer)
        print(answer)
        audit.plan= answer
        await sio.emit("plan",answer)
    else:
        print("Maximum number of attempts exceeded")

async def init():
    global llm,session
    llm=AsyncOpenAI(api_key=API_KEY,base_url=BASE_URL)
    server=StdioServerParameters(command="npx",args=["-y","@modelcontextprotocol/server-filesystem",PATH])
    async with stdio_client(server) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            config = uvicorn.Config(app, host="127.0.0.1", port=5001)
            await uvicorn.Server(config).serve()

def start():
    asyncio.run(init())