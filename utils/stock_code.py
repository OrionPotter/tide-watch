from __future__ import annotations

import re

_CODE_PATTERN = re.compile(r'^(sh|sz|bj)?(\d{6})$')


def infer_exchange(digits: str) -> str:
    if digits.startswith(('6', '5')):
        return 'sh'
    if digits.startswith(('0', '3', '1', '2')):
        return 'sz'
    if digits.startswith(('4', '8', '92')):
        return 'bj'
    if digits.startswith('9'):
        return 'sh'
    return 'sz'


def normalize_stock_code(code: str) -> str:
    if not isinstance(code, str):
        raise ValueError('股票代码格式不正确')
    cleaned = code.strip().lower()
    match = _CODE_PATTERN.fullmatch(cleaned)
    if not match:
        raise ValueError('股票代码格式不正确，应为 6 位数字或 sh/sz/bj 前缀加 6 位数字')
    prefix, digits = match.groups()
    if prefix:
        return f'{prefix}{digits}'
    return f'{infer_exchange(digits)}{digits}'


def try_normalize_stock_code(code: str) -> str:
    if not isinstance(code, str):
        return ''
    cleaned = code.strip().lower()
    try:
        return normalize_stock_code(cleaned)
    except ValueError:
        return cleaned


def strip_stock_prefix(code: str) -> str:
    cleaned = (code or '').strip().lower()
    if cleaned.startswith(('sh', 'sz', 'bj')):
        return cleaned[2:]
    return cleaned


def stock_code_variants(code: str) -> list[str]:
    """Return prefixed canonical code first, then bare digits for legacy rows."""
    normalized = try_normalize_stock_code(code)
    raw = strip_stock_prefix(normalized or code)
    variants = []
    for item in (normalized, raw):
        if item and item not in variants:
            variants.append(item)
    return variants


def is_valid_stock_code(code: str) -> bool:
    try:
        normalize_stock_code(code)
        return True
    except ValueError:
        return False
