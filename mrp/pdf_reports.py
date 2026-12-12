"""The reports as A4 PDFs (for the email drafts). Mirrors the on-screen sheets in mrp/templates/mrp/_report.html
and _vendor_report.html; the numbers come from mrp.reports and the same display filters."""
import base64
import binascii
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .templatetags.mrp_format import lead_time, months, qty as fmt_qty

MARGIN = 12 * mm
WIDTH = A4[0] - 2 * MARGIN
INK = colors.HexColor('#000000')
NAVY = colors.HexColor('#1d2740')
HEAD_BG = colors.HexColor('#dde1ea')

NORMAL = ParagraphStyle('n', fontName='Helvetica', fontSize=9, leading=11, textColor=INK)
SMALL = ParagraphStyle('s', parent=NORMAL, fontSize=7.5, leading=9)
TITLE = ParagraphStyle('t', parent=NORMAL, fontName='Helvetica-Bold', fontSize=16, leading=20)
BIG = ParagraphStyle('b', parent=NORMAL, fontName='Helvetica-Bold', fontSize=14, leading=17)
HEAD = ParagraphStyle('h', parent=NORMAL, fontName='Helvetica-Bold', fontSize=8, leading=10)
H3 = ParagraphStyle('h3', parent=NORMAL, fontName='Helvetica-Bold', fontSize=9, leading=12, spaceBefore=6, spaceAfter=2)


def _s(value):
    return str(value)


def _date(value, fmt='%b %-d, %Y'):
    return value.strftime(fmt) if value else '—'


def _cell(text, style=SMALL):
    return Paragraph(_s(text).replace('&', '&amp;').replace('<', '&lt;'), style)


def _grid(data, widths, header_rows=1, font=7.5, spans=()):
    table = Table(data, colWidths=widths, repeatRows=header_rows)
    style = [
        ('FONT', (0, 0), (-1, -1), 'Helvetica', font),
        ('FONT', (0, 0), (-1, header_rows - 1), 'Helvetica-Bold', font - 0.5),
        ('BACKGROUND', (0, 0), (-1, header_rows - 1), HEAD_BG),
        ('GRID', (0, 0), (-1, -1), 0.6, colors.HexColor('#333333')),
        ('TEXTCOLOR', (0, 0), (-1, -1), INK),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    ]
    style.extend(spans)
    table.setStyle(TableStyle(style))
    return table


def _header(title, today, who, page=None):
    rows = [[_cell('Date', SMALL), _cell(_date(today, '%B %-d, %Y'), HEAD)],
            [_cell('Prepared by', SMALL), _cell(who or '—', HEAD)]]
    if page:
        rows.append([_cell('Page', SMALL), _cell(page, HEAD)])
    right = Table(rows, colWidths=[22 * mm, 42 * mm])
    right.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'RIGHT'), ('TOPPADDING', (0, 0), (-1, -1), 0),
                               ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
    head = Table([[Paragraph(title, TITLE), right]], colWidths=[WIDTH - 64 * mm, 64 * mm])
    head.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'BOTTOM'), ('LINEBELOW', (0, 0), (-1, -1), 1.5, NAVY),
                              ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0)]))
    return head


def _build(story):
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN,
                      bottomMargin=MARGIN, title='Purchasing recommendation').build(story)
    return buffer.getvalue()


def decode_data_url(value):
    """Bytes of an image sent as a data: URL (the chart canvas), or None."""
    if not value or ',' not in value:
        return None
    try:
        return base64.b64decode(value.split(',', 1)[1])
    except (binascii.Error, ValueError):
        return None


def _usage_label(p):
    return {'two_year': '2 year', 'custom': 'custom'}.get(p.usage_basis, '6 months')


BOLD_SMALL = ParagraphStyle('bs', parent=SMALL, fontName='Helvetica-Bold')


def usage_style(p, basis):
    return BOLD_SMALL if p.usage_basis == basis else SMALL


