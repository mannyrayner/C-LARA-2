"""Read-only accounting from retained receipts and content history.

Provider receipts and their credit-ledger/AIUsageCharge mirrors are alternatives,
not additive costs. Missing historical receipts are explicitly not treated as free.
"""
import re
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from django.db.models import Max, Q
from django.utils import timezone

from . import models, overheads

ZERO = Decimal('0')
CONTENT_ACTIONS = {
    'accept', 'withdraw_all', 'withdraw_contribution', 'archive_entry',
    'audio_replacement', 'select_image', 'select_word_picture', 'link_picture_word',
    'unlink_picture_word', 'reading_sequence_saved', 'reading_sentence_removed',
    'reading_sentence_moved', 'reading_sequence_removed', 'restore_all', 'restore_contribution', 'restore_text',
    'lemma_image_choice', 'lemma_image_bulk_remove', 'save_port_entry',
    'accept_batch_sentence', 'accept_sentence_vocabulary', 'edit_sentence_form',
    'google_audio_restore', 'homograph_audio_replace', 'homograph_audio_reuse',
    'mwe_audio_replace', 'mwe_audio_restore', 'sentence_refreshed',
}


def decimal(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result >= 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def recorded_spend(dictionary):
    from projects.models import AIUsageCharge
    from .capture import charge_request_type

    receipts = []
    keys = set()
    for model, family in ((models.AudioStudy, 'tts'), (models.PhotoStudy, 'photo'),
                          (models.ImageStudy, 'image'), (models.PictureCapture, 'capture')):
        for row in model.objects.filter(dictionary=dictionary).iterator():
            receipts.append((family, row))
            keys.add((family, str(row.pk), row.user_id))
            if family == 'image':
                keys.add(('capture', str(row.pk), row.user_id))
    ports = models.PortItem.objects.filter(
        Q(run__port__destination=dictionary) |
        Q(run__port__source=dictionary, run__port__is_description_batch=True) |
        Q(run__port__source=dictionary, run__port__is_audio_batch=True)
    ).select_related('run__port')
    for row in ports.iterator():
        receipts.append(('port', row))
        keys.add(('port', str(row.pk), row.run.port.user_id))
    charges = defaultdict(list)
    # Match both receipt identity and payer, never guess the dictionary from a note.
    key_list, seen = list(keys), set()
    for offset in range(0, len(key_list), 80):
        query = Q(pk__in=[])
        for family, pk, user in key_list[offset:offset + 80]:
            query |= Q(request_type__startswith=f'{family}:{pk}', user_id=user)
        for row in AIUsageCharge.objects.filter(query).only('request_type', 'user_id', 'cost_usd').iterator():
            parts = row.request_type.split(':', 2)
            if row.pk not in seen and len(parts) >= 2 and (parts[0], parts[1], row.user_id) in keys:
                seen.add(row.pk)
                charges[(parts[0], parts[1], row.user_id)].append(row)
    total, missing, attempts = ZERO, 0, 0

    def add(cost):
        nonlocal total, missing, attempts
        attempts += 1
        value = decimal(cost)
        if value is None:
            missing += 1
        else:
            total += value

    for family, row in receipts:
        user = row.run.port.user_id if family == 'port' else row.user_id
        mirror = charges[(family, str(row.pk), user)]
        if family in {'tts', 'photo', 'image'}:
            meta = row.usage.get('lemma_picture') if family == 'image' else None
            meta = meta if isinstance(meta, dict) else None
            if meta is not None:
                for stage in ('planning', 'image'):
                    if meta.get(stage + '_started'):
                        value = meta.get(stage + '_cost')
                        stage_mirror = (charges[('capture', str(row.pk), user)]
                                        if stage == 'planning' else mirror)
                        add(value if value is not None else (
                            sum((c.cost_usd for c in stage_mirror), ZERO) if stage_mirror else None))
            elif row.cost_usd is not None or mirror:
                add(row.cost_usd if row.cost_usd is not None else sum((c.cost_usd for c in mirror), ZERO))
            elif row.status not in {'waiting', 'estimate'}:
                add(None)
            if family == 'image' and meta is None:
                planning = charges[('capture', str(row.pk), user)]
                if planning:
                    add(sum((c.cost_usd for c in planning), ZERO))
        elif family == 'capture':
            used = set()
            for stage, usage in row.usage.items():
                if isinstance(usage, dict) and 'cost_usd' in usage:
                    key = charge_request_type(row, stage)
                    stage_mirror = [c for c in mirror if c.request_type == key]
                    used.add(key)
                    add(usage['cost_usd'] if usage['cost_usd'] is not None else (
                        sum((c.cost_usd for c in stage_mirror), ZERO) if stage_mirror else None))
            for speech in row.speech.all():
                key = charge_request_type(row, f'speech:{speech.pk}')
                stage_mirror = [c for c in mirror if c.request_type == key]
                used.add(key)
                costs = [decimal(speech.report.get(key)) for key in ('guidance_cost_usd', 'speech_cost_usd')
                         if key in speech.report]
                value = sum(costs, ZERO) if costs and all(v is not None for v in costs) else None
                if value is not None or stage_mirror or speech.status not in {'waiting', 'discarded'}:
                    add(value if value is not None else (
                        sum((c.cost_usd for c in stage_mirror), ZERO) if stage_mirror else None))
            for charge in mirror:
                if charge.request_type not in used:
                    add(charge.cost_usd)
        elif family == 'port':
            for stage, field in (('text', 'translation_cost'), ('audio', 'audio_cost')):
                stage_mirror = [c for c in mirror if c.request_type.startswith(f'port:{row.pk}:{stage}')]
                value = sum((c.cost_usd for c in stage_mirror), ZERO) if stage_mirror else getattr(row, field)
                if value or stage_mirror:
                    add(value)
            missing += bool(row.uncertain_cost)
    return {'amount': total, 'missing': missing, 'attempts': attempts}


def card_history():
    """Count each first accepted wording once, retaining later withdrawals.

    Explicit accept events date the card. Direct legacy/import acceptance falls
    back to contribution creation and is labelled approximate, never rewritten.
    """
    parts = list(models.Contribution.objects.filter(
        Q(entry__dictionary__personal=False) | Q(withdrawn_from__dictionary__personal=False),
        kind='text').filter(Q(text_field='word') | Q(text_field='')).exclude(word='')
        .order_by('created_at', 'pk').values('pk', 'entry_id', 'entry__dictionary_id', 'created_at', 'status',
            'entry__dictionary__personal', 'withdrawn_from_id', 'withdrawn_from__dictionary_id', 'provenance'))
    for part in parts:
        if part['entry__dictionary__personal'] and part['withdrawn_from_id']:
            part['entry_id'] = part['withdrawn_from_id']
            part['entry__dictionary_id'] = part['withdrawn_from__dictionary_id']
            part['status'] = part['provenance'].get('retention', {}).get('status',
                part['provenance'].get('status_before_withdrawal', 'pending'))
    by_part = {p['pk']: p for p in parts}
    first = {}
    for entry, dictionary, at, detail in models.Event.objects.filter(
            dictionary__personal=False, action='accept').order_by('created_at', 'pk').values_list(
                'entry_id', 'dictionary_id', 'created_at', 'detail').iterator():
        match = re.fullmatch(r'Contribution (\d+)', detail)
        part = by_part.get(int(match[1])) if match else None
        if part and part['entry_id'] == entry:
            first.setdefault(entry, (dictionary, at, False))
    for part in parts:
        if part['status'] in {'accepted', 'withdrawn', 'superseded', 'removed'}:
            first.setdefault(part['entry_id'], (part['entry__dictionary_id'], part['created_at'], True))
    counts, approximate = Counter(), Counter()
    for dictionary, at, fallback in first.values():
        month = timezone.localtime(at).strftime('%Y-%m')
        counts[(dictionary, month)] += 1
        approximate[(dictionary, month)] += fallback
    return counts, approximate


def allocation(dictionary, schedule, *, now=None):
    now = timezone.localtime(now or timezone.now())
    current = now.strftime('%Y-%m')
    counts, approximate = card_history()
    totals = Counter()
    for (_, month), count in counts.items():
        totals[month] += count
    months = sorted({m for d, m in counts if d == dictionary.pk} | {
        m for m in schedule['months'] if timezone.localtime(dictionary.created_at).strftime('%Y-%m') <= m <= current})
    rows, allocated, unconfigured = [], ZERO, 0
    for month in months:
        cards = counts[(dictionary.pk, month)]
        configured = schedule['months'].get(month)
        share = (overheads.pool(configured) * cards / totals[month]
                 if configured and totals[month] else ZERO)
        if configured:
            allocated += share
        elif cards:
            unconfigured += 1
        rows.append({'month': month, 'cards': cards,
            'configured': bool(configured), 'amount': share if configured else None,
            'provisional': month == current, 'approximate': bool(approximate[(dictionary.pk, month)]),
            'unallocated': bool(configured and not totals[month])})
    return {'amount': allocated, 'rows': rows, 'unconfigured': unconfigured,
        'configured': bool(schedule['months'])}


def information(dictionary):
    spend = recorded_spend(dictionary)
    latest = models.Event.objects.filter(dictionary=dictionary, action__in=CONTENT_ACTIONS).aggregate(at=Max('created_at'))['at']
    # Imported content may have no event history. Page views and accounting changes
    # are not included, so opening this page cannot advance the timestamp.
    fallback = models.Contribution.objects.filter(entry__dictionary=dictionary,
        status__in=['accepted', 'withdrawn', 'superseded', 'removed']).aggregate(at=Max('created_at'))['at']
    updated = max([at for at in (latest, fallback) if at], default=None)
    unavailable = False
    try:
        allocated = allocation(dictionary, overheads.load())
    except overheads.Unavailable:
        unavailable = True
        allocated = {'amount': ZERO, 'rows': [], 'unconfigured': 0, 'configured': False}
    return {'started': dictionary.created_at, 'updated': updated,
        'recorded': spend, 'overhead': allocated, 'overhead_unavailable': unavailable,
        'combined': spend['amount'] + allocated['amount']}
