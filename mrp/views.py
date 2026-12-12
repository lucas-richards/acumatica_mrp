import datetime as dt
import json
import logging
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from acumatica.rest import AcumaticaError, RestClient
from planning.models import BASES

from . import drafts, exports, inventory_history, models, pdf_reports, reports, services, sync, vendor_drafts
from .roles import is_planner, planner_required, viewer_required

log = logging.getLogger('mrp')

def _query(options, **changes):
    params = {'vendor': options.vendor_id or ''}
    params.update(changes)
    params = {k: v for k, v in params.items() if v not in ('', None)}
    return '?' + urlencode(params) if params else ''


def _result(request):
    settings_obj = models.PlanSettings.load()
    return services.build_plan(services.options_from_query(request.GET, settings_obj), settings_obj)


def _plan_context(request):
    settings_obj = models.PlanSettings.load()
    options = services.options_from_query(request.GET, settings_obj)
    result = services.build_plan(options, settings_obj)
    # Vendors that have something to order, with how many items, most first
    names, counts = {}, {}
    for p in result.all_plans:
        vendor_id = p.component.vendor_id
        if vendor_id and p.needs_order:
            names[vendor_id] = (p.component.vendor_name or vendor_id) + ('' if p.component.vendor_active else ' (inactive)')
            counts[vendor_id] = counts.get(vendor_id, 0) + 1
    if options.vendor_id and options.vendor_id not in names:
        # Keep the vendor you picked visible even when nothing is due for it
        names[options.vendor_id] = next(((p.component.vendor_name or options.vendor_id)
                                         + ('' if p.component.vendor_active else ' (inactive)')
                                         for p in result.all_plans if p.component.vendor_id == options.vendor_id),
                                        options.vendor_id)
        counts[options.vendor_id] = 0
    ranked = sorted(names, key=lambda v: (-counts[v], names[v].lower()))
    return {
        'nav': 'plan',
        'result': result,
        'settings': settings_obj,
        'options': options,
        'is_planner': is_planner(request.user),
        'vendor_chips': [('', 'All vendors', None, _query(options, vendor=''))]
                        + [(v, names[v], counts[v], _query(options, vendor=v)) for v in ranked],
        'query': _query(options),
        'history_url': _history_url(),
        'last_sync': services.last_sync(),
        'acumatica_configured': sync.acumatica_configured(),
        'running_sync': sync.running_sync(),
    }


@require_GET
@viewer_required
def plan(request):
    context = _plan_context(request)
    # HTMX filter clicks swap only the plan content
    template = 'mrp/_plan_content.html' if request.headers.get('HX-Request') and not request.headers.get('HX-History-Restore-Request') else 'mrp/plan.html'
    return render(request, template, context)


@require_GET
@viewer_required
def breakdown(request, sku):
    settings_obj = models.PlanSettings.load()
    options = services.options_from_query(request.GET, settings_obj)
    result = services.build_plan(options, settings_obj)
    plan_row = next((p for p in result.all_plans if p.sku == sku), None)
    if plan_row is None:
        raise Http404('Unknown component')
    return render(request, 'mrp/_breakdown.html', {'plan': plan_row})



def _typed_qtys(request) -> dict:
    """Order quantities typed in the plan table ({"SKU": "qty"} as JSON in ?qtys=), so a report opened from
    the table starts with them; items not in it start with the suggestion as usual."""
    try:
        data = json.loads(request.GET.get('qtys') or '{}')
    except ValueError:
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


@require_GET
@viewer_required
def search_report(request):
    """A report of the items matching the table's search box (and status list): same sheet as the vendor
    report, but the items may come from several vendors, so there is no schedule."""
    text = request.GET.get('q', '').strip()
    if not text:
        return HttpResponse('<p class="sheet-hint">Type something in the search box first: the report lists '
                            'the items that match it.</p>')
    context = reports.search_report(_result(request), text, request.GET.get('status', ''), qtys=_typed_qtys(request),
                                    user=request.user)
    context['can_draft'] = is_planner(request.user)
    return render(request, 'mrp/_vendor_report.html', context)


@require_GET
@viewer_required
def vendor_report(request, vendor_id):
    """The one-vendor report: every item of the vendor, 25 to a page (shown in a pop-up and printed from there)."""
    context = reports.vendor_report(_result(request), vendor_id, qtys=_typed_qtys(request), user=request.user)
    if context is None:
        raise Http404('Unknown vendor')
    context['can_draft'] = is_planner(request.user)
    context['schedule'] = models.VendorSchedule.objects.filter(vendor_id=vendor_id).first()
    return render(request, 'mrp/_vendor_report.html', context)


