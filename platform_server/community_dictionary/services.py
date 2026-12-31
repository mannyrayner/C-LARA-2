import hashlib
import json
import uuid

from django.db import IntegrityError, transaction
from django.urls import reverse

from .models import Contribution, Dictionary, Entry, Event, Submission
from .permissions import get_dictionary, require_editor
from .storage import delete_file, write_upload


class Conflict(Exception):
    pass


def event(dictionary, user, action, entry=None, detail=''):
    Event.objects.create(dictionary=dictionary, actor=user, action=action, entry=entry, detail=detail[:400])


def digest_request(request, ignore_fields=()):
    digest = hashlib.sha256()
    fields = [(key, request.POST.getlist(key)) for key in sorted(request.POST)
        if key not in {'csrfmiddlewaretoken', 'submission_id', *ignore_fields}]
    digest.update(json.dumps(fields, ensure_ascii=False).encode())
    for key in sorted(request.FILES):
        for upload in request.FILES.getlist(key):
            digest.update(key.encode())
            for chunk in upload.chunks():
                digest.update(chunk)
            upload.seek(0)
    return digest.hexdigest()


def submit_once(request, dictionary, scope, callback, *, ignore_fields=(), resolve_dictionary=get_dictionary):
    """The receipt and all database writes commit together. Rollbacks remove new files."""
    try:
        token = uuid.UUID(request.POST.get('submission_id', ''))
    except (ValueError, AttributeError):
        raise Conflict('The submission identifier is missing. Reload the form and try again.')
    digest = digest_request(request, ignore_fields)

    def replay():
        receipt = Submission.objects.get(token=token)
        if (receipt.user_id, receipt.dictionary_id, receipt.scope, receipt.digest) != (request.user.pk, dictionary.pk, scope, digest):
            raise Conflict('This saved submission has changed. Open a fresh form to submit different content.')
        return receipt.result_url

    if Submission.objects.filter(token=token).exists():
        return replay()
    created_paths = []
    try:
        with transaction.atomic():
            Dictionary.objects.select_for_update().get(pk=dictionary.pk)
            resolve_dictionary(request.user, dictionary.pk)
            receipt = Submission.objects.create(token=token, user=request.user, dictionary=dictionary, scope=scope, digest=digest)
            result = callback(created_paths)
            receipt.result_url = result
            receipt.save(update_fields=['result_url'])
        return result
    except IntegrityError:
        for path in created_paths:
            delete_file(path)
        if Submission.objects.filter(token=token).exists():
            return replay()
        raise
    except Exception:
        for path in created_paths:
            delete_file(path)
        raise


def _replace_entry_tts(contribution, user):
    """Accept holds dictionary/entry locks. Supersession preserves old files.

    The marker names this exact contribution so copied provenance cannot turn
    an ordinary imported or alternative recording into a replacement command.
    """
    if (contribution.kind != 'audio' or contribution.status != 'accepted' or not contribution.file_path or
            contribution.provenance.get('origin') != 'synthetic' or
            'sentence_form' in contribution.provenance or
            contribution.provenance.get('replace_entry_tts') != contribution.pk):
        return
    previous = Contribution.objects.select_for_update(of=('self',)).filter(entry_id=contribution.entry_id,
        kind='audio', status='accepted', provenance__origin='synthetic').exclude(pk=contribution.pk).exclude(
        provenance__has_key='sentence_form').exclude(shared_from__kind='form')
    ids = list(previous.order_by('pk').values_list('pk', flat=True))
    if not ids:
        return
    Contribution.objects.filter(pk__in=ids, status='accepted').update(status='superseded')
    contribution.provenance = {**contribution.provenance, 'replaces_audio_ids': ids}
    contribution.save(update_fields=['provenance'])
    event(contribution.entry.dictionary, user, 'audio_replacement', contribution.entry,
        f'Contribution {contribution.pk} replaces synthetic recordings {ids}')


