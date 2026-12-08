"""Optional reading order. No content, vocabulary or provider calls are changed."""
from collections import OrderedDict

from django import forms
from django.db import transaction
from django.http import Http404
from django.urls import reverse
from django.utils.translation import gettext

from .models import Dictionary, ReadingSequence, ReadingSequenceItem
from .permissions import require_editor
from .services import Conflict, event


def sentences(dictionary):
    # This projection also works in private dictionaries. Its live accepted-text
    # checks avoid draft fallbacks and honour contribution withdrawal holds.
    from .public_browsing import sentences as accepted_sentences
    return accepted_sentences(dictionary)


def paths(dictionary, *, public=False, include_short=False):
    if dictionary.is_simple:
        return []
    words = dict(sentences(dictionary).values_list('pk', 'public_word'))
    groups = OrderedDict()
    rows = ReadingSequenceItem.objects.filter(sequence__dictionary=dictionary,
        entry__dictionary=dictionary, entry_id__in=words).order_by(
            'sequence__created_at', 'sequence_id', 'position', 'pk').values(
                'sequence_id', 'sequence__label', 'entry_id')
    route = 'public-entry' if public else 'entry'
    for row in rows:
        group = groups.setdefault(row['sequence_id'], {
            'id': row['sequence_id'], 'label': row['sequence__label'], 'entries': []})
        eid = row['entry_id']
        group['entries'].append({'id': eid, 'word': words[eid],
            'url': reverse('community_dictionary:' + route, args=[dictionary.pk, eid])})
    result = []
    for group in groups.values():
        if len(group['entries']) < 2 and not include_short:
            continue
        group['title'] = group['label'] or group['entries'][0]['word']
        group['start_url'] = group['entries'][0]['url']
        result.append(group)
    return result


def navigation(dictionary, entry, *, public=False):
    if dictionary.is_simple:
        return None
    if entry.entry_type != 'sentence':
        return None
    for group in paths(dictionary, public=public):
        entries = group['entries']
        for index, item in enumerate(entries):
            if item['id'] == entry.pk:
                return {'label': group['label'], 'position': index + 1, 'total': len(entries),
                    'first': entries[0]['url'] if index else None,
                    'previous': entries[index - 1]['url'] if index else None,
                    'next': entries[index + 1]['url'] if index + 1 < len(entries) else None,
                    'last': entries[-1]['url'] if index + 1 < len(entries) else None,
                    'current_url': item['url'],
                    'page_urls': [page['url'] for page in entries]}
    return None


def page_jump(navigation, query):
    """Resolve a read-only page jump within this entry's visible sequence.

    Invalid input leaves the current passage in place with a form error. URLs
    come only from the accepted sequence projection, never from request input.
    """
    if 'reading_page' not in query:
        return None
    if navigation is None:
        raise Http404
    values = query.getlist('reading_page')
    field = forms.IntegerField(min_value=1, max_value=navigation['total'])
    try:
        if len(values) != 1:
            raise forms.ValidationError('ambiguous_page')
        page = field.clean(values[0])
    except forms.ValidationError:
        navigation['jump_error'] = gettext('Choose a page from 1 to %(total)s.') % {
            'total': navigation['total']}
        return None
    return navigation['page_urls'][page - 1]


def _lock(dictionary, user, revision):
    locked = Dictionary.objects.select_for_update().get(pk=dictionary.pk)
    require_editor(user, locked)
    if locked.reading_revision != revision:
        raise Conflict(gettext('Reading order changed. Reload this page before saving.'))
    return locked


def _ids(sequence):
    return list(sequence.items.order_by('position', 'pk').values_list('entry_id', flat=True))


def _write(sequence, entries):
    sequence.items.all().delete()
    ReadingSequenceItem.objects.bulk_create([
        ReadingSequenceItem(sequence=sequence, entry_id=eid, position=i)
        for i, eid in enumerate(entries)])


def _finish(dictionary, user, action, sequence=None, entry=None):
    dictionary.reading_revision += 1
    dictionary.save(update_fields=['reading_revision'])
    event(dictionary, user, action, entry,
        f'Sequence {sequence.pk if sequence else "removed"}; reading revision {dictionary.reading_revision}')


