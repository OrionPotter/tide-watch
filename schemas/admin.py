from pydantic import BaseModel, field_validator, model_validator

from schemas.validators import (
    PositivePE,
    PositivePrice,
    PositiveShares,
    Timeframe,
    normalize_code,
    validate_name,
)


class AdminStockCreate(BaseModel):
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


class AdminStockUpdate(BaseModel):
    name: str
    cost_price: PositivePrice
    shares: PositiveShares

    @field_validator('name')
    @classmethod
    def validate_stock_name(cls, value: str) -> str:
        return validate_name(value)


class AdminMonitorStockCreate(BaseModel):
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
        if self.reasonable_pe_max <= self.reasonable_pe_min:
            raise ValueError('合理市盈率上限必须大于下限')
        return self


class AdminMonitorStockUpdate(BaseModel):
    name: str
    timeframe: Timeframe
    reasonable_pe_min: PositivePE
    reasonable_pe_max: PositivePE

    @field_validator('name')
    @classmethod
    def validate_stock_name(cls, value: str) -> str:
        return validate_name(value)

    @model_validator(mode='after')
    def validate_pe_range(self):
        if self.reasonable_pe_max <= self.reasonable_pe_min:
            raise ValueError('合理市盈率上限必须大于下限')
        return self


class ToggleEnabled(BaseModel):
    enabled: bool = True
