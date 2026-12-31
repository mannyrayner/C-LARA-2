"""A single production allowance for private Describe a picture practice.

All amounts are integer millionths of a US dollar. A committed reservation
survives redelivery, expiry, discarded attempts and missing provider responses.
"""
from datetime import datetime
from decimal import Decimal, ROUND_CEILING
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import PracticeFund, PracticeReservation
from .services import Conflict

LIMIT = 100_000_000
END = datetime(2027, 3, 1, tzinfo=ZoneInfo('Australia/Adelaide'))
PAUSED = 'Free picture practice is paused. No personal credits will be used.'
# One short description, a single 1024px thumbnail and 2,600 output tokens.
# Budget 65,536 inputs at $2/M and outputs at $10/M. ASR reserves the
# full 16k input at the audio tariff plus 2k output. No SDK retries.
REVIEW = 65_536 * 2 + 2_600 * 10
ASR = 16_000 * 3 + 2_000 * 5
# The speech endpoint does not return exact usage. Keep a conservative
# allowance per synthesis, including a possible second, near-silent take.
TAKE = 100_000
GUIDANCE = 16_384 * 2 + 1_400 * 10
HOLDS = {'transcribe': ASR, 'review': REVIEW, 'confirmed': REVIEW,
         'speech': 2 * TAKE + GUIDANCE}


def current():
    return PracticeFund.objects.filter(pk=1).first() or PracticeFund()


def mode(fund):
    if fund.mode == 'paid':
        return 'paid'
    if (fund.mode != 'sponsored' or timezone.now() >= END or
            fund.committed > LIMIT - REVIEW):
        return 'paused'
    return 'sponsored'


def project_key():
    key = (settings.OPENAI_API_KEY or '').strip()
    if not key:
        raise Conflict(PAUSED)
    return key


def check_rates(model, prices):
    from . import capture_ai, tts
    if (model not in {'gpt-6-sol', 'gpt-5'} or
            not 0 < Decimal(prices['input']) <= 2 or
            not 0 < Decimal(prices['output']) <= 10 or
            capture_ai.ASR_MODEL != 'gpt-4o-mini-transcribe' or
            tts.MODEL != 'gpt-4o-mini-tts'):
        raise Conflict(PAUSED)


@transaction.atomic
def reserve(study, stage, clip_id=None):
    """Called in the worker's claim transaction, before any provider I/O."""
    quote = study.result['practice']['quote']
    if not quote.get('sponsored'):
        return None
    if study.input_mode != 'practice' or timezone.now() >= END:
        raise Conflict(PAUSED)
    amount = HOLDS[stage]
    # Do not start recognition if even the following review cannot fit.
    room = amount + REVIEW if stage == 'transcribe' else amount
    # Admission and increment are one conditional write, even when two
    # different dictionaries submit their last affordable request together.
    changed = PracticeFund.objects.filter(pk=1, mode='sponsored',
        revision=quote['fund_revision'], committed__lte=LIMIT-room).update(
            committed=F('committed') + amount)
    if not changed:
        raise Conflict(PAUSED)
    token = salted_hmac('cd-picture-trial-v1', str(study.user_id), algorithm='sha256')
    return PracticeReservation.objects.create(
        key=f'{study.pk}:{stage}:{clip_id or ""}', fund_id=1,
        participant=token.hexdigest(), stage=stage, reserved=amount)


def metered(ticket, usage):
    if ticket.stage == 'transcribe' and getattr(usage, 'type', '') != 'tokens':
        return
    counts = [getattr(usage, name, None) for name in ('input_tokens', 'output_tokens')]
    if not all(type(n) is int and n > 0 for n in counts):
        return
    rates = (3, 5) if ticket.stage == 'transcribe' else (2, 10)
    settle(ticket, sum(n * rate for n, rate in zip(counts, rates)))


def speech(ticket, report):
    from . import tts
    attempts = report.get('attempts', [])
    if (report.get('uncertain_cost') or not attempts or
            any(a.get('outcome') not in {'usable', 'near_silent'} for a in attempts)):
        return
    allowance = TAKE * len(attempts) + (GUIDANCE if report.get('english_homographs') else 0)
    estimate = int((tts.report_cost(report) * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
    settle(ticket, max(allowance, estimate))


@transaction.atomic
def settle(ticket, used):
    # Always lock fund before receipt. Missing/uncertain results retain
    # their full hold. Unexpected tariffs stop future admissions.
    fund = PracticeFund.objects.select_for_update().get(pk=1)
    row = PracticeReservation.objects.select_for_update().get(pk=ticket.pk)
    if row.settled is not None or used <= 0:
        return
    if used > row.reserved:
        fund.mode = 'blocked'
        fund.revision += 1
        fund.save(update_fields=['mode', 'revision'])
        return
    row.settled = used
    row.save(update_fields=['settled'])
    fund.committed -= row.reserved - used
    fund.save(update_fields=['committed'])