@require_POST
@planner_required
def vendor_schedule(request):
    """Save how often a vendor is ordered from, and whether drafts are created automatically."""
    vendor_id = request.POST.get('vendor_id', '').strip()
    try:
        days = int(request.POST.get('order_every_days', ''))
    except ValueError:
        days = 0
    if not vendor_id or not 1 <= days <= 90:
        return JsonResponse({'ok': False, 'message': 'Order every must be between 1 and 90 days.'}, status=400)
    on = request.POST.get('auto_draft') in ('1', 'true', 'on')
    schedule, _ = models.VendorSchedule.objects.get_or_create(vendor_id=vendor_id)
    if on and (not schedule.auto_draft or schedule.next_due is None):
        schedule.next_due = services.today()              # turned on: the first draft is due now
    schedule.order_every_days, schedule.auto_draft, schedule.set_by = days, on, request.user
    schedule.save()
    return JsonResponse({'ok': True, 'message': 'Saved.', 'next_due': schedule.next_due.isoformat() if on and schedule.next_due else ''})


@require_GET
@viewer_required
def report(request, sku):
    """The purchasing recommendation sheet for one item (an A4 page, shown in a pop-up and printed from there)."""
    context = reports.item_report(_result(request), sku, reports.parse_qty(request.GET.get('qty')), user=request.user)
    if context is None:
        raise Http404('Unknown component')
    context['history_url'] = _history_url()
    context['can_draft'] = is_planner(request.user)
    return render(request, 'mrp/_report.html', context)


def _history_url():
    return settings.INVENTORY_HISTORY_URL or reverse('mrp:inventory_history')


@require_GET
@viewer_required
def inventory_history_json(request):
    """Two years of daily inventory levels for the item chart, read from Acumatica on each request."""
    sku = request.GET.get('sku', '').strip()
    if not sku:
        return JsonResponse({'error': 'SKU parameter is required.'}, status=400)
    try:
        client = RestClient(sync.acumatica_config())
        rows = client.generic_inquiry(settings.ACUMATICA['INVENTORY_HISTORY_GI'], select=inventory_history.GI_FIELDS,
                                      filter=inventory_history.odata_filter(sku))
    except AcumaticaError as exc:
        log.warning('Inventory history for %s failed: %s', sku, exc)
        return JsonResponse({'error': str(exc)}, status=502)
    return JsonResponse(inventory_history.build_history(rows, sku, services.today()))


@require_POST
@planner_required
def report_draft(request):
    """Save the report as a draft email in the planner's mailbox, with the PDF attached."""
    result = _result(request)
    today = timezone.localdate()
    kind = request.POST.get('kind')
    if kind == 'vendor':
        try:
            made = vendor_drafts.vendor_draft(result, request.POST.get('key', ''), qtys=_json_qtys(request.POST.get('qtys')),
                                              user=request.user)
        except drafts.DraftError as error:
            return JsonResponse({'ok': False, 'message': str(error)}, status=502)
        if made is None:
            raise Http404('Unknown vendor')
        signed, to, _subject = made
    elif kind == 'search':
        text = request.POST.get('key', '').strip()
        if not text:
            return JsonResponse({'ok': False, 'message': 'Type something in the search box first.'}, status=400)
        try:
            signed, to, _subject = vendor_drafts.search_draft(result, text, request.POST.get('status', ''),
                                                              qtys=_json_qtys(request.POST.get('qtys')), user=request.user)
        except drafts.DraftError as error:
            return JsonResponse({'ok': False, 'message': str(error)}, status=502)
    else:
        sku = request.POST.get('key', '')
        try:
            needed = dt.date.fromisoformat(request.POST.get('needed_by', ''))
        except ValueError:
            needed = None
        context = reports.item_report(result, sku, reports.parse_qty(request.POST.get('qty')), needed_by=needed,
                                      user=request.user)
        if context is None:
            raise Http404('Unknown component')
        pdf = pdf_reports.item_pdf(context, chart_png=pdf_reports.decode_data_url(request.POST.get('chart')))
        subject = f"Purchasing recommendation - {sku} - {today:%b} {today.day}, {today.year}"
        filename = f"Purchasing recommendation {sku} {today:%Y-%m-%d}.pdf"
        to = context['vendor'].email if context['vendor'] else ''
        try:
            signed = drafts.save_draft(subject=subject, to=to, pdf=pdf, filename=filename,
                                       sender_name=reports.user_name(request.user))
        except drafts.DraftError as error:
            return JsonResponse({'ok': False, 'message': str(error)}, status=502)
    notes = []
    if not to:
        notes.append('the vendor has no email on file, so no recipient yet')
    if not signed:
        notes.append("your Fastmail signature could not be read, so it has none")
    return JsonResponse({'ok': True, 'message': 'Draft saved in your Drafts folder'
                         + (' (' + '; '.join(notes) + ')' if notes else '') + '.'})


