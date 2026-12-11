"""Two-year daily inventory levels for the item chart.

A port of westridgeApp's planner endpoint (training/views.py: item_history_json and
_suppress_reversed_inventory_spikes), so the chart shows the same numbers as the
Planner > Inventory Level tab without calling that app. Keep the rules in step with it:

- Transactions come from the Generic Inquiry LR - InventoryTransHist2, matched by SKU prefix.
- Each one moves stock by Quantity x Multiplier. When the UOM is not EACH, that is multiplied
  again by the digits in the UOM (CS12 -> x12), except for the SKUs in WRONG_UOM_SKUS, SKUs whose
  second-to-last letter is J or G, and SKUs ending in CY (POP displays, "Case of 1").
- The balance is a running total from 0 over all history, sampled once per calendar day from
  two years back to today.
- Large receipts that are reversed within 14 days are taken out of `qty`; `raw_qty` keeps them.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Iterable, Optional

GI_FIELDS = ['InventoryID', 'Description', 'ReleaseDate', 'Quantity', 'Multiplier', 'UOM']

# SKUs whose transaction UOM does not reflect the pack size (from westridgeApp's planner)
WRONG_UOM_SKUS = frozenset([
    'IDDMLF02G5', 'IDDMLF02J4', 'IDDGLF07J2', 'IDDCSTP3C4', 'IDDCST01G5', 'IDDCST01J2', 'IDDCSFP3C4',
    'IDDCSF01G5', 'IDDCSF01J2', 'IDDCXLP3C4', 'IDDCXL01G5', 'IDDCXL01J2', 'IDDCXTP3C4', 'IDDCXT01G5',
    'IDDCXT01J2', 'IDDCASP3C4',
])

_DATE_FORMATS = ('%Y-%m-%d', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M:%S%z', '%m/%d/%Y')


def odata_filter(sku: str) -> str:
    return "startswith(InventoryID,'%s')" % sku.replace("'", "''")


def window(today: dt.date) -> list[dt.date]:
    """Every calendar day from two years back (730 days) to today, inclusive."""
    start = today - dt.timedelta(days=365 * 2)
    return [start + dt.timedelta(days=i) for i in range((today - start).days + 1)]


def _date(value: Any) -> Optional[dt.date]:
    raw = str(value or '')[:19]
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _float(value: Any, default: float) -> float:
    try:
        return float(value if value not in (None, '') else default)
    except (TypeError, ValueError):
        return default


def uom_multiplier(sku: str, uom: Any) -> int:
    uom = str(uom or '').strip()
    if not uom or uom.upper() == 'EACH':
        return 1
    if sku in WRONG_UOM_SKUS or (len(sku) >= 2 and sku[-2].upper() in ('J', 'G')) or sku.upper().endswith('CY'):
        return 1
    digits = ''.join(ch for ch in uom if ch.isdigit())
    return int(digits) if digits else 1


def daily_balances(sku: str, transactions: Iterable[dict], days: list[dt.date]) -> list[float]:
    """Running balance at the end of each day. Transactions without a date are ignored."""
    dated = []
    for tx in transactions:
        day = _date(tx.get('ReleaseDate'))
        if day is None:
            continue
        effect = _float(tx.get('Quantity'), 0.0) * _float(tx.get('Multiplier'), 1.0)
        dated.append((day, effect * uom_multiplier(sku, tx.get('UOM'))))
    dated.sort(key=lambda pair: pair[0])

    running, i, out = 0.0, 0, []
    for day in days:
        while i < len(dated) and dated[i][0] <= day:
            running += dated[i][1]
            i += 1
        out.append(running)
    return out


def suppress_reversed_spikes(qty, max_correction_days=14, spike_factor=5.0):
    """Remove only large inbound moves that are quickly reversed.

    The returned series keeps the likely intended remainder of the inbound move: +10,000
    followed by -9,000 becomes a +1,000 move. A large receipt with no matching correction is
    left alone. (Verbatim port of westridgeApp's _suppress_reversed_inventory_spikes.)
    """
    values = [float(value) for value in qty]
    if len(values) < 3:
        return values, []

    deltas = [values[i] - values[i - 1] for i in range(1, len(values))]
    positive_moves = sorted(delta for delta in deltas if delta > 0)
    if not positive_moves:
        return values, []

    # The largest receipt is left out of the baseline so a spike cannot inflate its own threshold
    baseline_moves = positive_moves[:-1]
    midpoint = len(baseline_moves) // 2
    if not baseline_moves:
        typical_inbound = 0.0
    elif len(baseline_moves) % 2:
        typical_inbound = baseline_moves[midpoint]
    else:
        typical_inbound = (baseline_moves[midpoint - 1] + baseline_moves[midpoint]) / 2

    # With sparse history the normal stock level is a second reference
    sorted_levels = sorted(abs(value) for value in values)
    typical_level = sorted_levels[len(sorted_levels) // 2]
    reference = max(typical_inbound, typical_level * 0.25, 1.0)
    spike_threshold = max(reference * spike_factor, typical_level * 3)

    adjusted = values[:]
    anomalies = []
    used_corrections = set()
    for delta_index, inbound in enumerate(deltas):
        if inbound < spike_threshold:
            continue
        last_index = min(len(deltas), delta_index + max_correction_days + 1)
        for correction_index in range(delta_index + 1, last_index):
            if correction_index in used_corrections:
                continue
            correction = -deltas[correction_index]
            if correction <= 0:
                continue
            intended_remainder = inbound - correction
            if correction < inbound * 0.70 or correction > inbound * 1.05:
                continue
            if abs(intended_remainder) > reference * 2:
                continue
            # A delta at index k changes the balance point at k + 1
            for point_index in range(delta_index + 1, correction_index + 1):
                adjusted[point_index] -= correction
            used_corrections.add(correction_index)
            anomalies.append({
                'start_index': delta_index + 1,
                'end_index': correction_index + 1,
                'reported_inbound': inbound,
                'correction': correction,
                'retained_inbound': intended_remainder,
            })
            break

    return adjusted, anomalies


def build_history(rows: Iterable[dict], sku_query: str, today: dt.date) -> dict:
    """The chart's JSON: {"inventory": [{sku, desc, dates, qty, raw_qty, adjustments}, ...]}.

    One entry per SKU that starts with `sku_query`, in the order the GI returned them. With no
    transactions at all, a flat zero line without raw_qty (the chart then says so)."""
    days = window(today)
    dates = [d.strftime('%Y-%m-%d') for d in days]
    groups: dict[str, list[dict]] = {}
    for tx in rows:
        sku = tx.get('InventoryID')
        if sku:
            groups.setdefault(sku, []).append(tx)

    inventory = []
    for sku, txs in groups.items():
        raw = daily_balances(sku, txs, days)
        adjusted, anomalies = suppress_reversed_spikes(raw)
        # Description of the earliest-dated transaction, as the planner shows it
        first = sorted(txs, key=lambda t: (_date(t.get('ReleaseDate')) is None, _date(t.get('ReleaseDate')) or today))[0]
        inventory.append({
            'sku': sku,
            'desc': first.get('Description') or '',
            'dates': dates,
            'qty': adjusted,
            'raw_qty': raw,
            'adjustments': anomalies,
        })
    if not inventory:
        inventory = [{'sku': sku_query, 'dates': dates, 'qty': [0.0] * len(dates)}]
    return {'inventory': inventory}
