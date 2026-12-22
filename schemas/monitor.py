from typing import Optional

from pydantic import BaseModel, field_validator, model_validator

from schemas.validators import (
    PositivePE,
    Timeframe,
    normalize_code,
    validate_name,
)


def _ensure_pe_range(model):
    pe_min = getattr(model, 'reasonable_pe_min', None)
    pe_max = getattr(model, 'reasonable_pe_max', None)
    if pe_min is not None and pe_max is not None and pe_max <= pe_min:
        raise ValueError('合理市盈率上限必须大于下限')
    return model


class MonitorStockCreate(BaseModel):
    code: str
    name: str
    timeframe: Timeframe
    reasonable_pe_min: PositivePE
    reasonable_pe_max: PositivePE

    @field_validator('code')
    @classmethod
    def validate_code(cls, value: str) -> str:
        return normalize_code(value)

    @field_validator('name')
    @classmethod
    def validate_stock_name(cls, value: str) -> str:
        return validate_name(value)

    @model_validator(mode='after')
    def validate_pe_range(self):
        return _ensure_pe_range(self)


class MonitorStockUpdate(BaseModel):
    name: Optional[str] = None
    timeframe: Optional[Timeframe] = None
    reasonable_pe_min: Optional[PositivePE] = None
    reasonable_pe_max: Optional[PositivePE] = None

    @field_validator('name')
    @classmethod
    def validate_stock_name(cls, value: Optional[str]) -> Optional[str]:
        return validate_name(value) if value is not None else None

    @model_validator(mode='after')
    def validate_pe_range(self):
        return _ensure_pe_range(self)


class ToggleStock(BaseModel):
    enabled: bool = True


class UpdateKline(BaseModel):
    force_update: bool = False
