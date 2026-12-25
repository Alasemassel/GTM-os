from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Protocol

SOURCES = ("reddit", "app_store", "review_sites", "web")


@dataclass
class RawComplaint:
    url: str
    author: str
    posted_at: datetime
    text: str
    summary: str
    severity: int = 2
    mentions: list[str] = field(default_factory=list)  # other AI or automation tools the complaint names
    source: str = ""  # where it was found (reddit, quora, youtube...) when one search covers many sites


@dataclass
class IssueRef:
    id: int
    title: str
    theme: str = ""
    mentions: int = 0  # complaints filed under it so far: the model sees the biggest issues first


@dataclass
class Assignment:
    issue_id: Optional[int]
    title: str
    theme: str = ""
    keep: bool = True  # False when the text is not a complaint about a product problem: it is not stored


class Agent(Protocol):
    def collect(self, app_name: str, source: str, kind: str = "agent_builder") -> list[RawComplaint]: ...

    def assign(self, complaint: RawComplaint, issues: list[IssueRef]) -> Assignment: ...

    def assign_many(self, complaints: list[RawComplaint], issues: list[IssueRef]) -> list[Assignment]: ...
