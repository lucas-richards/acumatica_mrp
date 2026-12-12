"""What the printed reports contain, shared by the on-screen sheets, the PDFs and the email drafts."""
import datetime as dt
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from django.utils import timezone

from planning.mrp import urgency_key

from . import models

VENDOR_ROWS_PER_PAGE = 25


def parse_qty(value) -> Decimal:
    try:
        return max(Decimal(str(value or '0').replace(',', '').strip() or '0'), Decimal(0))
    except InvalidOperation:
        return Decimal(0)


def user_name(user) -> str:
    return (user.get_full_name() or user.get_username()) if getattr(user, 'is_authenticated', False) else ''


def item_report(result, sku, qty, needed_by=None, user=None):
    """The purchasing recommendation of one item, or None for an unknown item."""
    plan = next((p for p in result.all_plans if p.sku == sku), None)
    if plan is None:
        return None
    today = timezone.localdate()
    lead = plan.component.lead_time_days
    vendor = models.Vendor.objects.filter(vendor_id=plan.component.vendor_id).first() if plan.component.vendor_id else None
    return {
        'p': plan,
        'qty': qty,
        'with_order': plan.months_at_arrival_with(qty),
        'today': today,
        'needed_by': needed_by or today + dt.timedelta(days=lead or 0),
        'requested_by': user_name(user),
        'vendor': vendor,
    }


def vendor_report(result, vendor_id, qtys=None, user=None):
    """The one-vendor report (every item of the vendor, in the plan table's order), split into pages of
    VENDOR_ROWS_PER_PAGE rows; None for an unknown vendor. qtys maps SKU to the order quantity to show."""
    mine = [p for p in result.all_plans if p.component.vendor_id == vendor_id]
    vendor = models.Vendor.objects.filter(vendor_id=vendor_id).first()
    if not mine and vendor is None:
        return None
    name = (vendor.name if vendor else None) or (mine[0].component.vendor_name if mine else vendor_id)
    return {
        'vendor_id': vendor_id,
        'vendor_name': name,
        'vendor': vendor,
        **_report_rows(mine, qtys),
        'today': timezone.localdate(),
        'requested_by': user_name(user),
    }


def _report_rows(plans, qtys=None):
    """Rows for a report sheet, in the plan table's order (lowest months left with an order of 0 first), in pages."""
    rows = []
    for p in sorted(plans, key=urgency_key):
        qty = parse_qty(qtys[p.sku]) if qtys and p.sku in qtys else (p.suggested_qty if p.needs_order else Decimal(0))
        price = p.component.last_po_price
        rows.append(SimpleNamespace(p=p, qty=qty, with_order=p.months_at_arrival_with(qty), price=price,
                                    total=qty * price if price is not None else Decimal(0)))
    return {
        'pages': [rows[i:i + VENDOR_ROWS_PER_PAGE] for i in range(0, len(rows), VENDOR_ROWS_PER_PAGE)] or [[]],
        'order_qty': sum((r.qty for r in rows), Decimal(0)),   # the sum of the Order qty column
        'order_total': sum((r.total for r in rows), Decimal(0)),
        'unpriced': sum(1 for r in rows if r.qty > 0 and r.price is None),
    }


def matches_search(plan, text: str, status: str = '') -> bool:
    """The same rule as the plan table's filter box and status list (static/mrp/app.js)."""
    c = plan.component
    haystack = ' '.join([c.sku or '', c.description or '', c.vendor_name or '', c.vendor_id or '']).lower()
    if text and text not in haystack:
        return False
    if status == 'back ordered':
        return c.on_hand < 0
    return not status or plan.status.value.lower() == status


def search_report(result, text, status='', qtys=None, user=None):
    """A report of the items the table's search box matches (within the selected vendor, if any), from any vendor."""
    text, status = (text or '').strip().lower(), (status or '').strip().lower()
    plans = [p for p in result.plans if matches_search(p, text, status)]
    vendor_ids = {p.component.vendor_id for p in plans}
    single = next(iter(vendor_ids)) if len(vendor_ids) == 1 else None
    vendor = models.Vendor.objects.filter(vendor_id=single).first() if single else None
    return {
        'search': text,
        'status': status,
        'item_count': len(plans),
        'vendor_count': len(vendor_ids),
        'vendor_id': single or '',
        'vendor_name': (vendor.name if vendor else None) or (plans[0].component.vendor_name if single else ''),
        'vendor': vendor,
        **_report_rows(plans, qtys),
        'today': timezone.localdate(),
        'requested_by': user_name(user),
    }
