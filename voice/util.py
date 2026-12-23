from enum import Enum, auto

import janus
from typing import Literal, NotRequired, TypedDict

SegmentType = Literal["opening", "project_deep_dive", "jd_gap", "scenario", "behavioural", "closing"]
Speaker = Literal["A", "B"]


class Slot(TypedDict):
    speaker: Speaker
    opening_question: str
    angle: str
    must_cover: list[str]
    max_followups: int
    branch_hint: NotRequired[str]


class Rubric(TypedDict, total=False):
    weak: str
    acceptable: str
    strong: str


class Segment(TypedDict):
    id: str
    type: SegmentType
    anchor: str
    evidence: list[str]
    goal: str
    scenario_setup: str
    time_budget_min: int
    slots: list[Slot]
    rubric: Rubric


class Plan(TypedDict):
    segments: list[Segment]

class CallToolParameters(TypedDict):
    properties: dict[str, list[str]|str]
    required: list[str]

class CallTool(TypedDict):
    name: str
    description: str
    parameters:NotRequired[CallToolParameters]

class EventType(Enum):
    WAKE_UP = auto()
    TURN_REACH = auto()
    TURN_WILL_REACH = auto()

class Util:
    def __init__(self) -> None:
        self.event_bus= janus.Queue()

util=Util()
