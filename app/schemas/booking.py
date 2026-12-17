from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["ask", "review", "confirm"]
    name: str | None = Field(min_length=1, max_length=80)
    service: Literal["AC Repair", "Plumbing", "Electrical Maintenance"] | None
    date: str | None = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str | None = Field(pattern=r"^\d\d:\d\d$")
    question: str | None = Field(max_length=180)
