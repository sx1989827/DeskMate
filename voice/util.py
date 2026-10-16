from enum import Enum, auto

import janus
class EventType(Enum):
    WAKE_UP = auto()
    TURN_REACH = auto()
    TURN_WILL_REACH = auto()

class Util:
    def __init__(self) -> None:
        self.event_bus= janus.Queue()

util=Util()
