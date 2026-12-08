import datetime as dt
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from mrp import drafts, models, reports, services, vendor_drafts

EARLY_WEEK = Decimal(7) / Decimal(30)     # an item below its lead time + 1 week triggers an early draft
EARLY_REPEAT_DAYS = 7                     # but not again within this many days of the last draft
STALE_HOURS = 26


def low_items(plans):
    """Items with something to order whose months of supply are below their lead time + 1 week."""
    return [p for p in plans if p.suggested_qty > 0 and p.months_of_supply is not None
            and p.months_of_supply < p.lead_time_months + EARLY_WEEK]


class Command(BaseCommand):
    help = ('Save a draft email (vendor report as a PDF) in Fastmail for each vendor on an auto-draft schedule that is '
            'due, or that has an item below its lead time + 1 week. Run daily from cron after the sync.')

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Print what would be drafted; save nothing.')
        parser.add_argument('--vendor', help='Only this vendor ID.')
        parser.add_argument('--force', action='store_true', help='Draft even if not due, and ignore stale data.')

    def handle(self, *args, dry_run=False, vendor=None, force=False, **options):
        sync = services.last_sync()
        if sync is None:
            raise CommandError('No planning data loaded yet.')
        if not force and timezone.now() - sync.finished_at > dt.timedelta(hours=STALE_HOURS):
            raise CommandError(f'The last Acumatica refresh ({sync.finished_at:%b %d %H:%M}) is older than '
                               f'{STALE_HOURS} hours; not drafting from stale numbers (use --force to override).')
        today = services.today()
        result = services.build_plan(services.default_options())
        schedules = models.VendorSchedule.objects.filter(auto_draft=True)
        if vendor:
            schedules = schedules.filter(vendor_id=vendor)
        failures = 0
        for schedule in schedules:
            mine = [p for p in result.all_plans if p.component.vendor_id == schedule.vendor_id]
            ordering = [p for p in mine if p.suggested_qty > 0]
            due = force or schedule.next_due is None or schedule.next_due <= today
            low = low_items(mine)
            recent = schedule.last_drafted and (today - schedule.last_drafted).days < EARLY_REPEAT_DAYS
            early = bool(low) and not recent and not due
            if not (due or early):
                self.stdout.write(f'{schedule.vendor_id}: not due (next {schedule.next_due}).')
                continue
            if not ordering:
                self.stdout.write(f'{schedule.vendor_id}: nothing to order; skipped.')
                if due:
                    self._advance(schedule, today, dry_run)
                continue
            note = f'early: {low[0].sku} is below its lead time + 1 week' if early else ''
            listing = ', '.join(f'{p.sku} x {p.suggested_qty:,.0f}' for p in ordering[:12]) + (' ...' if len(ordering) > 12 else '')
            if dry_run:
                self.stdout.write(f'{schedule.vendor_id}: would draft {len(ordering)} item(s) {"(" + note + ")" if note else ""}: {listing}')
                continue
            try:
                made = vendor_drafts.vendor_draft(
                    result, schedule.vendor_id, prepared_by=reports.user_name(schedule.set_by) if schedule.set_by else '',
                    note=note)
            except drafts.DraftError as error:
                failures += 1
                self.stderr.write(f'{schedule.vendor_id}: {error}')
                continue
            if made is None:
                continue
            signed, to, subject = made
            schedule.last_drafted = today
            schedule.save(update_fields=['last_drafted', 'updated_at'])
            # A draft covers this cycle. A scheduled one keeps the rhythm; an early or forced one restarts it.
            if early or force:
                schedule.next_due = today + dt.timedelta(days=schedule.order_every_days)
                schedule.save(update_fields=['next_due', 'updated_at'])
            else:
                self._advance(schedule, today, False)
            self.stdout.write(f'{schedule.vendor_id}: draft saved ({subject}); to {to or "nobody yet"}; '
                              f'{"signed" if signed else "no signature"}.')
        if failures:
            raise CommandError(f'{failures} draft(s) failed.')

    @staticmethod
    def _advance(schedule, today, dry_run):
        """Move next_due to the next future date on the vendor's rhythm."""
        if dry_run:
            return
        step = dt.timedelta(days=schedule.order_every_days)
        due = schedule.next_due or today
        while due <= today:
            due += step
        schedule.next_due = due
        schedule.save(update_fields=['next_due', 'updated_at'])
