"""Build a vendor's report as a PDF and save it as a Fastmail draft. Used by the Draft email button and by the
scheduled job (mrp/management/commands/draft_vendor_orders.py)."""
import re

from . import drafts, pdf_reports, reports


def vendor_draft(result, vendor_id, *, qtys=None, user=None, prepared_by='', note='', today=None):
    """Save the draft for one vendor. Returns (signed, to, subject), or None for an unknown vendor.
    note, if given, is added to the subject (e.g. why an automatic draft came early)."""
    context = reports.vendor_report(result, vendor_id, qtys=qtys, user=user)
    if context is None:
        return None
    if prepared_by:
        context['requested_by'] = prepared_by
    today = today or context['today']
    pdf = pdf_reports.vendor_pdf(context)
    subject = f"Purchasing recommendation - {context['vendor_name']} - {today:%b} {today.day}, {today.year}"
    if note:
        subject += f' ({note})'
    filename = re.sub(r'[\\/:*?"<>|]+', ' ', context['vendor_name']).strip() + '.pdf'
    to = context['vendor'].email if context['vendor'] else ''
    signed = drafts.save_draft(subject=subject, to=to, pdf=pdf, filename=filename, sender_name=context['requested_by'])
    return signed, to, subject


def search_draft(result, text, status='', *, qtys=None, user=None, today=None):
    """Save the search report (the items matching the table's search box) as a draft. It is addressed to the
    vendor when every item has the same one, else the recipient is left empty. Returns (signed, to, subject)."""
    context = reports.search_report(result, text, status, qtys=qtys, user=user)
    today = today or context['today']
    pdf = pdf_reports.vendor_pdf(context)
    label = context['vendor_name'] if context['vendor_count'] == 1 and context['vendor_name'] else context['search']
    subject = f"Purchasing recommendation - {label} - {today:%b} {today.day}, {today.year}"
    filename = re.sub(r'[\\/:*?"<>|]+', ' ', f"Purchasing recommendation {context['search']}").strip() + '.pdf'
    to = context['vendor'].email if context['vendor'] else ''
    signed = drafts.save_draft(subject=subject, to=to, pdf=pdf, filename=filename, sender_name=context['requested_by'])
    return signed, to, subject
