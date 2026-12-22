import math
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from repositories.recap_repository import RecapRepository
from utils.api_helpers import current_timestamp, success_response
from utils.logger import get_logger
from utils.paths import STATIC_DIR
from utils.stock_code import normalize_stock_code

logger = get_logger('recap_routes')
recap_router = APIRouter()

UPLOAD_DIR = STATIC_DIR / 'uploads' / 'recaps'
MAX_IMAGE_SIZE = 5 * 1024 * 1024
ALLOWED_IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.gif'}


def _normalize_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _parse_stock_code(value: str | None) -> str | None:
    cleaned = _normalize_text(value)
    if cleaned is None:
        return None
    try:
        return normalize_stock_code(cleaned)
    except ValueError:
        raise HTTPException(status_code=400, detail='股票代码格式不正确')


def _parse_float(value: str | None) -> float | None:
    cleaned = _normalize_text(value)
    if cleaned is None:
        return None
    try:
        parsed = float(cleaned)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=400, detail='数值格式不正确')
    if not math.isfinite(parsed):
        raise HTTPException(status_code=400, detail='数值格式不正确')
    return parsed


def _parse_datetime(value: str) -> datetime:
    cleaned = (value or '').strip()
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail='时间格式不正确')


def _matches_image_signature(content: bytes, suffix: str) -> bool:
    if suffix == '.png':
        return content.startswith(b'\x89PNG\r\n\x1a\n')
    if suffix in {'.jpg', '.jpeg'}:
        return content.startswith(b'\xff\xd8\xff')
    if suffix == '.gif':
        return content[:6] in {b'GIF87a', b'GIF89a'}
    if suffix == '.webp':
        return len(content) >= 12 and content[:4] == b'RIFF' and content[8:12] == b'WEBP'
    return False


async def _save_image(image: UploadFile | None) -> str | None:
    if image is None or not image.filename:
        return None
    suffix = Path(image.filename).suffix.lower()
    if suffix not in ALLOWED_IMAGE_SUFFIXES:
        raise HTTPException(status_code=400, detail='仅支持 png/jpg/jpeg/webp/gif 图片')
    content = await image.read(MAX_IMAGE_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail='图片内容为空')
    if len(content) > MAX_IMAGE_SIZE:
        raise HTTPException(status_code=400, detail='图片大小不能超过 5MB')
    if not _matches_image_signature(content, suffix):
        raise HTTPException(status_code=400, detail='图片文件内容与格式不匹配')
    try:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        filename = f'{uuid4().hex}{suffix}'
        target_path = UPLOAD_DIR / filename
        target_path.write_bytes(content)
    except OSError:
        logger.exception('保存复盘图片失败')
        raise HTTPException(status_code=500, detail='图片保存失败，请稍后重试')
    return f'/static/uploads/recaps/{filename}'


def _delete_image(image_path: str | None) -> None:
    if not image_path:
        return
    filename = Path(image_path).name
    if not filename:
        return
    base_dir = UPLOAD_DIR.resolve()
    target_path = (base_dir / filename).resolve()
    if target_path.parent != base_dir:
        return
    try:
        if target_path.is_file():
            target_path.unlink()
    except OSError:
        logger.warning(f'删除复盘图片失败: {image_path}')


def _parse_recap_fields(
    *,
    review_date: str,
    stock_name: str,
    stock_code: str | None,
    take_profit: str | None,
    stop_loss: str | None,
    risk_reward_ratio: str | None,
    profit_amount: str | None,
    is_success: str,
    failure_reason: str | None,
    strategy_tag: str | None,
    summary: str | None,
    lessons_learned: str | None,
    notes: str | None,
) -> dict:
    cleaned_name = (stock_name or '').strip()
    if not cleaned_name:
        raise HTTPException(status_code=400, detail='股票名称不能为空')
    return {
        'review_date': _parse_datetime(review_date),
        'stock_name': cleaned_name,
        'stock_code': _parse_stock_code(stock_code),
        'take_profit': _parse_float(take_profit),
        'stop_loss': _parse_float(stop_loss),
        'risk_reward_ratio': _parse_float(risk_reward_ratio),
        'profit_amount': _parse_float(profit_amount),
        'is_success': (is_success or '').lower() == 'true',
        'failure_reason': _normalize_text(failure_reason),
        'strategy_tag': _normalize_text(strategy_tag),
        'summary': _normalize_text(summary),
        'lessons_learned': _normalize_text(lessons_learned),
        'notes': _normalize_text(notes),
    }


