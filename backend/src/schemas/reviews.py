from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from src.constants.workflow import Decision


class InputDecision(StrEnum):
    APPROVED = Decision.APPROVED.value
    REJECTED = Decision.REJECTED.value


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    decision: InputDecision
    note: str = Field(min_length=4, max_length=1000)


class ReviewInfo(BaseModel):
    run_id: int
    decision: Decision
    note: str
    created_at: str
    reviewer_id: int | None
