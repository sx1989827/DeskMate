from datetime import datetime
import json
from pathlib import Path
from typing import TypedDict
from ollama import AsyncClient

from voice.config import TURNS


class MemoryDataRecent(TypedDict):
    date: str
    text: str

class MemoryDataChat(TypedDict):
    input: str
    output: str

class MemoryData(TypedDict):
    facts:str
    recents:list[MemoryDataRecent]
    chats:list[MemoryDataChat]

class Memory:
    def __init__(self):
        self._data=MemoryData(facts="", recents=[], chats=[])
        self._client=AsyncClient(host="http://127.0.0.1:11434")
    def load(self)->MemoryData:
        self._data=json.load(open(Path('voice/data.json')))
        return self._data
    def clear(self):
        self._data=MemoryData(facts="", recents=[], chats=[])
        json.dump(self._data, open(Path('voice/data.json'), 'w'), ensure_ascii=False, indent=2)
    def is_clear(self)->bool:
        if self._data["facts"]:
            return False
        else:
            return True
    def write_facts(self,facts:str)->None:
        self._data["facts"]=facts
        json.dump(self._data, open(Path('voice/data.json'), 'w'), ensure_ascii=False, indent=2)
    async def save(self,input_list:list[str],out_list:list[str],update_last_recent=False):
        input_list=input_list.copy()
        out_list=out_list.copy()
        chat_list = [MemoryDataChat(input=i, output=o) for i, o in
                           zip(input_list, out_list)]
        recent_chat_list=chat_list[-5:]
        conversation="\n".join(
            f"""
            User: {item["input"]}
            Coworker: {item["output"]}
            """.strip()
            for item in chat_list
        )
        result=await self._send(conversation)
        if update_last_recent:
            if len(self._data['recents'])==0:
                self._data['recents'].append(MemoryDataRecent(text=result, date=datetime.now().strftime("%Y-%m-%d %H:%M")))
            else:
                self._data['recents'][-1]=MemoryDataRecent(text=result, date=datetime.now().strftime("%Y-%m-%d %H:%M"))
        else:
            if len(self._data['recents']) > 5:
                self._data['recents'] = self._data['recents'][-4:]
            self._data['recents'].append(MemoryDataRecent(text=result, date=datetime.now().strftime("%Y-%m-%d %H:%M")))
        self._data['chats']=recent_chat_list
        json.dump(self._data,open(Path('voice/data.json'),'w'),ensure_ascii=False, indent=2)
    def get(self) -> MemoryData:
        return self._data
    def build(self,input_list=None,output_list=None)->str:
        parts = ["[Background.Don't reply to this.]", f"About talking background:\n{self._data['facts']}"]
        if self._data['recents']:
            parts.append("Recent sessions:\n" + "\n".join([obj["date"]+":"+obj["text"] for obj in self._data['recents']]))
        if input_list and output_list:
            parts.append("We were just talking about:\n" + "\n".join(
                [f"me:{i}\nyou:{o}" for i,o in zip(input_list, output_list)][-TURNS:]))
        else:
            if self._data['chats']:
                parts.append("We were just talking about:\n" + "\n".join([f"me:{obj['input']}\nyou:{obj['output']}" for obj in self._data['chats']]))
        if input_list and output_list:
            parts.append(
                "Continue naturally. Don't acknowledge that anything changed."
            )
        else:
            parts.append(
                "Use this to sound like you already know me. "
                "Don't recite it back or bring it up unless it's relevant."
            )

        return "\n\n".join(parts)
    async def _send(self,content:str)->str:
        response = await self._client.chat(
            model="llama3.2",
            messages=[
                {
                    "role": "system",
                    "content": """
                        You process conversations between interviewer and interviewee.
                
                        Extract the important information from the conversation,
                        including:
                        - important facts
                        - interviewer questions
                        - interviewee answers
                        - current question
                        Keep the result concise.No more than 300 words
                        """
                },
                {
                    "role": "user",
                    "content": content,
                }
            ],
            options={
                "temperature":0.2
            }
        )
        return response.message.content if response.message.content else ""
