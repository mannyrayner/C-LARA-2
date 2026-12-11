"""Durable monetary observations, independent of expiring provider drafts.

Minimal append-only receipts use the existing dictionary audit table. They contain
no prompts, media or credentials, are excluded from normal history/exports, and
never debit credits. Mirrors and receipt revisions share the same operation key.
"""
import hashlib
import json
from contextvars import ContextVar
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import models

PREFIX = 'accounting_'
RECONCILIATION = PREFIX + 'reconciliation'
COVERAGE = PREFIX + 'coverage'
ZERO = Decimal('0')
_sink = ContextVar('cost_receipt_read_sink', default=None)
_mirror_cache = ContextVar('cost_receipt_mirrors', default=None)


class Conflict(ValueError):
    pass


def amount(value):
    try:
        value = Decimal(str(value))
        return value if value.is_finite() and ZERO <= value <= 1000000 else None
    except (ValueError, TypeError, InvalidOperation):
        return None


def decode(event):
    try:
        value = json.loads(event.detail)
        if not isinstance(value, dict) or value.get('v') != 1:
            raise ValueError
        return value
    except (ValueError, TypeError):
        return None


def append(dictionary_id, actor_id, action, value):
    sink = _sink.get()
    if sink is not None:
        sink.append(value)
        return None
    if transaction.get_connection().in_atomic_block:
        # Workers may hold a receipt lock while another worker holds its
        # dictionary lock. Insert the audit FK only after those locks release.
        # The start observation commits before provider I/O; a later rollback
        # therefore leaves an explicitly unresolved attempt, not a false zero.
        transaction.on_commit(lambda: append_now(dictionary_id, actor_id, action, value))
        return None
    return append_now(dictionary_id, actor_id, action, value)


def append_now(dictionary_id, actor_id, action, value):
    detail = json.dumps({'v': 1, **value}, sort_keys=True, separators=(',', ':'))
    if len(detail) > 400:
        raise ValueError('Accounting receipt exceeds its storage limit.')
    # Concurrent identical observations may both append; readers deduplicate by
    # operation identity. No receipt or credit-account row lock is acquired here.
    last = models.Event.objects.filter(dictionary_id=dictionary_id, action=action).first()
    if last is None or last.detail != detail:
        return models.Event.objects.create(dictionary_id=dictionary_id, actor_id=actor_id,
            action=action, detail=detail)
    return last


def start_dictionary(dictionary):
    append(dictionary.pk, dictionary.owner_id, COVERAGE,
        {'since': timezone.now().isoformat()})


