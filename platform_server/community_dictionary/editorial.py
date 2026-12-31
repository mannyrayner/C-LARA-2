"""Two presentation edits which leave the accepted wording alone."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from .lexicon import recordings
from .models import Contribution, ContributionDependency, Entry, Dictionary
from .permissions import get_dictionary, require_editor
from .public_browsing import contributions
from .services import Conflict, accept, event
from .storage import delete_file, path_for, write_upload


def verse_lines(entry, visible_text):
    """Use line positions only, never historical or proposed text, in a public view."""
    if entry.entry_type != 'sentence' or not visible_text or not entry.current_text_id:
        return []
    text = entry.current_text
    if (text.status != 'accepted' or text.entry_id != entry.pk or text.word != visible_text
            or text.kind != 'text' or text.text_field != 'word'):
        return []
    starts = text.provenance.get('verse_starts')
    words = visible_text.split()
    if (not isinstance(starts, list) or not starts
            or any(type(i) is not int or not 0 < i < len(words) for i in starts)
            or starts != sorted(set(starts))):
        return []
    return [' '.join(words[a:b]) for a, b in zip([0, *starts], [*starts, len(words)])]


def set_line_breaks(dictionary, entry, text, user, data):
    """Caller holds the dictionary and entry locks in the editor review view."""
    require_editor(user, dictionary)
    if (entry.archived or entry.entry_type != 'sentence' or not entry.word
            or text.pk != entry.current_text_id or text.kind != 'text'
            or text.word != entry.word or text.text_field != 'word'
            or not contributions(dictionary).filter(pk=text.pk, entry=entry).exists()):
        raise Conflict(_('The passage has changed. Reload before setting line breaks.'))
    layout = data.get('lines', '')
    old = text.provenance.get('verse_starts', [])
    if data.get('previous') != ','.join(map(str, old)):
        raise Conflict(_('The line breaks have changed. Reload the page.'))
    rows = [line.split() for line in layout.strip().splitlines()]
    if (len(layout) > 1024 or any(not row for row in rows)
            or layout.split() != entry.word.split()):
        raise Conflict(_('Change line breaks only. Keep every word and omit blank lines.'))
    starts = []
    offset = 0
    for row in rows[:-1]:
        offset += len(row)
        starts.append(offset)
    if starts == old:
        return
    meta = dict(text.provenance)
    if starts:
        meta['verse_starts'] = starts
    else:
        meta.pop('verse_starts', None)
    text.provenance = meta
    text.save(update_fields=['provenance'])
    event(dictionary, user, 'verse_layout', entry, f'Text {text.pk}, line starts {old} to {starts}')


def matches_previous_sense(clip, entry, dictionary):
    source = clip.provenance
    return (entry.entry_type == 'word' and entry.word and entry.current_meaning_id
            and clip.entry_id == entry.pk and clip.kind == 'audio' and clip.status == 'accepted'
            and clip.file_path and source.get('origin') == 'synthetic'
            and 'sentence_form' not in source and source.get('source_text') == entry.word
            and source.get('language') == dictionary.language
            and source.get('source_meaning_id') is not None
            and source['source_meaning_id'] != entry.current_meaning_id)


def confirm_pronunciation(user, dictionary_id, entry_id, clip_id, data):
    """Re-check custody and current sense after listening. Leave the original untouched."""
    files = []
    try:
        with transaction.atomic():
            Dictionary.objects.select_for_update().get(pk=dictionary_id)
            dictionary = get_dictionary(user, dictionary_id)
            require_editor(user, dictionary)
            entry = Entry.objects.select_for_update().get(pk=entry_id, dictionary=dictionary)
            visible = contributions(dictionary).filter(entry=entry)
            clip = visible.filter(pk=clip_id).exclude(shared_from__kind='form').first()
            if (not clip or not matches_previous_sense(clip, entry, dictionary)
                    or data.get('heard') != 'yes'
                    or str(entry.current_text_id) != data.get('text')
                    or str(entry.current_meaning_id) != data.get('meaning')
                    or not visible.filter(pk=entry.current_text_id, kind='text', text_field='word', word=entry.word).exists()
                    or not visible.filter(pk=entry.current_meaning_id, kind='text', text_field='meaning', meaning=entry.meaning).exists()
                    or recordings(entry, dictionary)):
                raise Conflict(_('Reload and review the pronunciation for the current word and meaning.'))
            source = path_for(clip.file_path)
            payload = source.read_bytes()
            if not payload or (clip.file_size and len(payload) != clip.file_size):
                raise Conflict(_('The earlier recording is incomplete.'))
            meta = {**clip.provenance, 'source_text_id': entry.current_text_id,
                    'source_meaning_id': entry.current_meaning_id,
                    'audio_copied_from': clip.pk, 'pronunciation_confirmed_by': user.pk}
            for key in ('replace_entry_tts', 'replaces_audio_ids', 'automatic_publication'):
                meta.pop(key, None)
            new = Contribution.objects.create(
                entry=entry, author_id=clip.author_id, controlled_by_id=clip.controlled_by_id or clip.author_id,
                shared_from=clip, kind='audio', provenance=meta,
                **write_upload((payload, clip.mime_type, source.suffix), dictionary.pk, files))
            ContributionDependency.objects.bulk_create([
                ContributionDependency(derived=new, source_id=part)
                for part in (clip.pk, entry.current_text_id, entry.current_meaning_id)])
            accept(new, user)
            event(dictionary, user, 'confirm_pronunciation', entry,
                  f'Recording {clip.pk} confirmed for meaning {entry.current_meaning_id} as {new.pk}')
    except Exception as exc:
        for path in files:
            delete_file(path)
        if isinstance(exc, (OSError, ValidationError)):
            raise Conflict(_('The recording could not be copied. No changes were made.')) from exc
        raise
