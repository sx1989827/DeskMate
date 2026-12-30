from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional
from collections.abc import Callable

from voice.util import CallTool


@dataclass
class VoiceModelItemFunction:
    id:str
    name:str
    args:Optional[dict[str, Any]]
@dataclass
class VoiceModelItem:
    data:Any
    input_text:str|None
    output_text:str|None
    functions:Optional[list[VoiceModelItemFunction]]=None
class VoiceModel(ABC):
    def __init__(self,prompt:str,speaker:str):
        self._prompt=prompt
        self._speaker=speaker
    @abstractmethod
    async def start(self):
        pass
    @abstractmethod
    async def stop(self,all_connection=False):
        pass
    @abstractmethod
    async def send_input(self,data,input_type="audio"):
        pass
    @abstractmethod
    async def recv(self,callback:Callable[[VoiceModelItem],None]):
        pass

    @abstractmethod
    async def seed(self, content:str,immediate:bool=False):
        pass

    @abstractmethod
    async def start_back(self):
        pass
    @abstractmethod
    async def stop_back(self):
        pass
    @abstractmethod
    async def seed_back(self, content: str,immediate:bool=False):
        pass
    @abstractmethod
    async def switch(self):
        pass
    @abstractmethod
    def update_config(self, prompt: str, speaker: str,meta:Any=None,tools:list[CallTool]|None=None):
        pass
    @abstractmethod
    def get_metadata(self)->Any:
        pass
    @abstractmethod
    async def ack_tool(self, call_id: str, name: str):
        pass