def observe(row):
    """Copy only accounting fields. Called on save and before draft deletion."""
    from projects.models import AIUsageCharge
    from .capture import charge_request_type

    if isinstance(row, models.CaptureSpeech):
        parent = models.PictureCapture.objects.filter(pk=row.capture_id).first()
        if parent:
            observe(parent)
        return
    if isinstance(row, models.PortSpeech):
        parent = models.PortItem.objects.filter(pk=row.item_id).first()
        if parent:
            observe(parent)
            if parent.run.port.target_id is not None and row.started_at:
                key = f'port:{parent.pk}:speech:{row.pk}:flow'
                state = ('pending' if row.status == 'running' else
                    'unavailable' if row.status == 'failed' and not row.report else 'recorded')
                append(parent.run.port.target_id, parent.run.port.user_id,
                    PREFIX + 'r' + hashlib.sha256(key.encode()).hexdigest()[:28],
                    {'key':key, 'at':row.started_at.isoformat(), 'state':state,
                     'amount':'0' if state == 'recorded' else None,
                     'provider':row.report.get('provider', 'openai')})
        return
    family = {models.ImageStudy: 'image', models.AudioStudy: 'tts', models.PhotoStudy: 'photo',
              models.PictureCapture: 'capture', models.PortItem: 'port'}.get(type(row))
    if family is None:
        return
    if family == 'port':
        dictionary_id, user_id = row.run.port.target_id, row.run.port.user_id
        if dictionary_id is None:
            # A copy quote precedes creation of its destination. It has made no
            # provider request; the worker records costs after confirmation.
            return
        at = row.started_at or row.run.created_at
    else:
        dictionary_id, user_id, at = row.dictionary_id, row.user_id, row.created_at
    identity = f'{family}:{row.pk}'
    prefixes = [identity]
    if family == 'image':
        prefixes.append(f'capture:{row.pk}')
    from django.db.models import Q
    query = Q(pk__in=[])
    for prefix in prefixes:
        query |= Q(request_type=prefix) | Q(request_type__startswith=prefix + ':')
    cache = _mirror_cache.get()
    mirrors = (sum((cache.get((prefix, user_id), []) for prefix in prefixes), [])
        if cache is not None else list(AIUsageCharge.objects.filter(query, user_id=user_id)))

    def mirror(prefix):
        charges = [c for c in mirrors if c.request_type == prefix or c.request_type.startswith(prefix + ':')]
        if not charges or any('placeholder' in c.notes.lower() for c in charges):
            return None
        # A receipt is authoritative when present. Duplicate mirror rows of the
        # same request are not additional provider requests.
        unique = {}
        for c in charges:
            old = unique.get(c.request_type)
            if old is not None and old != c.cost_usd:
                return None
            unique[c.request_type] = c.cost_usd
        return sum(unique.values(), ZERO)

    observed = []

    def add(stage, value, state='recorded', provider='openai'):
        value = amount(value)
        if value is None and state == 'recorded':
            state = 'unavailable'
        key = identity + ':' + stage
        action = PREFIX + 'r' + hashlib.sha256(key.encode()).hexdigest()[:28]
        data = {'key': key, 'at': at.isoformat(), 'amount': str(value) if value is not None else None,
                'state': state, 'provider': provider}
        append(dictionary_id, user_id, action, data)
        observed.append((stage, value, state))

    if family in {'tts', 'photo', 'image'}:
        meta = row.usage.get('lemma_picture') if family == 'image' else None
        if isinstance(meta, dict):
            for stage in ('planning', 'image'):
                if meta.get(stage + '_started'):
                    prefix = f'capture:{row.pk}:lemma_picture_plan' if stage == 'planning' else identity
                    value = meta.get(stage + '_cost')
                    add(stage, value if value is not None else mirror(prefix),
                        'recorded' if meta.get('finished') or value is not None else 'pending')
            if meta.get('started') and not meta.get('finished'):
                add('flow', None, 'pending')
            elif meta.get('finished'):
                add('flow', ZERO)
            return
        value = row.cost_usd if row.cost_usd is not None else mirror(identity)
        synthesis = getattr(row, 'synthesis', {})
        if value is not None or getattr(row, 'accounted', False) or row.status not in {'waiting', 'estimate', 'discarded'}:
            add('provider', value, 'pending' if row.status == 'processing' and value is None else 'recorded',
                synthesis.get('provider', 'openai'))
        if family == 'image':
            plan = mirror(f'capture:{row.pk}:lemma_picture_plan')
            if plan is not None:
                add('planning', plan)
        if family == 'tts':
            add('uncertain', None if synthesis.get('uncertain_cost') else ZERO,
                'unavailable' if synthesis.get('uncertain_cost') else 'recorded', synthesis.get('provider', 'openai'))
    elif family == 'capture':
        used = set()
        for stage, usage in row.usage.items():
            if isinstance(usage, dict) and 'cost_usd' in usage:
                key = charge_request_type(row, stage)
                value = usage['cost_usd']
                add(stage, value if value is not None else mirror(key))
                used.add(key)
        for speech in row.speech.all():
            key = charge_request_type(row, f'speech:{speech.pk}')
            fields = [amount(speech.report[k]) for k in ('guidance_cost_usd', 'speech_cost_usd') if k in speech.report]
            value = sum(fields, ZERO) if fields and all(v is not None for v in fields) else mirror(key)
            if value is not None or speech.status not in {'waiting', 'discarded'}:
                add(f'speech:{speech.pk}', value,
                    'unavailable' if speech.report.get('uncertain_cost') else
                    'pending' if speech.status in {'processing', 'running'} else 'recorded', speech.report.get('provider', 'openai'))
            used.add(key)
        for charge in mirrors:
            if charge.request_type not in used:
                add(charge.request_type[len(identity) + 1:], mirror(charge.request_type), provider=charge.provider)
        if row.status in {'processing', 'finishing'}:
            add('flow', None, 'pending')
        elif row.status in {'failed', 'unclear'}:
            add('flow', None, 'unavailable')
        elif observed or row.status not in {'waiting', 'approved', 'discarded'}:
            add('flow', ZERO)
    elif family == 'port':
        for stage, field in (('text', 'translation_cost'), ('audio', 'audio_cost')):
            value = mirror(identity + ':' + stage)
            if value is not None or getattr(row, field):
                add(stage, value if value is not None else getattr(row, field))
        add('uncertain', None if row.uncertain_cost else ZERO,
            'unavailable' if row.uncertain_cost else 'recorded')
        if row.started_at and row.finished_at is None and row.status not in {'ready', 'saved', 'failed', 'cancelled'}:
            add('flow', None, 'pending')
        elif row.status == 'failed' and not observed:
            add('flow', None, 'unavailable')
        elif observed or row.finished_at:
            add('flow', ZERO)


