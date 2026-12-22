from typing import Optional

from pydantic import BaseModel, field_validator

from schemas.validators import (
    PositivePrice,
    PositiveShares,
    normalize_code,
    validate_name,
)


class PortfolioStockCreate(BaseModel):
    code: str
    name: str
    cost_price: PositivePrice
    shares: PositiveShares

    @field_validator('code')
    @classmethod
    def validate_code(cls, value: str) -> str:
        return normalize_code(value)

    @field_validator('name')
    @classmethod
    def validate_stock_name(cls, value: str) -> str:
        return validate_name(value)


class PortfolioStockUpdate(BaseModel):
    name: Optional[str] = None
    cost_price: Optional[PositivePrice] = None
    shares: Optional[PositiveShares] = None

    @field_validator('name')
    @classmethod
    def validate_stock_name(cls, value: Optional[str]) -> Optional[str]:
        return validate_name(value) if value is not None else None
