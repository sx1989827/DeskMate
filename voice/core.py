import queue
import asyncio
import threading
import time
from pathlib import Path

import numpy as np, sounddevice as sd
from voice.config import MODEL, SPEAKER, PREBUFFER, OUT_RATE, OUT_BLOCK, IN_RATE, IN_BLOCK, VOICE_THRESHOLD, \
    SILENCE_CLOSE, PROMPT, PREPARE_PROMPT_TEMPLATE, PLAN_PROMPT_TEMPLATE
import janus
import socketio
from voice.memory import Memory, MemoryDataChat
from voice.util import util, EventType
from voice.vad import Vad
from voice.voice_model.gemini_voice_model import GeminiVoiceModel
from voice.voice_model.model import VoiceModel, VoiceModelItem
from voice.wakeup import Wakeup


class Core:
    def __init__(self):
        self._in_q = janus.Queue(maxsize=100)
        self._client:VoiceModel = GeminiVoiceModel(PROMPT,SPEAKER,MODEL)
        self._out_q = queue.Queue()
        self._leftover = b''
        self._started = False
        self._speaking = False
        self._last_activity = time.time()
        self._wakeup=Wakeup()
        self._active=True
        self._event_thread = threading.Thread(target=self._event_handler,daemon=True)
        self._stop_event = asyncio.Event()
        self._vad=Vad()
        self._input_text_list=[]
        self._output_text_list=[]
        self._memory=Memory()
        self._need_switch=False
        self._update_memory_in_turns=False
        self._save_memory_task=None
        self._sio=socketio.AsyncClient()
        self._sio.on("plan",self._socket_plan)
        self._seed_content=""
    async def _socket_plan(self,data:str):
        self._seed_content=PLAN_PROMPT_TEMPLATE.format(plan=data)
        self._memory.write_facts(self._seed_content)
        await self._client.seed(self._seed_content)
    def _event_handler(self):
        while True:
            try:
                event=util.event_bus.sync_q.get(timeout=0.2)
            except janus.SyncQueueEmpty:
                continue
            if event==EventType.WAKE_UP:
                self._run_loop.call_soon_threadsafe(self.start_conversation)
            elif event==EventType.TURN_REACH:
                self._run_loop.call_soon_threadsafe(lambda :asyncio.create_task(self._handle_back_connection()))
            elif event==EventType.TURN_WILL_REACH:
                self._run_loop.call_soon_threadsafe(lambda :asyncio.create_task(self._client.start_back()))
    async def _handle_back_connection(self):
        inputs = self._input_text_list.copy()
        outputs = self._output_text_list.copy()
        async def _():
            await self._client.seed_back(
                self._memory.build(input_list=inputs, output_list=outputs))
            self._need_switch=True
        await asyncio.gather(_(), self._save_memory(False))
        self._update_memory_in_turns = True
    def _on_input(self,indata, frames, time_info, status):
        if not self._active:
            self._wakeup.put_data(bytes(indata))
            return
        if self._speaking:
            return
        b=bytes(indata)
        self._vad.put_data(b)
        try:
            self._in_q.sync_q.put_nowait(b)
        except janus.SyncQueueFull:
            pass

    def _on_output(self,outdata, frames, time_info, status):
        if status:
            print(status)
        need = len(outdata)
        if not self._started:
            if self._out_q.qsize() < PREBUFFER:
                outdata[:] = bytes(need)
                return
            self._started = True
        buf = self._leftover
        while len(buf) < need:
            try:
                buf += self._out_q.get_nowait()
            except queue.Empty:
                break
        if len(buf) >= need:
            outdata[:] = buf[:need]
            self._leftover = buf[need:]
        else:
            outdata[:len(buf)] = buf
            outdata[len(buf):] = bytes(need - len(buf))
            self._leftover = b''

    async def _send_loop(self):
        while True:
            chunk = await self._in_q.async_q.get()
            try:
                await self._client.send_input(chunk)
            except Exception as e:
                pass
    async def _end_interview(self,reason):
        while not self._out_q.empty() or self._leftover:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        self.stop_conversation()
        await self._sio.emit("end_interview")
    def _recv(self,item:VoiceModelItem):
        if item.input_text:
            self._input_text+=item.input_text
        if item.output_text:
            self._out_text+=item.output_text
        if item.data:
            self._out_q.put_nowait(item.data)
            self._speaking = True
        if item.functions:
            for f in item.functions:
                if f.name=="end_interview":
                    asyncio.create_task(self._end_interview(f.args["reason"]))
        self._update_last_activity()
    def _update_last_activity(self):
        self._last_activity = time.time()
    async def _receive_loop(self):
        while True:
            self._input_text=""
            self._out_text=""
            error=False
            try:
                await self._client.recv(self._recv)
            except Exception as e:
                print(f"recv error: {e}")
                error=True
                await asyncio.sleep(0.1)
                continue
            if not error:
                self._input_text_list.append(self._input_text)
                self._output_text_list.append(self._out_text)
                await self._sio.emit("transcript",{"input":self._input_text,"output":self._out_text})
            while not self._out_q.empty() or self._leftover:
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.2)
            self._started = False
            self._speaking = False
            if self._need_switch:
                self._need_switch = False
                await self._client.switch()
    async def _runloop(self):
        resume_content=Path("/Users/sunxin/PycharmProjects/DeskMate/resume").read_text(encoding="utf-8")
        jd_content=Path("/Users/sunxin/PycharmProjects/DeskMate/jd").read_text(encoding="utf-8")
        self._seed_content=PREPARE_PROMPT_TEMPLATE.format(resume=resume_content,jd=jd_content)
        self._memory.clear()
        self._memory.write_facts(self._seed_content)
        await self._sio.connect("http://127.0.0.1:5001")
        await self._sio.emit("prepare_plan")
        self._run_loop=asyncio.get_running_loop()
        self._stop_conversation_event = asyncio.Event()
        while not self._stop_event.is_set():
            if not self._active:
                await asyncio.sleep(0.05)
                continue
            await self._client.start()
            try:
                print("connected")
                self._memory.load()
                await self._client.seed(self._memory.build())
                await self._client.send_input("You were just summoned. Acknowledge briefly.",input_type="text")
                tasks=[
                    asyncio.create_task(self._send_loop()),
                    asyncio.create_task(self._receive_loop()),
                    asyncio.create_task(self._stop_conversation_event.wait()),
                    asyncio.create_task(self._idle_watcher()),
                    asyncio.create_task(self._vad.handle(self._update_last_activity))
                ]
                done,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending,return_exceptions=True)
            finally:
                print("finally")
                await self._client.stop(True)
    def start_conversation(self):
        if self._run_loop and self._stop_conversation_event:
            self._active = True
            self._stop_conversation_event.clear()
            self._wakeup.stop()
            self._vad.reset()
            self._update_last_activity()
            self._beep()
    def _beep(self, freq=880, dur=0.12, vol=0.15):
        t = np.arange(int(dur * OUT_RATE)) / OUT_RATE
        wave = np.sin(2 * np.pi * freq * t)
        fade = int(0.01 * OUT_RATE)
        wave[:fade] *= np.linspace(0, 1, fade)
        wave[-fade:] *= np.linspace(1, 0, fade)
        data = (wave * vol * 32767).astype(np.int16).tobytes()
        for i in range(0, len(data), OUT_BLOCK * 2):
            self._out_q.put_nowait(data[i:i + OUT_BLOCK * 2])
    async def _save_memory(self,turns_over:bool):
        self._save_memory_task_1=asyncio.create_task(self._memory.save(self._input_text_list.copy(), self._output_text_list.copy(),self._update_memory_in_turns))
        if turns_over:
            self._input_text_list = []
            self._output_text_list = []
            self._update_memory_in_turns = False
    def start(self):
        self._event_thread.start()
        with sd.RawOutputStream(samplerate=OUT_RATE, blocksize=OUT_BLOCK,
                                dtype='int16', channels=1, callback=self._on_output), \
                sd.RawInputStream(samplerate=IN_RATE, blocksize=IN_BLOCK,
                                  dtype='int16', channels=1, callback=self._on_input):
            asyncio.run(self._runloop())
    def stop(self):
        if self._stop_event:
            self.stop_conversation()
            self._stop_event.set()
            self._wakeup.stop()
    def stop_conversation(self):
        if self._run_loop and self._stop_conversation_event:
            self._active = False
            self._run_loop.call_soon_threadsafe(self._stop_conversation_event.set)
            self._wakeup.start()
            self._save_memory_task=asyncio.create_task(self._save_memory(True))
            while not self._out_q.empty():
                self._out_q.get_nowait()
            self._leftover = b''
            self._started = False
    async def _idle_watcher(self):
        while True:
            await asyncio.sleep(1)
            temp=(time.time() - self._last_activity)
            if  temp> SILENCE_CLOSE:
                print("closing session")
                self.stop_conversation()
                return