def retained_observations(dictionary):
    """Read legacy receipts without writing on GET, using the same serializer."""
    # The observer is deliberately reused through an injected sink, not signals
    # or a provider call. ContextVar keeps simultaneous web reads independent.
    from projects.models import AIUsageCharge
    from django.db.models import Q
    rows, keys = [], set()
    for model, family in ((models.ImageStudy, 'image'), (models.AudioStudy, 'tts'),
                          (models.PhotoStudy, 'photo'), (models.PictureCapture, 'capture')):
        query = model.objects.filter(dictionary=dictionary)
        if model is models.PictureCapture:
            query = query.prefetch_related('speech')
        for row in query:
            rows.append(row)
            keys.add((f'{family}:{row.pk}', row.user_id))
            if family == 'image':
                keys.add((f'capture:{row.pk}', row.user_id))
    ports = models.PortItem.objects.filter(Q(run__port__destination=dictionary) |
        Q(run__port__source=dictionary, run__port__is_description_batch=True) |
        Q(run__port__source=dictionary, run__port__is_audio_batch=True)).select_related('run__port')
    for row in ports:
        rows.append(row)
        keys.add((f'port:{row.pk}', row.run.port.user_id))
    cache, keys = {}, list(keys)
    for offset in range(0, len(keys), 80):
        query = Q(pk__in=[])
        for prefix, user_id in keys[offset:offset + 80]:
            query |= (Q(request_type=prefix) | Q(request_type__startswith=prefix + ':')) & Q(user_id=user_id)
        for charge in AIUsageCharge.objects.filter(query):
            bits = charge.request_type.split(':', 2)
            cache.setdefault((':'.join(bits[:2]), charge.user_id), []).append(charge)
    result = []
    token = _sink.set(result)
    mirror_token = _mirror_cache.set(cache)
    try:
        for row in rows:
            observe(row)
    finally:
        _sink.reset(token)
        _mirror_cache.reset(mirror_token)
    return result


def all_observations(dictionary):
    result = []
    for event in models.Event.objects.filter(dictionary=dictionary,
            action__startswith=PREFIX + 'r').exclude(action=RECONCILIATION).order_by('pk'):
        result.append(decode(event))
    return result + retained_observations(dictionary)


def receipt_summary(dictionary, *, after=None, observations=None):
    groups, damaged = {}, False
    for value in all_observations(dictionary) if observations is None else observations:
        if value is None:
            damaged = True
        else:
            groups.setdefault(value.get('key'), []).append(value)
    total, missing, pending, count = ZERO, int(damaged), 0, 0
    for key, versions in groups.items():
        if not key:
            missing += 1
            continue
        at = parse_datetime(versions[-1].get('at', ''))
        if at is None or timezone.is_naive(at):
            missing += 1
            continue
        if after is not None and at <= after:
            continue
        settled = [v for v in versions if v.get('state') == 'recorded' and amount(v.get('amount')) is not None]
        values = [amount(v['amount']) for v in settled]
        count += 1
        # Some receipts accumulate several synthesis attempts/shared-word clips.
        # They are successive totals, not independent charges. A reduction is
        # ambiguous and requires explicit reconciliation, never silent overwrite.
        if values and all(a <= b for a, b in zip(values, values[1:])):
            total += values[-1]
            if versions[-1].get('state') == 'pending':
                pending += 1
            elif versions[-1].get('state') == 'unavailable':
                missing += 1
        elif values:
            missing += 1
        elif versions[-1].get('state') == 'pending':
            pending += 1
        else:
            missing += 1
    return {'amount': total, 'missing': missing, 'pending': pending, 'attempts': count}


def reconciliation(dictionary):
    event = models.Event.objects.filter(dictionary=dictionary, action=RECONCILIATION).first()
    if event is None:
        return None
    data = decode(event)
    if data is None:
        return {'id': event.pk, 'mode': 'unavailable', 'source': 'Accounting record unavailable.'}
    return {**data, 'id': event.pk}


