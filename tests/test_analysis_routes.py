from pathlib import Path
from unittest.mock import AsyncMock, patch

from utils.api_helpers import INTERNAL_ERROR_MESSAGE

ROOT = Path(__file__).resolve().parents[1]
SERVICE_PATH = 'services.fundamental_analysis_service.FundamentalAnalysisService'


class TestAnalysisRoutes:
    def test_list_analysis_reports_success(self, client):
        reports = [{'id': 1, 'code': 'sh600000'}]

        with patch(f'{SERVICE_PATH}.list_reports', new_callable=AsyncMock) as mock_list:
            mock_list.return_value = reports

            response = client.get('/api/analysis')

        assert response.status_code == 200
        data = response.json()
        assert data['status'] == 'success'
        assert data['data']['reports'] == reports

    def test_get_analysis_report_success(self, client):
        report = {'id': 3, 'code': 'sh600519', 'summary': 'ok'}

        with patch(f'{SERVICE_PATH}.get_report', new_callable=AsyncMock) as mock_get:
            mock_get.return_value = report

            response = client.get('/api/analysis/3')

        assert response.status_code == 200
        assert response.json()['data']['report'] == report
        mock_get.assert_called_once_with(3)

    def test_get_analysis_report_not_found(self, client):
        with patch(f'{SERVICE_PATH}.get_report', new_callable=AsyncMock) as mock_get:
            mock_get.return_value = None

            response = client.get('/api/analysis/99')

        assert response.status_code == 404
        mock_get.assert_called_once_with(99)

    def test_create_analysis_report_success(self, client):
        payload = {'code': 'sh600000'}
        result = {'id': 5, 'code': 'sh600000', 'report_type': 'fundamental', 'financial_period_count': 12}

        with patch(f'{SERVICE_PATH}.generate_analysis', new_callable=AsyncMock) as mock_generate:
            mock_generate.return_value = result

            response = client.post('/api/analysis', json=payload)

        assert response.status_code == 200
        assert response.json()['data'] == result
        mock_generate.assert_called_once_with(code='sh600000')

    def test_create_analysis_report_value_error(self, client):
        payload = {'code': 'sh600000'}

        with patch(f'{SERVICE_PATH}.generate_analysis', new_callable=AsyncMock) as mock_generate:
            mock_generate.side_effect = ValueError('bad input')

            response = client.post('/api/analysis', json=payload)

        assert response.status_code == 400
        assert response.json()['detail'] == 'bad input'

    def test_create_analysis_report_failure(self, client):
        payload = {'code': 'sh600000'}

        with patch(f'{SERVICE_PATH}.generate_analysis', new_callable=AsyncMock) as mock_generate:
            mock_generate.side_effect = RuntimeError('analysis failed')

            response = client.post('/api/analysis', json=payload)

        assert response.status_code == 500
        assert response.json()['detail'] == INTERNAL_ERROR_MESSAGE

    def test_delete_analysis_report_success(self, client):
        with patch(f'{SERVICE_PATH}.get_report', new_callable=AsyncMock) as mock_get, \
             patch(f'{SERVICE_PATH}.delete_report', new_callable=AsyncMock) as mock_delete:
            mock_get.return_value = {'id': 8}
            mock_delete.return_value = True

            response = client.delete('/api/analysis/8')

        assert response.status_code == 200
        assert response.json()['status'] == 'success'
        mock_get.assert_called_once_with(8)
        mock_delete.assert_called_once_with(8)

    def test_delete_analysis_report_not_found_before_delete(self, client):
        with patch(f'{SERVICE_PATH}.get_report', new_callable=AsyncMock) as mock_get:
            mock_get.return_value = None

            response = client.delete('/api/analysis/8')

        assert response.status_code == 404
        mock_get.assert_called_once_with(8)

    def test_delete_analysis_report_not_found_after_delete(self, client):
        with patch(f'{SERVICE_PATH}.get_report', new_callable=AsyncMock) as mock_get, \
             patch(f'{SERVICE_PATH}.delete_report', new_callable=AsyncMock) as mock_delete:
            mock_get.return_value = {'id': 8}
            mock_delete.return_value = False

            response = client.delete('/api/analysis/8')

        assert response.status_code == 404
        mock_delete.assert_called_once_with(8)

    def test_analysis_pages_use_fundamental_wording(self):
        templates = ROOT / 'templates'
        index_html = (templates / 'analysis.html').read_text(encoding='utf-8')
        form_html = (templates / 'analysis_form.html').read_text(encoding='utf-8')
        detail_html = (templates / 'analysis_detail.html').read_text(encoding='utf-8')
        navigation_html = (templates / '_navigation.html').read_text(encoding='utf-8')

        for html in (index_html, form_html, detail_html):
            assert '价格行为' not in html
        assert '基本面分析' in index_html
        assert '创建基本面分析' in form_html
        assert '基本面分析' in detail_html
        assert "('/analysis', '基本面'" in navigation_html
        assert 'K 线' not in form_html and 'K线数' not in index_html
        assert 'name="period"' not in form_html