def vendor_pdf(context) -> bytes:
    """The vendor report (or the search report, when context has 'search'): 25 items to a page, header and
    column titles repeated on every page."""
    story = []
    pages = context['pages']
    vendor = context['vendor']
    search = context.get('search')
    several = bool(search) and context.get('vendor_count', 1) != 1
    title = 'Purchasing recommendation' if search else 'Vendor purchasing recommendation'
    heading = f'“{search}”' if search else context['vendor_name']
    for number, rows in enumerate(pages, start=1):
        story.append(_header(title, context['today'], context['requested_by'],
                             page=f'{number} of {len(pages)}'))
        story.append(Spacer(1, 3 * mm))
        name = Paragraph(_s(heading).replace('&', '&amp;').replace('<', '&lt;'), BIG)
        total = Paragraph('Order total&nbsp;&nbsp;$%s' % f"{context['order_total']:,.2f}",
                          ParagraphStyle('tot', parent=BIG, alignment=2))
        top = Table([[name, total]], colWidths=[WIDTH * 0.55, WIDTH * 0.45])
        top.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                 ('RIGHTPADDING', (0, 0), (-1, -1), 0)]))
        story.append(top)
        if several:
            details = [f"{context['item_count']} items", f"{context['vendor_count']} vendors"]
        elif search:
            details = [f"{context['item_count']} item{'s' if context['item_count'] != 1 else ''}",
                       f"Vendor {context['vendor_name']}", f"Vendor ID {context['vendor_id']}"]
        else:
            details = [f"Vendor ID {context['vendor_id']}"]
        if vendor and not vendor.active:
            details.append('Inactive in Acumatica')
        if vendor and vendor.lead_time_days:
            details.append(f"Vendor lead time {lead_time(vendor.lead_time_days)}")
        if vendor and vendor.email:
            details.append(vendor.email)
        details.append(f"Qty to order {context['order_qty']:,.0f}" if context['order_qty'] == int(context['order_qty'])
                       else f"Qty to order {context['order_qty']:,.2f}")
        story.append(Paragraph(' &nbsp;|&nbsp; '.join(d.replace('&', '&amp;').replace('<', '&lt;') for d in details), NORMAL))
        story.append(Paragraph('Items', H3))
        head1 = ['Item', 'Order qty', '2 yr / mo', '6 mo / mo', 'Avail + on order + in rec.', 'Months of inventory',
                 'Months when order arrives', '', 'Last PO', 'Last price']
        head2 = ['', '', '', '', '', '', 'Excl. order', 'Incl. order', '', '']
        data = [[_cell(h, HEAD) for h in head1], [_cell(h, HEAD) for h in head2]]
        for r in rows:
            p = r.p
            c = p.component
            if p.missing_for_months_left:
                excl = incl = f'Need {p.missing_for_months_left}'
            else:
                excl, incl = months(p.months_at_arrival), months(r.with_order)
            inventory = 'Back ordered' if c.on_hand < 0 else ('—' if p.months_of_supply is None else months(p.months_of_supply))
            last_po = (Paragraph(f"{fmt_qty(c.last_po_qty)}<br/><font size=\"6.5\">{_date(c.last_po_date)}</font>", SMALL)
                       if c.last_po_qty is not None else _cell('—'))
            price = '—' if r.price is None else f'${r.price:,.2f}'
            desc = (c.description or '')
            desc = desc[:25] + '…' if len(desc) > 26 else desc
            supply = Paragraph(f'{fmt_qty(p.stock_for_arrival)}<br/><font size="6">{fmt_qty(c.on_hand)} + '
                               f'{fmt_qty(c.on_order)} + {fmt_qty(c.in_receiving)}</font>'
                               + (f'<br/><font size="6">+ {fmt_qty(c.on_hold)} on hold</font>' if c.on_hold else ''), SMALL)
            item = _s(f'{p.sku} · {desc}').replace('&', '&amp;').replace('<', '&lt;')
            if several:
                item += '<br/><font size="6">%s</font>' % _s(c.vendor_name or c.vendor_id or 'No vendor').replace('&', '&amp;').replace('<', '&lt;')
            data.append([Paragraph(item, SMALL), _cell(fmt_qty(r.qty)),
                         _cell('—' if c.long_term_usage is None else fmt_qty(c.long_term_usage), usage_style(p, 'two_year')),
                         _cell(fmt_qty(c.issue_demand_per_month or 0), usage_style(p, 'six')),
                         supply, _cell(inventory), _cell(excl), _cell(incl), last_po, _cell(price)])
        widths = [44 * mm, 10 * mm, 13 * mm, 13 * mm, 22 * mm, 17 * mm, 17 * mm, 17 * mm, 17 * mm, 0]
        widths[-1] = WIDTH - sum(widths[:-1])
        spans = [('SPAN', (i, 0), (i, 1)) for i in (0, 1, 2, 3, 4, 5, 8, 9)] + [('SPAN', (6, 0), (7, 0))]
        story.append(_grid(data, widths, header_rows=2, spans=spans))
        if number < len(pages):
            story.append(PageBreak())
    return _build(story)


