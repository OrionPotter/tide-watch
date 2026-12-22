from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from api import monitor_routes
from api import recap_routes
from api.tools_routes import _content_disposition


def _recap_form(**overrides):
    data = {
        'review_date': '2026-03-28T10:30',
        'stock_name': 'Test Stock',
        'stock_code': 'sh600000',
        'take_profit': '12.5',
        'stop_loss': '9.8',
        'risk_reward_ratio': '2.0',
        'profit_amount': '1000',
        'is_success': 'true',
        'failure_reason': '',
        'strategy_tag': 'breakout',
        'summary': 'good',
        'lessons_learned': 'keep',
        'notes': 'note',
    }
    data.update(overrides)
    return data


class TestToolsHardening:
    def test_export_rejects_invalid_dates(self, client):
        payload = {'code': 'sh600000', 'format': 'csv', 'start_date': '2026-02-09', 'end_date': '2026-02-10'}

        for start_date, end_date in (
            ('2026-2-9', '2026-02-10'),
            ('2026-02-30', '2026-03-01'),
            ('2026-02-11', '2026-02-10'),
        ):
            invalid = dict(payload, start_date=start_date, end_date=end_date)
            response = client.post('/api/tools/export-kline', json=invalid)
            assert response.status_code == 400

    def test_export_content_disposition_is_sanitized(self, client):
        mock_stock = MagicMock()
        mock_stock.name = 'PF Bank'
        frame = pd.DataFrame({
            '日期': ['2026-02-10'],
            '开盘': [10.5],
            '收盘': [10.8],
            '最高': [11.0],
            '最低': [10.3],
            '成交量': [1000],
            '成交额': [10800],
        })
        malicious_code = 'sh600000"\r\nX-Injected: 1'
        payload = {
            'code': malicious_code,
            'format': 'csv',
            'start_date': '2026-02-09',
            'end_date': '2026-02-10',
        }

        with patch(
            'repositories.monitor_repository.MonitorStockRepository.get_by_code',
            new_callable=AsyncMock,
        ) as mock_stock_lookup, patch(
            'repositories.kline_repository.KlineRepository.export_kline_data',
            new_callable=AsyncMock,
        ) as mock_export:
            mock_stock_lookup.return_value = mock_stock
            mock_export.return_value = frame
            response = client.post('/api/tools/export-kline', json=payload)

        assert response.status_code == 200
        disposition = response.headers['content-disposition']
        assert disposition.startswith('attachment; filename="')
        assert '\r' not in disposition and '\n' not in disposition
        assert 'X-Injected' not in response.headers
        assert "filename*=UTF-8''" in disposition

    def test_content_disposition_exports_utf8_name(self):
        header = _content_disposition('贵州茅台.csv')
        assert 'filename=".csv"' in header
        assert "filename*=UTF-8''" in header
        assert '\r' not in header and '\n' not in header


class TestMonitorHardening:
    def test_partial_update_only_sends_provided_fields(self, client):
        with patch(
            'services.monitor_service.MonitorService.update_monitor_stock',
            new_callable=AsyncMock,
        ) as mock_update:
            mock_update.return_value = (True, 'updated')
            response = client.put('/api/monitor/stocks/sh600000', json={'name': 'Renamed'})

        assert response.status_code == 200
        mock_update.assert_awaited_once_with(
            'sh600000', name='Renamed', timeframe=None, pe_min=None, pe_max=None,
        )

    def test_update_rejects_empty_or_null_payloads(self, client):
        with patch(
            'services.monitor_service.MonitorService.update_monitor_stock',
            new_callable=AsyncMock,
        ) as mock_update:
            empty = client.put('/api/monitor/stocks/sh600000', json={})
            null_field = client.put('/api/monitor/stocks/sh600000', json={'name': None})

        assert empty.status_code == 400
        assert null_field.status_code == 400
        mock_update.assert_not_awaited()

    def test_update_kline_status_endpoint(self, client):
        with patch(
            'services.kline_service.KlineService.get_update_status',
            return_value={'running': True, 'processed': 3},
        ):
            response = client.get('/api/monitor/update-kline/status')

        assert response.status_code == 200
        assert response.json()['data'] == {'running': True, 'processed': 3}

    def test_update_kline_skips_when_already_running(self, client):
        with patch(
            'services.kline_service.KlineService.get_update_status',
            return_value={'running': True},
        ), patch('api.monitor_routes.create_task') as mock_create_task:
            response = client.post('/api/monitor/update-kline', json={'force_update': False})

        assert response.status_code == 200
        assert '正在运行' in response.json()['message']
        mock_create_task.assert_not_called()

    def test_clear_monitor_cache_forces_reload(self, client):
        with patch(
            'services.monitor_service.MonitorService.get_enriched_monitor_data',
            new_callable=AsyncMock,
        ) as mock_get_data:
            mock_get_data.return_value = [{'code': 'sh600000'}]
            client.get('/api/monitor')
            client.get('/api/monitor')
            assert mock_get_data.await_count == 1

            monitor_routes.clear_monitor_cache()
            client.get('/api/monitor')
            assert mock_get_data.await_count == 2