def _validate_entries(dictionary, entries):
    ids = [entry.pk for entry in entries]
    if not ids or len(ids) != len(set(ids)):
        raise Conflict(gettext('Choose each sentence once and include at least one sentence.'))
    available = set(sentences(dictionary).filter(pk__in=ids).values_list('pk', flat=True))
    if set(ids) != available:
        raise Conflict(gettext('Choose available sentences from this dictionary.'))
    return ids


@transaction.atomic
def save_sequence(dictionary, user, revision, label, entries, sequence_id=None):
    dictionary = _lock(dictionary, user, revision)
    ids = _validate_entries(dictionary, entries)
    sequence = ReadingSequence.objects.get(pk=sequence_id, dictionary=dictionary) if sequence_id else None
    assigned = ReadingSequenceItem.objects.filter(entry_id__in=ids)
    if sequence:
        assigned = assigned.exclude(sequence=sequence)
    if assigned.exists():
        raise Conflict(gettext('A selected sentence is already in another sequence. Use its Reading order page to move it.'))
    label = label.strip()
    if len(label) > 160:
        raise Conflict(gettext('Keep the sequence label within 160 characters.'))
    if sequence:
        old = _ids(sequence)
        available = set(sentences(dictionary).values_list('pk', flat=True))
        # Retain unavailable members and their slots, without revealing their
        # text or silently losing their order when a contributor withdraws.
        selected = iter(ids)
        merged = []
        for eid in old:
            if eid not in available:
                merged.append(eid)
            else:
                replacement = next(selected, None)
                if replacement is not None:
                    merged.append(replacement)
        merged.extend(selected)
        ids = merged
        sequence.label = label
        sequence.save(update_fields=['label'])
    else:
        sequence = ReadingSequence.objects.create(dictionary=dictionary, label=label, created_by=user)
    _write(sequence, ids)
    _finish(dictionary, user, 'reading_sequence_saved', sequence)
    return sequence


@transaction.atomic
def move_sentence(dictionary, user, revision, entry, placement, relative_to=None):
    dictionary = _lock(dictionary, user, revision)
    _validate_entries(dictionary, [entry])
    if placement not in {'before', 'after', 'remove'}:
        raise Conflict(gettext('Choose where to place this sentence.'))
    if placement != 'remove':
        if relative_to is None or relative_to.pk == entry.pk:
            raise Conflict(gettext('Choose another sentence.'))
        _validate_entries(dictionary, [relative_to])
    source_item = ReadingSequenceItem.objects.filter(entry=entry,
        sequence__dictionary=dictionary).select_related('sequence').first()
    source = source_item.sequence if source_item else None
    if placement == 'remove':
        if source:
            remaining = [eid for eid in _ids(source) if eid != entry.pk]
            _write(source, remaining)
            if not remaining:
                source.delete()
        _finish(dictionary, user, 'reading_sentence_removed', source, entry)
        return None
    target_item = ReadingSequenceItem.objects.filter(entry=relative_to,
        sequence__dictionary=dictionary).select_related('sequence').first()
    target = target_item.sequence if target_item else None
    if source and (not target or source.pk != target.pk):
        remaining = [eid for eid in _ids(source) if eid != entry.pk]
        _write(source, remaining)
        if not remaining:
            source.delete()
    if not target:
        target = ReadingSequence.objects.create(dictionary=dictionary, created_by=user)
        ids = [relative_to.pk]
    else:
        ids = [eid for eid in _ids(target) if eid != entry.pk]
    index = ids.index(relative_to.pk) + (placement == 'after')
    ids.insert(index, entry.pk)
    _write(target, ids)
    _finish(dictionary, user, 'reading_sentence_moved', target, entry)
    return target


@transaction.atomic
def dissolve_sequence(dictionary, user, revision, sequence_id):
    dictionary = _lock(dictionary, user, revision)
    sequence = ReadingSequence.objects.get(pk=sequence_id, dictionary=dictionary)
    sequence.delete()
    _finish(dictionary, user, 'reading_sequence_removed')

