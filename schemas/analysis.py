from pydantic import BaseModel, Field

from schemas.validators import AnalysisPeriod


class AnalysisRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=20)
    period: AnalysisPeriod = Field(default='daily')
    count: int = Field(default=60, ge=20, le=250)