@transaction.atomic
def accept(contribution, user):
    Dictionary.objects.select_for_update().get(pk=contribution.entry.dictionary_id)
    entry = Entry.objects.select_for_update().select_related('dictionary').get(pk=contribution.entry_id)
    require_editor(user, entry.dictionary)
    contribution = Contribution.objects.select_for_update().get(pk=contribution.pk)
    if contribution.status == 'accepted':
        return
    if contribution.status != 'pending':
        raise Conflict('This contribution is no longer awaiting review.')
    if contribution.kind == 'text':
        from .text import FIELDS, split_legacy
        if not contribution.text_field:
            parts = split_legacy(contribution)
            for part in parts:
                accept(part, user)
            return
        pointer, counter = FIELDS[contribution.text_field]
        if contribution.base_version != getattr(entry, counter):
            raise Conflict('This text component changed after the proposal was made. Reload Edit words to propose a revision.')
        setattr(entry, contribution.text_field, getattr(contribution, contribution.text_field))
        setattr(entry, counter, getattr(entry, counter) + 1)
        setattr(entry, pointer, contribution)
    elif contribution.kind == 'audio' and contribution.provenance.get('origin') == 'reviewed_recording':
        from pipeline.recorded_audio import text_digest
        if (contribution.base_version != entry.text_version or
                contribution.shared_from_id != entry.current_text_id or
                contribution.provenance.get('text_sha256') != text_digest(entry.word)):
            raise Conflict('The entry wording changed after this recording draft. Attach a reviewed clip for the current wording.')
    elif contribution.kind == 'image' and not entry.selected_image_id:
        entry.selected_image = contribution
    elif contribution.kind == 'audio' and contribution.provenance.get('origin') == 'synthetic':
        from .lexicon import outdated_tts
        if outdated_tts(contribution, entry, entry.dictionary):
            raise Conflict('The wording or language changed since this synthetic recording was generated. Create a new recording for the current wording.')
    entry.save()
    contribution.status = 'accepted'
    contribution.save(update_fields=['status'])
    _replace_entry_tts(contribution, user)
    if contribution.request_id:
        req = contribution.request
        if not req.withdrawn and not req.completed_with_id:
            req.completed_with = contribution
            req.save(update_fields=['completed_with'])
    event(entry.dictionary, user, 'accept', entry, f'Contribution {contribution.pk}')


def add_contributions(entry, user, data, created_paths, *, publish=False, response_to=None):
    if data.get('contributor'):
        from .views import member_users
        if not member_users(entry.dictionary).filter(pk=data['contributor'].pk).exists():
            raise Conflict('That contributor is no longer participating in this dictionary.')
    made = []
    if data.get('edit_text') or any(data.get(k) for k in ['word', 'meaning', 'category']):
        if response_to:
            raise Conflict('Use the response form for the requested media; edit wording separately.')
        from .text import propose
        entry.refresh_from_db()
        made.extend(propose(entry, user, data))
    for key, kind in [('photo', 'image'), ('audio', 'audio')]:
        if data.get('prepared_' + key):
            if response_to and kind != response_to.kind:
                raise Conflict('Please supply the kind of media requested by your partner.')
            media = write_upload(data['prepared_' + key], entry.dictionary_id, created_paths)
            made.append(Contribution.objects.create(entry=entry, author=user, kind=kind, label=data.get('label', ''), request=response_to, **media))
    for contribution in made:
        if data.get('contributor'):
            contribution.controlled_by = data['contributor']
            contribution.provenance = {**contribution.provenance, 'attributed_by': user.pk, 'permission_confirmed': True}
            contribution.save(update_fields=['controlled_by', 'provenance'])
        event(entry.dictionary, user, 'contribute', entry, f'{contribution.kind} {contribution.pk}; media permission confirmed' if contribution.file_path else f'{contribution.kind} {contribution.pk}')
        if publish:
            accept(contribution, user)
    return made


def entry_url(entry):
    return reverse('community_dictionary:entry', args=[entry.dictionary_id, entry.pk])
