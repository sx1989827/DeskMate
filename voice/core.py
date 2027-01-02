import json
import os
import queue
import asyncio
import threading
import time
from pathlib import Path

import numpy as np
import uvicorn

from agent.config import B_NAME, A_NAME, PROFILE_PATH, PROJECT_ROOT
from voice.config import MODEL, OUT_RATE, IN_RATE, IN_BLOCK, VOICE_THRESHOLD, \
    WARMUP_PROMPT_TEMPLATE, SPEAKER_B, SPEAKER_A, CLOSING_PROMPT_TEMPLATE, WARMUP_START_CUE, \
     SLOT_PROMPT_TEMPLATE, PERSONAS, NAMES, ROLES, SCENARIO_LINE_TEMPLATE, FIRST_SPEAKER_RULE, \
    SECOND_SPEAKER_RULE, TRANSCRIPT_MESSAGE_TEMPLATE, TRANSCRIPT_LINE_TEMPLATE, SLOT_CUE, BRANCH_HINT_TEMPLATE, VOICES, \
    END_INTERVIEW_DESCRIPTION, WARMUP_DONE_DESCRIPTION, SLOT_DONE_DESCRIPTION
import janus
import socketio
from voice.profile import ProfileStore, Profile
from voice.part_end import fallback_reason, is_substantive
from voice.auth import AuthMiddleware
from voice.util import util, EventType, Plan, Segment, CallTool, CallToolParameters
from voice.vad import Vad
from voice.voice_model.gemini_voice_model import GeminiVoiceModel
from voice.voice_model.model import VoiceModel, VoiceModelItem
NOISE_LEVEL = 150

def web_static_files() -> dict | None:
    """With DESKMATE_SERVE_WEB=1 (run.py --prod), serve the built page from this server, so the
    browser, the page and the socket all use one origin and one port."""
    if os.getenv("DESKMATE_SERVE_WEB") != "1":
        return None
    dist = PROJECT_ROOT / "web" / "dist"
    if not (dist / "index.html").is_file():
        print("DESKMATE_SERVE_WEB is set but web/dist is missing; run `npm --prefix web run build`")
        return None
    files: dict = {"/": {"filename": str(dist / "index.html"), "content_type": "text/html"}}
    for p in dist.iterdir():
        if p.name != "index.html":
            files["/" + p.name] = str(p) + ("/" if p.is_dir() else "")
    return files

