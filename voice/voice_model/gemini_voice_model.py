import logging
from collections.abc import Callable, AsyncIterator
from contextlib import asynccontextmanager
from typing import cast, Any

from google.genai.live import AsyncSession


from voice.config import END_INTERVIEW_DESCRIPTION, SLOT_DONE_DESCRIPTION, SLOT_DONE_PARAMS, \
    WARMUP_DONE_DESCRIPTION, CUSTOM_VOCABULARY
from voice.util import CallTool
from voice.voice_model.model import VoiceModel, VoiceModelItem, VoiceModelItemFunction
from google import genai
from google.genai import types
class GeminiVoiceModel(VoiceModel):
    def __init__(self,prompt:str,speaker:str,model:str,meta:Any=None,tools:list[CallTool]|None=None):
        super().__init__(prompt,speaker)
        self._model=model
        self._config=None
        self.client = genai.Client(http_options=types.HttpOptions(api_version="v1beta"))
        self._context=None
        self._session:AsyncSession|None=None
        self._context_back=None
        self._session_back: AsyncSession | None = None
        self._meta=meta
        self._back_meta=None
        self.update_config(prompt,speaker,None,tools)
    def update_config(self,prompt:str,speaker:str,meta:Any=None,tools:list[CallTool]|None=None):
        self._speaker = speaker
        self._prompt = prompt
        self._back_meta = meta
        funcs: list[types.FunctionDeclaration]=[]
        if tools:
            for tool in tools:
                parameter_dict:dict[str,Any]={
                    "name": tool["name"],
                    "description" : tool["description"],
                }
                if "parameters" in tool:
                    parameter_dict["parameters"] = types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            key: types.Schema(
                                type=types.Type.STRING,
                                enum=value,
                            ) if isinstance(value,list) else types.Schema(
                                type=types.Type.STRING,
                                description=value,
                            )
                            for key, value in tool["parameters"]["properties"].items()
                        },
                        required=tool["parameters"]["required"],
                    )
                funcs.append(types.FunctionDeclaration(
                    **parameter_dict
                ))
        self._config = types.LiveConnectConfig(response_modalities=[types.Modality.AUDIO],
                                               speech_config=types.SpeechConfig(
                                                   voice_config=types.VoiceConfig(
                                                       prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                                           voice_name=self._speaker)
                                                   )
                                               ), realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                    silence_duration_ms=1300,
                )
            ), input_audio_transcription=types.AudioTranscriptionConfig(custom_vocabulary=CUSTOM_VOCABULARY),
                                               output_audio_transcription=types.AudioTranscriptionConfig(),
                                               system_instruction=self._prompt, tools=[
                types.Tool(function_declarations=[
                    types.FunctionDeclaration(
                        name="end_interview",
                        description=END_INTERVIEW_DESCRIPTION,
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={
                                "reason": types.Schema(
                                    type=types.Type.STRING,
                                    enum=["candidate_requested"],
                                ),
                            },
                            required=["reason"],
                        ),
                    ),
                    types.FunctionDeclaration(
                        name="slot_done",
                        description=SLOT_DONE_DESCRIPTION,
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={
                                k: types.Schema(type=types.Type.STRING, description=v)
                                for k, v in SLOT_DONE_PARAMS.items()
                            },
                            required=["covered", "note"],
                        ),
                    ),
                    types.FunctionDeclaration(
                        name="warmup_done",
                        description=WARMUP_DONE_DESCRIPTION
                    )
                ])
            ])
    async def start(self):
        self._context =self.client.aio.live.connect(model=self._model, config=self._config)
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
            async for r in self._session.receive():
                if r.server_content and r.server_content.model_turn and r.server_content.model_turn.parts:
                    for p in r.server_content.model_turn.parts:
                        if p.inline_data and p.inline_data.data:
                            callback(VoiceModelItem(data=p.inline_data.data,input_text=None,output_text=None))
                if r.server_content and r.server_content.input_transcription:
                    callback(VoiceModelItem(data=None, input_text=r.server_content.input_transcription.text,
                                            output_text=None))
                if r.server_content and r.server_content.output_transcription:
                    callback(VoiceModelItem(data=None, input_text=None,
                                            output_text=r.server_content.output_transcription.text))
                if r.tool_call and r.tool_call.function_calls:
                    print("tool_call:",r.tool_call.function_calls)
                    callback(VoiceModelItem(data=None, input_text=None,output_text=None,functions=[VoiceModelItemFunction(id=item.id,name=item.name,args=item.args) for item in r.tool_call.function_calls]))
    async def seed(self,content:str,immediate:bool=False):
        if self._session:
            await self._session.send_client_content(turn_complete=immediate,turns=[types.Content(role="user",parts=[types.Part(text=content)])])
    async def start_back(self):
        if self._context_back:
            return
        self._context_back = self.client.aio.live.connect(model=self._model, config=self._config)
        self._session_back = await self._context_back.__aenter__()
        print("start back voice")
    async def stop_back(self):
        if self._context_back is not None:
            await self._context_back.__aexit__(None, None, None)
        self._context_back=None
        self._session_back=None
        print("stop back voice")
    async def seed_back(self,content:str,immediate:bool=False):
        if self._session_back:
            await self._session_back.send_client_content(turn_complete=immediate,turns=[types.Content(role="user",parts=[types.Part(text=content)])])
            print("seed back voice")
    async def switch(self):
        if self._session_back:
            print("switch")
            old_ctx = self._context
            self._session = self._session_back
            self._context = self._context_back
            self._session_back = None
            self._context_back = None
            self._meta=self._back_meta
            self._back_meta = None
            if old_ctx is not None:
                await old_ctx.__aexit__(None, None, None)

    def get_metadata(self) -> Any:
        return self._meta