class TestRecapHardening:
    def _upload(self, filename, content):
        return UploadFile(file=BytesIO(content), filename=filename)

    @pytest.mark.asyncio
    async def test_save_image_validates_content_and_size(self, monkeypatch, work_dir):
        monkeypatch.setattr(recap_routes, 'UPLOAD_DIR', work_dir / 'recaps')

        with pytest.raises(HTTPException) as wrong_magic:
            await recap_routes._save_image(self._upload('fake.png', b'not a png'))
        assert wrong_magic.value.status_code == 400

        with pytest.raises(HTTPException) as empty:
            await recap_routes._save_image(self._upload('empty.png', b''))
        assert empty.value.status_code == 400

        oversized = b'\x89PNG\r\n\x1a\n' + b'0' * recap_routes.MAX_IMAGE_SIZE
        with pytest.raises(HTTPException) as too_large:
            await recap_routes._save_image(self._upload('big.png', oversized))
        assert too_large.value.status_code == 400

        saved_path = await recap_routes._save_image(
            self._upload('ok.png', b'\x89PNG\r\n\x1a\nrest')
        )
        assert saved_path.startswith('/static/uploads/recaps/')
        saved_file = work_dir / 'recaps' / saved_path.rsplit('/', 1)[-1]
        assert saved_file.is_file()
        recap_routes._delete_image(saved_path)
        assert not saved_file.exists()

    def test_delete_image_does_not_escape_upload_dir(self, monkeypatch, work_dir):
        upload_dir = work_dir / 'recaps'
        upload_dir.mkdir()
        monkeypatch.setattr(recap_routes, 'UPLOAD_DIR', upload_dir)
        outside = work_dir / 'outside.png'
        outside.write_bytes(b'keep')

        recap_routes._delete_image(f'/static/uploads/recaps/../../{outside.name}')
        recap_routes._delete_image('../outside.png')

        assert outside.exists()

    def test_invalid_numeric_rejected_before_saving_image(self, client):
        with patch('api.recap_routes._save_image', new_callable=AsyncMock) as mock_save:
            response = client.post(
                '/api/recaps',
                data=_recap_form(take_profit='NaN'),
                files={'image': ('ok.png', b'\x89PNG\r\n\x1a\nrest', 'image/png')},
            )

        assert response.status_code == 400
        mock_save.assert_not_awaited()

    def test_failed_update_removes_newly_saved_image(self, client):
        existing = SimpleNamespace(image_path=None)
        with patch(
            'repositories.recap_repository.RecapRepository.get_record',
            new_callable=AsyncMock,
        ) as mock_get, patch(
            'api.recap_routes._save_image',
            new_callable=AsyncMock,
        ) as mock_save, patch(
            'api.recap_routes._delete_image',
        ) as mock_delete, patch(
            'repositories.recap_repository.RecapRepository.update_record',
            new_callable=AsyncMock,
        ) as mock_update:
            mock_get.return_value = existing
            mock_save.return_value = '/static/uploads/recaps/new.png'
            mock_update.return_value = False
            response = client.put('/api/recaps/5', data=_recap_form())

        assert response.status_code == 404
        mock_delete.assert_called_once_with('/static/uploads/recaps/new.png')
