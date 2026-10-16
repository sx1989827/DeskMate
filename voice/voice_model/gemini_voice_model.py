from collections.abc import Callable, AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

from google.genai.live import AsyncSession

from voice.util import util, EventType
from voice.config import TURNS
from voice.voice_model.model import VoiceModel, VoiceModelItem, VoiceModelItemFunction
from google import genai
from google.genai import types
class GeminiVoiceModel(VoiceModel):
    def __init__(self,prompt:str,speaker:str,model:str):
        super().__init__(prompt)
        self.speaker = speaker
        self.model = model
        self.client = genai.Client()
        self._context=None
        self._session:AsyncSession|None=None
        self._turn=0
        self._context_back=None
        self._session_back: AsyncSession | None = None
        self._config = types.LiveConnectConfig(response_modalities=[types.Modality.AUDIO],
                                               speech_config=types.SpeechConfig(
                                                   voice_config=types.VoiceConfig(
                                                       prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                                           voice_name=self.speaker)
                                                   )
                                               ), realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                )
            ), context_window_compression=types.ContextWindowCompressionConfig(
                trigger_tokens=12000,
                sliding_window=types.SlidingWindow(target_tokens=4000),
            ), input_audio_transcription=types.AudioTranscriptionConfig(),
                                               output_audio_transcription=types.AudioTranscriptionConfig(),
                                               history_config=types.HistoryConfig(
                                                   initial_history_in_client_content=True),
                                               system_instruction=self.prompt,tools=[
                types.Tool(function_declarations=[
                    types.FunctionDeclaration(
                        name="end_interview",
                        description="Call this ONLY after you have said goodbye to the candidate "
                   "at the very end of the interview, or when the candidate clearly "
                   "asks to stop the interview.",
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={
                                "reason": types.Schema(
                                    type=types.Type.STRING,
                                    enum=["completed", "candidate_requested"],
                                ),
                            },
                            required=["reason"],
                        ),
                    )
                ])
            ])
    async def start(self):
        self._turn = 0
        self._context =self.client.aio.live.connect(model=self.model, config=self._config)
        self._session=await self._context.__aenter__()
        print("start voice")
    async def stop(self,all_connection=False):
        if self._context is not None:
            await self._context.__aexit__(None, None, None)
        self._context=None
        self._session=None
        if all_connection:
            await self.stop_back()
        print("stop voice")
    async def send_input(self,data,input_type="audio"):
        if self._session is not None:
            if input_type == "audio":
                await self._session.send_realtime_input(audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000"))
            elif input_type == "text":
                await self._session.send_realtime_input(text=data)
    async def recv(self,callback:Callable[[VoiceModelItem],None]):
        if self._session is not None:
            self._turn+=1
            i=0
            async for r in self._session.receive():
                if r.server_content and r.server_content.model_turn and r.server_content.model_turn.parts:
                    for p in r.server_content.model_turn.parts:
                        if p.inline_data and p.inline_data.data:
                            callback(VoiceModelItem(data=p.inline_data.data,input_text=None,output_text=None))
                if r.server_content and r.server_content.input_transcription:
                    callback(VoiceModelItem(data=None, input_text=r.server_content.input_transcription.text,
                                            output_text=None))
                if r.server_content and r.server_content.output_transcription:
                    i += 1
                    callback(VoiceModelItem(data=None, input_text=None,
                                            output_text=r.server_content.output_transcription.text))
                    print("turn:",self._turn,"i:",i)
                    if self._turn==TURNS and i==1:
                        util.event_bus.sync_q.put(EventType.TURN_REACH)
                    if self._turn==TURNS-1 and i==1:
                        util.event_bus.sync_q.put(EventType.TURN_WILL_REACH)
                if r.tool_call and r.tool_call.function_calls:
                    print("tool_call:",r.tool_call.function_calls)
                    callback(VoiceModelItem(data=None, input_text=None,output_text=None,functions=[VoiceModelItemFunction(id=item.id,name=item.name,args=item.args) for item in r.tool_call.function_calls]))
    async def seed(self,content:str):
        if self._session:
            await self._session.send_client_content(turn_complete=False,turns=[types.Content(role="user",parts=[types.Part(text=content)])])
    async def start_back(self):
        self._context_back = self.client.aio.live.connect(model=self.model, config=self._config)
        self._session_back = await self._context_back.__aenter__()
        print("start back voice")
    async def stop_back(self):
        if self._context_back is not None:
            await self._context_back.__aexit__(None, None, None)
        self._context_back=None
        self._session_back=None
        print("stop back voice")
    async def seed_back(self,content:str):
        if self._session_back:
            await self._session_back.send_client_content(turn_complete=False,turns=[types.Content(role="user",parts=[types.Part(text=content)])])
            print("seed back voice")
    async def switch(self):
        if self._session_back:
            print("switch")
            old_ctx = self._context
            self._session = self._session_back
            self._context = self._context_back
            self._session_back = None
            self._context_back = None
            self._turn = 0
            if old_ctx is not None:
                await old_ctx.__aexit__(None, None, None)