@recap_router.get('')
async def list_recaps():
    logger.info('GET /api/recaps')
    records = await RecapRepository.list_records()
    return success_response(timestamp=current_timestamp(), data={'records': [item.to_dict() for item in records]})


@recap_router.get('/{record_id}')
async def get_recap(record_id: int):
    logger.info(f'GET /api/recaps/{record_id}')
    record = await RecapRepository.get_record(record_id)
    if record is None:
        raise HTTPException(status_code=404, detail='复盘记录不存在')
    return success_response(timestamp=current_timestamp(), data={'record': record.to_dict()})


@recap_router.post('')
async def create_recap(
    review_date: str = Form(...),
    stock_name: str = Form(...),
    stock_code: str | None = Form(None),
    take_profit: str | None = Form(None),
    stop_loss: str | None = Form(None),
    risk_reward_ratio: str | None = Form(None),
    profit_amount: str | None = Form(None),
    is_success: str = Form('false'),
    failure_reason: str | None = Form(None),
    strategy_tag: str | None = Form(None),
    summary: str | None = Form(None),
    lessons_learned: str | None = Form(None),
    notes: str | None = Form(None),
    image: UploadFile | None = File(None),
):
    logger.info(f'POST /api/recaps {stock_name}')
    fields = _parse_recap_fields(
        review_date=review_date,
        stock_name=stock_name,
        stock_code=stock_code,
        take_profit=take_profit,
        stop_loss=stop_loss,
        risk_reward_ratio=risk_reward_ratio,
        profit_amount=profit_amount,
        is_success=is_success,
        failure_reason=failure_reason,
        strategy_tag=strategy_tag,
        summary=summary,
        lessons_learned=lessons_learned,
        notes=notes,
    )
    image_path = await _save_image(image)
    try:
        record_id = await RecapRepository.create_record(**fields, image_path=image_path)
    except Exception:
        _delete_image(image_path)
        raise
    return success_response(timestamp=current_timestamp(), data={'id': record_id, 'image_path': image_path})


@recap_router.put('/{record_id}')
async def update_recap(
    record_id: int,
    review_date: str = Form(...),
    stock_name: str = Form(...),
    stock_code: str | None = Form(None),
    take_profit: str | None = Form(None),
    stop_loss: str | None = Form(None),
    risk_reward_ratio: str | None = Form(None),
    profit_amount: str | None = Form(None),
    is_success: str = Form('false'),
    failure_reason: str | None = Form(None),
    strategy_tag: str | None = Form(None),
    summary: str | None = Form(None),
    lessons_learned: str | None = Form(None),
    notes: str | None = Form(None),
    keep_existing_image: str = Form('true'),
    image: UploadFile | None = File(None),
):
    logger.info(f'PUT /api/recaps/{record_id}')
    existing = await RecapRepository.get_record(record_id)
    if existing is None:
        raise HTTPException(status_code=404, detail='复盘记录不存在')

    fields = _parse_recap_fields(
        review_date=review_date,
        stock_name=stock_name,
        stock_code=stock_code,
        take_profit=take_profit,
        stop_loss=stop_loss,
        risk_reward_ratio=risk_reward_ratio,
        profit_amount=profit_amount,
        is_success=is_success,
        failure_reason=failure_reason,
        strategy_tag=strategy_tag,
        summary=summary,
        lessons_learned=lessons_learned,
        notes=notes,
    )

    new_image_path = await _save_image(image)
    if new_image_path:
        image_path = new_image_path
    elif (keep_existing_image or '').lower() != 'true':
        image_path = None
    else:
        image_path = existing.image_path

    try:
        updated = await RecapRepository.update_record(
            record_id=record_id,
            **fields,
            image_path=image_path,
        )
    except Exception:
        if new_image_path:
            _delete_image(new_image_path)
        raise
    if not updated:
        if new_image_path:
            _delete_image(new_image_path)
        raise HTTPException(status_code=404, detail='复盘记录不存在')

    old_image_path = existing.image_path
    if old_image_path and old_image_path != image_path:
        _delete_image(old_image_path)
    return success_response(timestamp=current_timestamp(), data={'id': record_id, 'image_path': image_path})


@recap_router.delete('/{record_id}')
async def delete_recap(record_id: int):
    logger.info(f'DELETE /api/recaps/{record_id}')
    existing = await RecapRepository.get_record(record_id)
    if existing is None:
        raise HTTPException(status_code=404, detail='复盘记录不存在')
    deleted = await RecapRepository.delete_record(record_id)
    if not deleted:
        raise HTTPException(status_code=404, detail='复盘记录不存在')
    _delete_image(existing.image_path)
    return success_response(timestamp=current_timestamp(), message='复盘记录已删除')