class Core:
    def __init__(self):
        self._in_q = janus.Queue()
        self._out_q = janus.Queue()
        self._last_activity = time.time()
        self._active=False
        self._stop_event = asyncio.Event()
        self._vad=Vad()
        self._input_text_list=[]
        self._output_text_list=[]
        self._need_switch=False
        self._sio=socketio.AsyncClient()
        self._sio.on("plan",self._socket_plan)
        self._sio.on("evaluation",self._on_evaluation)
        self._sio.on("done", self._on_done)
        self._sio.on("plan_progress", self._on_plan_progress)
        self._sio.on("plan_error", self._on_plan_error)
        self._profile_store = ProfileStore(PROFILE_PATH)
        self._session_profile: Profile | None = None
        self._seed_content=""
        self._noise = (np.random.default_rng().standard_normal(OUT_RATE * 10) * NOISE_LEVEL).astype(np.float32)
        self._noise_pos = 0
        self._sio_server = socketio.AsyncServer(async_mode="asgi",cors_allowed_origins="*")
        self._io_server = AuthMiddleware.from_env(socketio.ASGIApp(self._sio_server, static_files=web_static_files()))
        self._sio_server.on("start_interview",self._on_start_interview)
        self._sio_server.on("audio_in", self._on_audio_in)
        self._sio_server.on("playback_done", self._on_playback_done)
        self._sio_server.on("disconnect",self._on_disconnect)
        self._sio_server.on("get_profile", self._on_get_profile)
        self._sio_server.on("save_profile", self._on_save_profile)
        self._sid=""
        self._utt = 0
        self._played = {}
        self._plan_segment_list:list[Segment] = []
        self._plan_segment_index=0
        self._plan_slot_index=0
        self._current_speaker_name=""
        self._back_ready=asyncio.Event()
        self._switching = False
        self._reset_part_state()
    def _reset_part_state(self):
        # What the connection that is speaking right now is doing.
        self._part_kind = "warmup"          # "warmup" | "slot" | "closing"
        self._part_max_followups: int | None = None
        self._part_turns = 0
        self._part_answers = 0              # substantive candidate answers in this part
        self._end_requested = False         # this part has already been ended (tool call or fallback)
        # Prepared by _calculate_slot_prompt for the back connection; applied on switch.
        self._next_kind = "slot"
        self._next_max_followups: int | None = None
    def _calculate_slot_prompt(self)->tuple[str,str,str,bool]:
        if self._plan_segment_index==len(self._plan_segment_list):
            return "","","",True
        segment=self._plan_segment_list[self._plan_segment_index]
        slots=segment["slots"]
        if segment["type"]=="closing":
            prompt=CLOSING_PROMPT_TEMPLATE
            voice_name = SPEAKER_B
            self._plan_slot_index = 0
            self._plan_segment_index +=1
            speaker_name=B_NAME
            self._next_kind = "closing"
            self._next_max_followups = None
        else:
            slot = slots[self._plan_slot_index]
            speaker = slot["speaker"]
            voice_name = VOICES[speaker]
            another_speaker = "B" if speaker == "A" else "A"
            speaker_name = NAMES[speaker]
            if self._plan_slot_index==0:
                scenario_setup = segment["scenario_setup"]
                scenario_line = SCENARIO_LINE_TEMPLATE.format(scenario_setup=scenario_setup)
                position_rule = FIRST_SPEAKER_RULE.format(scenario_line=scenario_line if scenario_setup else "",
                                                          opening_question=slot["opening_question"])
            else:
                position_rule = SECOND_SPEAKER_RULE.format(other_name=NAMES[another_speaker],
                                                           opening_question=slot["opening_question"])
            prompt = SLOT_PROMPT_TEMPLATE.format(persona=PERSONAS[speaker], other_name=NAMES[another_speaker],
                                                 other_role=ROLES[another_speaker], anchor=segment["anchor"],
                                                 goal=segment["goal"], angle=slot["angle"],
                                                 must_cover="\n".join([f"- {item}" for item in slot["must_cover"]]),
                                                 max_followups=slot["max_followups"], position_rule=position_rule,
                                                 branch_hint=BRANCH_HINT_TEMPLATE.format(branch_hint=slot.get("branch_hint", "")),name=NAMES[speaker])
            self._next_kind = "slot"
            self._next_max_followups = int(slot.get("max_followups", 2) or 0)
            if self._plan_slot_index==0:
                self._plan_slot_index=1
            else:
                self._plan_slot_index = 0
                self._plan_segment_index += 1
        return prompt,voice_name,speaker_name,False
    async def _on_playback_done(self, sid, data):
        ev = self._played.pop(data["utt"], None)
        if ev:
            ev.set()

    async def _wait_played(self, utt, timeout=30):
        ev = self._played.get(utt)
        if ev:
            try:
                await asyncio.wait_for(ev.wait(), timeout)
            except asyncio.TimeoutError:
                self._played.pop(utt, None)

    async def _web_sender(self):
        while True:
            event, payload = await self._out_q.async_q.get()
            if self._sid:
                await self._sio_server.emit(event, payload, to=self._sid)
    async def _on_audio_in(self, sid, data: bytes):
        if not self._active or self._switching:
            return
        self._vad.put_data(data)
        try:
            self._in_q.async_q.put_nowait(data)
        except asyncio.QueueFull:
            pass
    async def _on_get_profile(self, sid, data=None):
        return self._profile_store.load()
    async def _on_save_profile(self, sid, data=None):
        try:
            return {"ok": True, "profile": self._profile_store.save(data)}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
    async def _on_start_interview(self, sid, data=None):
        if self._active:
            return
        profile = self._profile_store.load()
        error = ""
        if not profile["resume"].strip() or not profile["jd"].strip():
            error = "Please fill in your resume and the job description first."
        elif not self._sio.connected:
            error = "The planning agent is not running. Start run_agent.py and try again."
        if error:
            await self._sio_server.emit("plan_error", error, to=sid)
            return
        self._sid = sid
        self._session_profile = profile
        self._seed_content = WARMUP_START_CUE
        await self._sio.emit("prepare_plan", {
            "resume": profile["resume"],
            "jd": profile["jd"],
            "repos": [r for r in profile["repos"] if r["enabled"]],
        })
        self.start_conversation()
    async def _on_plan_progress(self, msg: str):
        if self._active:
            self._out_q.async_q.put_nowait(("plan_progress", {"msg": msg}))
    async def _on_plan_error(self, msg: str):
        if not self._active:
            return
        self._out_q.async_q.put_nowait(("plan_error", {"msg": msg}))
        self.stop_conversation()
    async def _cancel_plan(self):
        if self._sio.connected:
            try:
                await self._sio.emit("cancel_plan")
            except Exception as e:
                print(f"cancel_plan failed: {e}")
    async def _on_evaluation(self,data:str):
        if self._active:
            return
        self._out_q.async_q.put_nowait(("evaluation", {"data": data}))
    async def _on_done(self):
        if self._active:
            return
        self._out_q.async_q.put_nowait(("done", {}))
    async def _socket_plan(self,data:str):
        if not self._active:
            return
        plan:Plan=json.loads(data)
        self._plan_segment_list=plan["segments"]
        prompt,speaker,name,_=self._calculate_slot_prompt()
        self._client.update_config(prompt,speaker,{"name":name},[
            CallTool(
                name="end_interview",
                description=END_INTERVIEW_DESCRIPTION,
                parameters=CallToolParameters(
                    properties={
                        "reason": ["candidate_requested"]
                    },
                    required=["reason"]
                )
            ),
            CallTool(
                name="slot_done",
                description=SLOT_DONE_DESCRIPTION,
            )
        ])
        await self._client.start_back()
        self._back_ready.set()
        self._out_q.async_q.put_nowait(("plan_ready", {}))
    async def _send_loop(self):
        while True:
            chunk = await self._in_q.async_q.get()
            try:
                await self._client.send_input(chunk)
            except Exception as e:
                pass
    async def _end_interview(self,reason):
        utt = self._utt
        self._out_q.async_q.put_nowait(("utterance_end", {"utt": utt}))
        await self._wait_played(utt)
        self.stop_conversation()
        await self._sio.emit("end_interview")
    def _recv(self,item:VoiceModelItem):
        if item.input_text:
            self._input_text+=item.input_text
        if item.output_text:
            self._out_text+=item.output_text
        if item.data:
            self._out_q.async_q.put_nowait(("audio_out", {"utt": self._utt, "data": item.data,"speaker":self._current_speaker_name}))
        if item.functions:
            for f in item.functions:
                if f.name=="end_interview":
                    print("end_interview")
                    reason = (f.args or {}).get("reason", "")
                    asyncio.create_task(self._end_interview(reason))
                elif f.name in ("slot_done", "warmup_done"):
                    self._request_end_of_part(f"tool {f.name}")
        self._update_last_activity()
    def _request_end_of_part(self, source: str):
        """The single way a part ends, whether the model called the tool or a fallback fired.
        A second request for the same part is ignored, otherwise _slot_done would run twice
        and the plan cursor would skip a slot."""
        if self._end_requested:
            print(f"end of part ignored ({source}): already requested")
            return
        self._end_requested = True
        print(f"end of {self._part_kind} ({source})")
        if self._part_kind == "warmup":
            self._need_switch = True
        else:
            asyncio.create_task(self._slot_done())
    def _check_fallbacks(self):
        """Called after every interviewer turn, before the switch check."""
        if not self._out_text.strip() or self._end_requested:
            return
        self._part_turns += 1
        if is_substantive(self._input_text):
            self._part_answers += 1
        reason = fallback_reason(self._part_kind, self._out_text, self._part_turns, self._part_max_followups,
                                 self._part_answers)
        if reason:
            self._request_end_of_part(reason)
    async def _slot_done(self):
        prompt, speaker,name,_is_end = self._calculate_slot_prompt()
        if not _is_end:
            self._client.update_config(prompt, speaker,{"name":name},[
                CallTool(
                    name="end_interview",
                    description=END_INTERVIEW_DESCRIPTION,
                    parameters=CallToolParameters(
                        properties={
                            "reason": ["candidate_requested"]
                        },
                        required=["reason"]
                    )
                ),
                CallTool(
                    name="slot_done",
                    description=SLOT_DONE_DESCRIPTION,
                )
            ])
            self._need_switch = True
            self._back_ready.clear()
            await self._client.start_back()
            self._back_ready.set()
        else:
            await self._end_interview("")
    def _update_last_activity(self):
        self._last_activity = time.time()
    async def _receive_loop(self):
        while True:
            self._utt += 1
            utt = self._utt
            self._played[utt] = asyncio.Event()
            self._input_text=""
            self._out_text=""
            error=False
            self._current_speaker_name=self._client.get_metadata()["name"]
            try:
                await self._client.recv(self._recv)
            except Exception as e:
                print(f"recv error: {e}")
                error=True
                await asyncio.sleep(0.1)
                continue
            if not error:
                self._check_fallbacks()
                in_txt=TRANSCRIPT_LINE_TEMPLATE.format(speaker="candidate",text=self._input_text) if self._input_text else ""
                out_txt=TRANSCRIPT_LINE_TEMPLATE.format(speaker=self._current_speaker_name,text=self._out_text) if self._out_text else ""
                self._input_text_list.append(in_txt)
                self._output_text_list.append(out_txt)
                await self._sio.emit("transcript",{"input":in_txt,"output":out_txt})
                self._out_q.async_q.put_nowait(("transcript", {"input": in_txt, "output": out_txt}))
            self._out_q.async_q.put_nowait(("utterance_end", {"utt": utt}))
            await self._wait_played(utt)
            if self._need_switch:
                if self._out_text.rstrip().endswith("?"):
                    continue
                self._switching = True
                prompt=TRANSCRIPT_MESSAGE_TEMPLATE.format(recent="\n".join([item for pair in zip(self._input_text_list, self._output_text_list) for item in pair]))
                await self._back_ready.wait()
                await self._client.seed_back(prompt+"\n\n"+SLOT_CUE,True)
                await self._client.switch()
                self._part_kind = self._next_kind
                self._part_max_followups = self._next_max_followups
                self._part_turns = 0
                self._part_answers = 0
                self._end_requested = False
                self._need_switch = False
                self._switching = False
    async def _runloop(self):
        await self._sio.connect("http://127.0.0.1:5001",retry=True)
        self._run_loop=asyncio.get_running_loop()
        self._stop_conversation_event = asyncio.Event()
        config = uvicorn.Config(self._io_server, host=os.getenv("DESKMATE_HOST", "0.0.0.0"), port=5002)
        serve_task = asyncio.create_task(uvicorn.Server(config).serve())
        conv_task = asyncio.create_task(self._conversation_loop())
        send_task = asyncio.create_task(self._web_sender())
        done, pending = await asyncio.wait({serve_task, conv_task,send_task},
                                           return_when=asyncio.FIRST_COMPLETED)
        self._stop_event.set()
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await self._sio.disconnect()
    def _init_client(self):
        profile = self._session_profile or self._profile_store.load()
        resume_content = profile["resume"]
        jd_content = profile["jd"]
        self._client = GeminiVoiceModel(WARMUP_PROMPT_TEMPLATE.format(resume=resume_content, jd=jd_content), SPEAKER_B,
                                        MODEL,
                                        {"name": B_NAME}, [
                                            CallTool(
                                                name="end_interview",
                                                description=END_INTERVIEW_DESCRIPTION,
                                                parameters=CallToolParameters(
                                                    properties={
                                                        "reason": ["candidate_requested"]
                                                    },
                                                    required=["reason"]
                                                )
                                            ),
                                            CallTool(
                                                name="warmup_done",
                                                description=WARMUP_DONE_DESCRIPTION,
                                            )
                                        ])
    async def _conversation_loop(self):
        while not self._stop_event.is_set():
            if not self._active:
                await asyncio.sleep(0.05)
                continue
            self._init_client()
            await self._client.start()
            try:
                print("connected")
                await self._client.seed(self._seed_content,True)
                tasks=[
                    asyncio.create_task(self._send_loop()),
                    asyncio.create_task(self._receive_loop()),
                    asyncio.create_task(self._stop_conversation_event.wait()),
                    asyncio.create_task(self._vad.handle(self._update_last_activity))
                ]
                done,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending,return_exceptions=True)
            except Exception as e:
                self.stop_conversation()
            finally:
                print("finally")
                await self._client.stop(True)
    def start_conversation(self):
        if self._run_loop and self._stop_conversation_event:
            self._active = True
            self._reset_part_state()
            self._stop_conversation_event.clear()
            self._vad.reset()
            self._update_last_activity()
            self._in_q.async_q.empty()
    def start(self):
        asyncio.run(self._runloop())
    def stop(self):
        if self._stop_event:
            self.stop_conversation()
            self._stop_event.set()
    def stop_conversation(self):
        if self._run_loop and self._stop_conversation_event:
            self._active = False
            self._run_loop.call_soon_threadsafe(self._stop_conversation_event.set)
            self._out_q.async_q.put_nowait(("session_closed", {}))
            self._run_loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._cancel_plan()))
            self._need_switch = False
            self._utt = 0
            self._played = {}
            self._plan_segment_list = []
            self._plan_segment_index = 0
            self._plan_slot_index = 0
            self._current_speaker_name = ""
            self._back_ready.clear()
            self._input_text_list=[]
            self._output_text_list=[]
            self._switching = False
            self._reset_part_state()
            print("conversation stopped")

    async def _on_disconnect(self, sid, reason=None):
        if sid != self._sid:
            return
        self.stop_conversation()
        self._sid=""