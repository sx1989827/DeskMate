import queue
import threading
from collections import deque
from threading import Thread

import numpy as np
from eff_word_net.audio_processing import Resnet50_Arc_loss
from eff_word_net.engine import HotwordDetector

from voice.util import util, EventType

RATE   = 16000
BLOCK  = 320
WINDOW = 24000
SLIDE  = 12000

class Wakeup:
    def __init__(self):
        self._thread:Thread|None= None
        self._q=queue.Queue()
        self._detector = HotwordDetector(
            hotword="hi mate",
            model=Resnet50_Arc_loss(),
            reference_file="voice/wake.json",
            threshold=0.7,
            relaxation_time=0.8,
        )
        self._buf = deque(maxlen=WINDOW)
        self._since = 0
        self._stop_event= threading.Event()
    def put_data(self,data):
        self._q.put_nowait(data)
    def _handle(self):
        while not self._stop_event.is_set():
            try:
                chunk = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            self._buf.extend(np.frombuffer(chunk, dtype=np.int16))
            self._since += len(chunk) // 2

            if len(self._buf) < WINDOW or self._since < SLIDE:
                continue
            self._since = 0
            frame = np.array(self._buf, dtype=np.int16)
            result = self._detector.scoreFrame(frame)
            if result is None:
                continue
            if result["match"]:
                print(f"conf={result['confidence']:.3f}  match={result['match']}")
                util.event_bus.sync_q.put(EventType.WAKE_UP)
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._since = 0
        self._buf.clear()
        self._thread = threading.Thread(target=self._handle)
        if self._thread:
            self._thread.start()
    def stop(self):
        self._stop_event.set()
        self._thread = None