def item_pdf(context, chart_png=None) -> bytes:
    """The single-item sheet; the chart image (the on-screen canvas) is added when it was sent along."""
    p = context['p']
    c = p.component
    story = [_header('Purchasing recommendation', context['today'], context['requested_by']), Spacer(1, 3 * mm)]
    status_colors = {'Stockout risk': '#f4b4b4', 'Order soon': '#fbe08a', 'Covered': '#b7e3bd'}
    status = Table([[_cell(p.status.value, HEAD)]], colWidths=[34 * mm])
    status.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), colors.HexColor(status_colors.get(p.status.value, '#eeeeee'))),
                                ('BOX', (0, 0), (-1, -1), 1.2, INK), ('ALIGN', (0, 0), (-1, -1), 'CENTER')]))
    top = Table([[Paragraph(_s(p.sku).replace('&', '&amp;'), BIG), status]], colWidths=[WIDTH - 34 * mm, 34 * mm])
    top.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LEFTPADDING', (0, 0), (-1, -1), 0)]))
    story += [top, Paragraph(_s(c.description).replace('&', '&amp;'), NORMAL),
              Paragraph('Vendor: <b>%s</b>' % _s(c.vendor_name or 'No vendor').replace('&', '&amp;'), NORMAL), Spacer(1, 3 * mm)]
    order = Table([[Paragraph(f'<b>Quantity to order</b>&nbsp;&nbsp;{fmt_qty(context["qty"])}', BIG),
                    Paragraph(f'<b>Needed by</b>&nbsp;&nbsp;{_date(context["needed_by"])}', BIG)]],
                  colWidths=[WIDTH / 2, WIDTH / 2])
    order.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 1.2, NAVY), ('TOPPADDING', (0, 0), (-1, -1), 5),
                               ('BOTTOMPADDING', (0, 0), (-1, -1), 5)]))
    story.append(order)

    story.append(Paragraph('MONTHLY USAGE', H3))
    heads = ['2 year average', '6 months'] + (['Custom'] if c.custom_usage is not None else []) + ['Used for planning']
    vals = [fmt_qty(c.long_term_usage) if c.long_term_usage is not None else '—', fmt_qty(c.issue_demand_per_month or 0)]
    if c.custom_usage is not None:
        vals.append(fmt_qty(c.custom_usage))
    vals.append(f'{fmt_qty(p.usage_per_month)} / mo ({_usage_label(p)})')
    used_col = {'two_year': 0, 'six': 1, 'custom': 2}.get(p.usage_basis, 1)
    story.append(_grid([[_cell(h, HEAD) for h in heads], [_cell(v, NORMAL) for v in vals]], [WIDTH / len(heads)] * len(heads),
                       font=8.5, spans=[('BOX', (used_col, 1), (used_col, 1), 2, NAVY)]))

    story.append(Paragraph('STOCK AND SUPPLY', H3))
    since = f" since {_date(c.on_order_since)}" if c.on_order_since else ''
    row = [lead_time(c.lead_time_days), fmt_qty(c.on_hand) + (' (back ordered)' if c.on_hand < 0 else ''),
           fmt_qty(c.on_order) + since + (f" (+ {fmt_qty(c.on_hold)} on hold: {', '.join(c.on_hold_orders)})" if c.on_hold else ''),
           fmt_qty(c.in_receiving),
           'Back ordered' if c.on_hand < 0 else f'{months(p.months_of_supply)}']
    story.append(_grid([[_cell(h, HEAD) for h in ['Lead time', 'Available', 'On order', 'In Receiving', 'Months of supply']],
                        [_cell(v, NORMAL) for v in row]], [WIDTH / 5] * 5, font=8.5))
    story.append(Spacer(1, 2 * mm))
    if p.missing_for_months_left:
        arrive = with_order = f'Need {p.missing_for_months_left}'
    else:
        arrive, with_order = months(p.months_at_arrival), months(context['with_order'])
    last = f"{fmt_qty(c.last_po_qty)} on {_date(c.last_po_date)}" if c.last_po_qty is not None else '—'
    story.append(_grid([[_cell(h, HEAD) for h in ['Months left when an order arrives', 'Months left with this order', 'Last PO']],
                        [_cell(v, NORMAL) for v in (arrive, with_order, last)]], [WIDTH / 3] * 3, font=8.5))

    if p.breakdown:
        story.append(Paragraph('FINISHED GOODS AFFECTED', H3))
        data = [[_cell(h, HEAD) for h in ['Finished good', 'Qty per', 'Demand / mo', 'Stock', 'Last run']]]
        for r in p.breakdown[:6]:
            desc = f' · {r.fg_description[:40]}' if r.fg_description else ''
            data.append([_cell(f'{r.fg_sku}{desc}'), _cell(fmt_qty(r.qty_per)),
                         _cell('—' if r.fg_demand_per_month is None else fmt_qty(r.fg_demand_per_month)),
                         _cell(fmt_qty(r.fg_on_hand)),
                         _cell('—' if r.last_run_qty is None else f'{fmt_qty(r.last_run_qty)} ({_date(r.last_run_date)})')])
        story.append(_grid(data, [70 * mm, 18 * mm, 24 * mm, 22 * mm, WIDTH - 134 * mm]))
        if len(p.breakdown) > 6:
            story.append(Paragraph(f'and {len(p.breakdown) - 6} more', SMALL))

    if chart_png:
        try:
            story.append(KeepTogether([Paragraph('2 YEAR GRAPH INVENTORY LEVELS', H3),
                                       Image(io.BytesIO(chart_png), width=WIDTH, height=62 * mm)]))
        except Exception:
            pass          # a bad image should not stop the draft; the PDF just has no graph
    return _build(story)
