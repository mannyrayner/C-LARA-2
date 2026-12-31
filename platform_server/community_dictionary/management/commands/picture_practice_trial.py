from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.utils import timezone

from community_dictionary import photo_ai, practice_fund as trial
from community_dictionary.models import PracticeFund, PracticeReservation
from community_dictionary.services import Conflict


class Command(BaseCommand):
    help = 'Report, activate or pause the single $100 Describe a picture allowance.'

    def add_arguments(self, parser):
        parser.add_argument('action', nargs='?', choices=['status', 'enable', 'pause', 'paid'],
                            default='status')

    @transaction.atomic
    def handle(self, action, **options):
        if action != 'status':
            fund, _ = PracticeFund.objects.select_for_update().get_or_create(pk=1)
            if action == 'enable':
                if fund.mode == 'blocked' or timezone.now() >= trial.END or fund.committed > trial.LIMIT-trial.REVIEW:
                    raise CommandError(trial.PAUSED)
                try:
                    trial.project_key()
                    trial.check_rates(*photo_ai.pricing_configuration())
                except Conflict as exc:
                    raise CommandError(str(exc)) from exc
            if fund.mode == 'blocked':
                raise CommandError('Inspect the reservation overrun before changing modes.')
            new = {'enable': 'sponsored', 'pause': 'paused', 'paid': 'paid'}[action]
            if new != fund.mode:
                fund.mode = new
                fund.revision += 1
                fund.save(update_fields=['mode', 'revision'])
        fund = trial.current()
        rows = PracticeReservation.objects.all()
        # Count distinct accounts with review requests on different local
        # dates. Multiple clips, confirmations and retries are not visits.
        people = rows.filter(stage='review').values('participant').annotate(
            days=Count(TruncDate('created_at', tzinfo=trial.END.tzinfo), distinct=True))
        self.stdout.write(
            f'Mode {trial.mode(fund)} (configured {fund.mode}), '
            f'committed USD {Decimal(fund.committed)/1_000_000:.6f} of 100, '
            f'unsettled holds {rows.filter(settled=None).count()}, '
            f'participants {people.count()}, returning {people.filter(days__gt=1).count()}')
