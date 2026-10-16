from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional
from collections.abc import Callable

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
    def __init__(self,prompt:str):
        self.prompt=prompt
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
    async def seed(self, content:str):
        pass

    @abstractmethod
    async def start_back(self):
        pass
    @abstractmethod
    async def stop_back(self):
        pass
    @abstractmethod
    async def seed_back(self, content: str):
        pass
    @abstractmethod
    async def switch(self):
        pass