def covered_fingerprint(observations, through):
    """Bind a reconstruction to the covered receipts, including unsettled ones.

    Identical durable copies and surviving drafts have the same identity. A later
    result or state change invalidates the estimate instead of silently absorbing
    a newly reported charge into an already reconstructed period.
    """
    latest = {}
    for value in observations:
        if value is None:
            latest['damaged'] = None
            continue
        at = parse_datetime(value.get('at', ''))
        if at is None or timezone.is_naive(at):
            latest['damaged'] = None
        elif at <= through:
            key = value.get('key') or 'damaged'
            cost = amount(value.get('amount'))
            # Durable JSON has a schema version; the read-only serializer does
            # not. Compare the accounting fields at stored decimal precision.
            latest[key] = {'key':key, 'at':at.isoformat(),
                'state':value.get('state'), 'provider':value.get('provider'),
                'amount':str(cost.normalize()) if cost is not None else None}
    content = json.dumps(latest, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(content.encode()).hexdigest()


@transaction.atomic
def reconcile(dictionary, actor, *, previous, mode, value, through, source):
    models.Dictionary.objects.select_for_update().get(pk=dictionary.pk)
    current = reconciliation(dictionary)
    if (current['id'] if current else 0) != previous:
        raise Conflict('The accounting record changed. Reload before saving.')
    if mode not in {'estimate', 'unavailable'} or not source.strip():
        raise ValueError('Choose an estimate or unavailable and explain its source.')
    if timezone.is_naive(through) or through > timezone.now() or through < dictionary.created_at:
        raise ValueError('The coverage cutoff must be between resource creation and now.')
    cost = amount(value) if mode == 'estimate' else None
    if mode == 'estimate' and cost is None:
        raise ValueError('An estimate needs a valid nonnegative amount.')
    if mode == 'estimate':
        # Do not hide future stages of a request still covered by this cutoff.
        # Retention expiry is not a worker lease. The worker recovery window is
        # 15 minutes; old interrupted states may be reconstructed, with their
        # receipt fingerprint ensuring any later result requires fresh review.
        recent = timezone.now() - timedelta(minutes=15)
        active = {'processing', 'finishing', 'running', 'analysing', 'generating'}
        for model in (models.ImageStudy, models.AudioStudy, models.PhotoStudy, models.PictureCapture):
            if model.objects.filter(dictionary=dictionary, created_at__lte=through,
                    created_at__gte=recent, status__in=active).exists():
                raise Conflict('Wait for active requests to finish before reconciling their period.')
        from django.db.models import Q
        target = (Q(run__port__destination=dictionary) |
            Q(run__port__source=dictionary, run__port__is_description_batch=True) |
            Q(run__port__source=dictionary, run__port__is_audio_batch=True))
        if models.PortItem.objects.filter(target, started_at__lte=through,
                started_at__gte=recent, status__in=active).exists() or \
                models.PortSpeech.objects.filter(target, started_at__lte=through,
                    started_at__gte=recent, status='running').exists():
            raise Conflict('Wait for active requests to finish before reconciling their period.')
    # This path already owns the dictionary lock; appending inside the same
    # transaction makes the expected-revision check and correction atomic.
    return append_now(dictionary.pk, actor.pk, RECONCILIATION,
        {'mode': mode, 'amount': str(cost) if cost is not None else None,
         'through': through.isoformat(), 'source': source.strip(), 'previous': previous,
         'covered': covered_fingerprint(all_observations(dictionary), through)})


def api_information(dictionary):
    observations = all_observations(dictionary)
    known = receipt_summary(dictionary, observations=observations)
    historical = reconciliation(dictionary)
    if historical:
        historical['through_at'] = parse_datetime(historical.get('through', ''))
    coverage = models.Event.objects.filter(dictionary=dictionary, action=COVERAGE).last()
    coverage = decode(coverage) if coverage else None
    since = parse_datetime(coverage.get('since', '')) if coverage else None
    if since is not None and timezone.is_naive(since):
        since = None
    complete = bool(since and abs(since - dictionary.created_at) <= timedelta(seconds=5))
    from django.db.models import Min
    earliest = models.Contribution.objects.filter(entry__dictionary=dictionary).aggregate(at=Min('created_at'))['at']
    if since and earliest and earliest < since - timedelta(seconds=5):
        complete = False
    result = {'amount': None, 'basis': 'unavailable', 'known': known, 'historical': historical,
              'tracking_since': since, 'complete': complete}
    if historical and historical.get('mode') == 'estimate':
        cutoff = parse_datetime(historical.get('through', ''))
        base = amount(historical.get('amount'))
        if cutoff is not None and timezone.is_aware(cutoff) and base is not None:
            later = receipt_summary(dictionary, after=cutoff, observations=observations)
            unchanged = (not historical.get('covered') or historical['covered'] ==
                covered_fingerprint(observations, cutoff))
            if unchanged and not later['missing'] and not later['pending']:
                result.update(amount=base + later['amount'], basis='estimate')
    elif not historical and complete and not known['missing'] and not known['pending']:
        result.update(amount=known['amount'], basis='recorded')
    return result
