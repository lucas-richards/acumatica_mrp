import datetime as dt
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from acumatica.rest import AcumaticaRequestError
from mrp import inventory_history as ih

TODAY = dt.date(2026, 12, 11)


def tx(day, qty, mult=1, uom='EACH', sku='AARM0010MK', desc='Ribbon pin'):
    return {'InventoryID': sku, 'Description': desc, 'ReleaseDate': f'{day}T10:15:00.04',
            'Quantity': f'{qty:.6f}', 'Multiplier': mult, 'UOM': uom}


class UomMultiplierTests(SimpleTestCase):
    def test_digits_in_the_uom_multiply(self):
        self.assertEqual(ih.uom_multiplier('ABC123', 'CS12'), 12)
        self.assertEqual(ih.uom_multiplier('ABC123', 'Box 6'), 6)

    def test_each_blank_and_no_digits_count_once(self):
        for uom in ('EACH', 'each', '', None, 'CASE'):
            self.assertEqual(ih.uom_multiplier('ABC123', uom), 1, uom)

    def test_exceptions_keep_the_line_quantity(self):
        self.assertEqual(ih.uom_multiplier('IDDCST01G5', 'CS12'), 1)   # listed as having a wrong UOM
        self.assertEqual(ih.uom_multiplier('ABCJ4', 'CS12'), 1)        # second-to-last letter J
        self.assertEqual(ih.uom_multiplier('ABCG2', 'CS12'), 1)        # second-to-last letter G
        self.assertEqual(ih.uom_multiplier('POP01CY', 'CS24'), 1)      # POP display


class DailyBalanceTests(SimpleTestCase):
    def test_window_is_two_years_inclusive(self):
        days = ih.window(TODAY)
        self.assertEqual(len(days), 731)
        self.assertEqual(days[0], dt.date(2024, 12, 11))
        self.assertEqual(days[-1], TODAY)

    def test_running_total_includes_history_before_the_window(self):
        days = ih.window(TODAY)
        rows = [tx('2022-12-31', 19), tx('2025-06-01', 5, mult=-1), tx('2025-06-01', 2, uom='CS12'), tx('', 99)]
        values = ih.daily_balances('AARM0010MK', rows, days)
        self.assertEqual(values[0], 19.0)                       # opening balance from 2022
        june1 = days.index(dt.date(2025, 6, 1))
        self.assertEqual(values[june1 - 1], 19.0)
        self.assertEqual(values[june1], 19 - 5 + 24)            # same-day issue and a case of 12 x 2
        self.assertEqual(values[-1], 38.0)                      # the undated line is ignored


class SpikeTests(SimpleTestCase):
    def test_quickly_reversed_receipt_is_taken_out(self):
        # +10,000 received, 9,900 of it reversed three days later: only the +100 stays
        series = [1000.0] * 10 + [11000.0] * 3 + [1100.0] * 10
        adjusted, anomalies = ih.suppress_reversed_spikes(series)
        self.assertEqual(adjusted[10:13], [1100.0] * 3)
        self.assertEqual(adjusted[-1], 1100.0)
        self.assertEqual(anomalies, [{'start_index': 10, 'end_index': 13, 'reported_inbound': 10000.0,
                                      'correction': 9900.0, 'retained_inbound': 100.0}])

    def test_reversal_that_keeps_too_much_is_not_a_spike(self):
        series = [100.0] * 10 + [10100.0] * 3 + [1100.0] * 10   # keeps 1,000: a real receipt plus a correction
        self.assertEqual(ih.suppress_reversed_spikes(series), (series, []))

    def test_receipt_without_correction_stays(self):
        series = [100.0] * 10 + [10100.0] * 10
        self.assertEqual(ih.suppress_reversed_spikes(series), (series, []))


class BuildHistoryTests(SimpleTestCase):
    def test_one_entry_per_sku_matched_by_prefix(self):
        rows = [tx('2025-01-02', 4, desc='Later'), tx('2023-03-01', 6, desc='First'),
                tx('2025-02-01', 3, sku='AARM0010MK-2', desc='Other')]
        data = ih.build_history(rows, 'AARM0010MK', TODAY)
        self.assertEqual([r['sku'] for r in data['inventory']], ['AARM0010MK', 'AARM0010MK-2'])
        row = data['inventory'][0]
        self.assertEqual(set(row), {'sku', 'desc', 'dates', 'qty', 'raw_qty', 'adjustments'})
        self.assertEqual(row['desc'], 'First')
        self.assertEqual((row['dates'][0], row['dates'][-1], len(row['dates'])), ('2024-12-11', '2026-12-11', 731))
        self.assertEqual((row['raw_qty'][0], row['raw_qty'][-1]), (6.0, 10.0))

    def test_no_transactions_gives_a_flat_line_without_raw_qty(self):
        row = ih.build_history([], 'NOPE', TODAY)['inventory'][0]
        self.assertEqual(row['sku'], 'NOPE')
        self.assertNotIn('raw_qty', row)
        self.assertEqual(set(row['qty']), {0.0})

    def test_filter_escapes_quotes(self):
        self.assertEqual(ih.odata_filter("O'BRIEN"), "startswith(InventoryID,'O''BRIEN')")


@mock.patch('mrp.services.today', return_value=TODAY)
@override_settings(ACUMATICA={'BASE_URL': 'https://erp.example.com', 'TENANT': 'Westridge', 'BRANCH': '',
                              'USERNAME': 'svc', 'PASSWORD': 'pw', 'TIMEOUT': 5, 'ENDPOINT': 'Default/24.200.001',
                              'MANUFACTURING_ENDPOINT': 'MANUFACTURING/24.200.001',
                              'INVENTORY_HISTORY_GI': 'LR - InventoryTransHist2'})
class InventoryHistoryViewTests(TestCase):
    url = '/inventory-history/json/'

    def setUp(self):
        user = User.objects.create_user('vic')
        user.groups.add(Group.objects.get(name='viewer'))
        self.client.force_login(user)

    def test_url_name(self, _today):
        self.assertEqual(reverse('mrp:inventory_history'), self.url)

    @mock.patch('mrp.views.RestClient')
    def test_reads_the_gi_with_a_prefix_filter(self, rest, _today):
        rest.return_value.generic_inquiry.return_value = [tx('2025-01-02', 4)]
        response = self.client.get(self.url, {'sku': 'AARM0010MK'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['inventory'][0]['raw_qty'][-1], 4.0)
        rest.return_value.generic_inquiry.assert_called_once_with(
            'LR - InventoryTransHist2', select=ih.GI_FIELDS, filter="startswith(InventoryID,'AARM0010MK')")
        rest.return_value.login.assert_not_called()   # OData needs no API session

    def test_sku_is_required(self, _today):
        self.assertEqual(self.client.get(self.url).status_code, 400)

    @mock.patch('mrp.views.RestClient')
    def test_acumatica_failure_is_a_502(self, rest, _today):
        rest.return_value.generic_inquiry.side_effect = AcumaticaRequestError('GI: HTTP 500: boom', 500)
        response = self.client.get(self.url, {'sku': 'X'})
        self.assertEqual(response.status_code, 502)
        self.assertIn('boom', response.json()['error'])

    def test_login_is_required(self, _today):
        self.client.logout()
        self.assertEqual(self.client.get(self.url, {'sku': 'X'}).status_code, 302)
