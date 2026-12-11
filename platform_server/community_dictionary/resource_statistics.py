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
    from .cost_records import receipt_summary
    return receipt_summary(dictionary)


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
    from . import cost_records
    api = cost_records.api_information(dictionary)
    spend = api['known']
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
    combined = (api['amount'] + allocated['amount'] if api['amount'] is not None
        and allocated['configured'] and not allocated['unconfigured'] and not unavailable else None)
    return {'started': dictionary.created_at, 'updated': updated, 'api': api,
        'recorded': spend, 'overhead': allocated, 'overhead_unavailable': unavailable,
        'combined': combined}
