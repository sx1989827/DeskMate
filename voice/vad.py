import asyncio
import queue
from typing import Callable
import torch
from silero_vad import load_silero_vad
import numpy as np
VAD_CHUNK = 512
class Vad:
    def __init__(self):
        self._vad = load_silero_vad(onnx=True)
        self._vad_q = queue.Queue(maxsize=50)
        self._vad_buf = np.empty(0, dtype=np.int16)

    def put_data(self, data):
        try:
            self._vad_q.put_nowait(data)
        except queue.Full:
            pass
    def reset(self):
        self._vad.reset_states()
        self._vad_buf = np.empty(0, dtype=np.int16)
        while not self._vad_q.empty():
            self._vad_q.get_nowait()
    async def handle(self,callback:Callable[[],None]):
        while True:
            b = await asyncio.to_thread(self._vad_q.get)
            self._vad_buf = np.concatenate([
                self._vad_buf, np.frombuffer(b, dtype=np.int16)
            ])
            while len(self._vad_buf) >= VAD_CHUNK:
                chunk = self._vad_buf[:VAD_CHUNK]
                self._vad_buf = self._vad_buf[VAD_CHUNK:]
                f32 = torch.from_numpy(chunk.astype(np.float32) / 32768.0)
                prob = await asyncio.to_thread(self._vad, f32, 16000)
                if prob.item() > 0.5:
                    callback()