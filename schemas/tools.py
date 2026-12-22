from typing import Optional

from pydantic import BaseModel, Field


class Position(BaseModel):
    price: float
    shares: int


class CalculateCostRequest(BaseModel):
    positions: list[Position]


class ExportKlineRequest(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    format: str = 'csv'
    start_date: Optional[str] = None
    end_date: Optional[str] = None