@require_POST
@planner_required
def set_usage(request):
    """HTMX: choose which monthly usage drives one item (basis) and/or set its custom usage, then give
    back that item's row."""
    sku = request.POST.get('sku', '')
    basis = request.POST.get('basis') or None
    if basis is not None and basis not in BASES:
        return HttpResponse('Unknown usage', status=400)
    options = services.default_options()
    if not next((p for p in services.build_plan(options).all_plans if p.sku == sku), None):
        raise Http404('Unknown item')
    custom = services._UNSET
    if 'custom' in request.POST:
        text = request.POST.get('custom', '').replace(',', '').strip()
        try:
            custom = Decimal(text) if text else None
            if custom is not None and (not custom.is_finite() or custom < 0):
                raise InvalidOperation
        except InvalidOperation:
            custom = services._UNSET          # not a number: leave it as it was
    services.set_usage_choice(sku, request.user, basis=basis, custom=custom)
    result = services.build_plan(options)
    plan_row = next(p for p in result.all_plans if p.sku == sku)
    return render(request, 'mrp/_plan_row.html', {
        'p': plan_row, 'is_planner': True, 'settings': models.PlanSettings.load(), 'query': '',
        'stock_label': 'Available' if result.inputs.uses_available else 'On hand'})


@require_POST
@planner_required
def warning_done(request):
    """HTMX: mark a vendor warning on one item as done (hidden for a week), then give back its row."""
    sku = request.POST.get('sku', '')
    flag = request.POST.get('flag', '')
    if flag not in services.VENDOR_WARNINGS:
        return HttpResponse('Unknown warning', status=400)
    options = services.default_options()
    if not next((p for p in services.build_plan(options).all_plans if p.sku == sku), None):
        raise Http404('Unknown item')
    services.acknowledge_warning(sku, flag, request.user)
    result = services.build_plan(options)
    plan_row = next(p for p in result.all_plans if p.sku == sku)
    return render(request, 'mrp/_plan_row.html', {
        'p': plan_row, 'is_planner': True, 'settings': models.PlanSettings.load(), 'query': '',
        'stock_label': 'Available' if result.inputs.uses_available else 'On hand'})


@require_GET
@viewer_required
def export_csv(request):
    settings_obj = models.PlanSettings.load()
    options = services.options_from_query(request.GET, settings_obj)
    result = services.build_plan(options, settings_obj)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="purchase-plan-{result.today:%Y-%m-%d}.csv"'
    exports.write_plan_csv(response, result)
    return response


def _back(request):
    target = request.POST.get('next') or reverse('mrp:plan')
    if not target.startswith('/') or target.startswith('//'):
        target = reverse('mrp:plan')
    return redirect(target)


@require_POST
@planner_required
def refresh(request):
    if not sync.acumatica_configured():
        messages.error(request, 'Acumatica is not connected yet. The planner is showing the sample or imported data.')
        return _back(request)
    try:
        sync.start_background_sync(request.user)
    except sync.SyncInProgress as exc:
        messages.warning(request, str(exc))
    return _back(request)


@require_GET
@viewer_required
def refresh_status(request):
    """HTMX poll target: the refresh banner while a sync runs; tells the page to reload when done."""
    running = sync.running_sync()
    if running:
        return render(request, 'mrp/_refresh_status.html', {'running': running})
    latest = models.SyncRun.objects.filter(source=models.SyncRun.ACUMATICA).first()
    if latest and latest.status == models.SyncRun.OK:
        messages.success(request, f'Refreshed from Acumatica ({sum(latest.counts.values()):,} rows'
                                  f'{", " + str(len(latest.warnings)) + " warnings" if latest.warnings else ""}).')
    elif latest:
        messages.error(request, f'Refresh failed; the previous data is still shown. {latest.error}')
    response = HttpResponse('')
    response['HX-Refresh'] = 'true'
    return response


def _json_qtys(raw):
    """The report's quantities sent as JSON {sku: qty}; anything else counts as none."""
    try:
        qtys = json.loads(raw or '{}')
    except ValueError:
        return {}
    return qtys if isinstance(qtys, dict) else {}
