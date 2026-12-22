from pydantic import BaseModel, Field


class AnalysisRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=20)
