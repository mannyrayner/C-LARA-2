import json
import re
import uuid
import zipfile

from django.utils.translation import gettext
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core import serializers, signing
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_http_methods

from .forms import ContributionForm, DictionaryForm, DictionarySettingsForm, EntryAudioForm, EntryPictureForm, LinkWordForm, NoteForm, RequestForm
from .models import Contribution, Dictionary, Entry, ImageWordLink, Membership, Partner, Partnership, Participation, Request
from .lexicon import linked_words, outdated_tts, valid_links, vocabulary, word_row
from .permissions import entitled_dictionaries, dictionaries_for, get_dictionary, is_editor, is_coordinator, is_owner, require_editor, require_owner
from .services import Conflict, accept, add_contributions, entry_url, event, submit_once
from .storage import delete_file, path_for, write_upload
from .contribution_ladder import image_ladder


def context(request, dictionary=None, **extra):
    from .learning import mode
    personal_mode = mode(request, dictionary)
    page = getattr(getattr(request, 'resolver_match', None), 'url_name', None)
    if page in {'word', 'entry'}:
        from .game_navigation import context as game_context
        extra.update(game_context(request, dictionary))
    allowance_page = page in {'capture-start', 'capture-image', 'picture-practice', 'guided-start', 'guided-image'}
    allowance_draft = page in {'guided-detail', 'writing-detail'} and getattr(extra.get('study'), 'status', None) == 'draft'
    if dictionary and (allowance_page or allowance_draft):
        from .capture_limits import offer
        if not getattr(request, 'capture_allowance_offer', None):
            offer(request, dictionary)
    from .google_fallback import language_code as fallback_code
    run = extra.get('run')
    google_fallback_audio = bool(dictionary and dictionary.tts_enabled and fallback_code(dictionary.language)) or bool(
        run and getattr(run, 'options', {}).get('word_audio_policy', {}).get('method') == 'google_gemini')
    if google_fallback_audio:
        for value in extra.values():
            if hasattr(value, 'fields'):
                for name in ('ai_consent', 'approve', 'permission'):
                    if name == 'ai_consent' and name in value.fields and page != 'audio-start':
                        value.fields[name].label = gettext('I have permission for the OpenAI processing described here and to send the relevant text to Google for audio. I approve the estimated costs.')
                    elif name in {'approve', 'permission'} and name in value.fields:
                        value.fields[name].label = str(value.fields[name].label) + ' ' + gettext('This approval also permits sending the relevant text and language guidance to Google for synthetic audio, at the estimated costs shown here.')
    google_voice = ''
    if dictionary and page in {'capture-start','capture-image','guided-start','guided-image','contribution-setting','writing-start','writing-image','port-run','port-vocabulary','forms-start','port-start'}:
        from .word_audio import authorised_settings
        settings = authorised_settings(dictionary)
        google_voice = settings.voice if settings else ''
    return {'google_audio_fallback':google_fallback_audio, 'google_word_voice':google_voice, 'dictionary': dictionary, 'editor': bool(dictionary and is_editor(request.user, dictionary)), 'owner': bool(dictionary and is_owner(request.user, dictionary)), 'primary_owner': bool(dictionary and dictionary.owner_id == request.user.pk), 'coordinator': bool(dictionary and is_coordinator(request.user, dictionary)), 'submission_id': uuid.uuid4(),
        'writing_mode': personal_mode == 'writing' and not dictionary.is_simple, 'guided_mode': personal_mode == 'guided' and not dictionary.is_simple,
        'tools_page': page in {'tools', 'reading-sequences', 'reading-sequence-new', 'reading-sequence-edit', 'reading-order', 'batch-descriptions', 'image-only-copy', 'private-clone',
            'mwe-audio', 'mwe-audio-run', 'port-start', 'port-update',
            'port-vocabulary', 'port-run', 'port-review', 'forms-start', 'forms-run', 'homographs-start', 'homographs-run', 'audio-review', 'audio-review-run', 'google-word-audio', 'word-audio-compare'}, **extra}


def fail(request, message, status=400):
    from .capture_limits import show_exhausted
    handled = show_exhausted(request, message)
    offer = getattr(request, 'capture_allowance_offer', None)
    if 'application/json' in request.headers.get('Accept', ''):
        if offer:
            return JsonResponse({'error': offer['message'],
                'code': 'allowance_exhausted', 'allowance': offer}, status=status)
        return JsonResponse({'error': str(message)}, status=status)
    if handled:
        return render(request, 'community_dictionary/allowance_error.html',
            context(request, message.dictionary), status=status)
    return render(request, 'community_dictionary/error.html', {'message': message}, status=status)


def saved(request, url):
    if 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({'url': url, 'saved': True})
    return redirect(url)


def perform(request, dictionary, scope, callback):
    try:
        return saved(request, submit_once(request, dictionary, scope, callback))
    except Conflict as exc:
        return fail(request, exc, 409)


def get_entry(dictionary, pk):
    return get_object_or_404(Entry.objects.select_related('selected_image', 'current_text').prefetch_related('contributions__author'), dictionary=dictionary, pk=pk, archived=False)


def summary(entry, dictionary):
    contributions = list(entry.contributions.all())
    visible = [c for c in contributions if c.status in {'accepted', 'pending'} and c.kind != 'note']
    return {'entry': entry, 'image': entry.selected_image or next((c for c in visible if c.kind == 'image'), None), 'sample_audio': next((c for c in visible if c.kind == 'audio' and not outdated_tts(c, entry, dictionary)), None), 'accepted': any(c.status == 'accepted' for c in visible), 'pending': sum(c.status == 'pending' for c in visible)}


@login_required
def home(request):
    if request.method == 'POST':
        return manage(request)
    from .localisation import learning_options
    options = learning_options(request, member=True, require_choice=True)
    page = Paginator(options['learning_recommendations'], 12).get_page(request.GET.get('page'))
    invitations = Membership.objects.filter(user=request.user, accepted=False,
        status='invited', dictionary__personal=False, dictionary__archived=False).count()
    return render(request, 'community_dictionary/home.html', {
        **options, 'page': page, 'learning_home': True,
        'invitation_count': invitations})


@login_required
def manage(request):
    from .localisation import interface_explanation_language, language_key, learning_options
    explanation = interface_explanation_language(request)
    form = DictionaryForm(request.POST or None, initial={'explanation_language': explanation})
    if request.method == 'POST' and form.is_valid():
        dictionary = form.save(commit=False)
        dictionary.owner = request.user
        dictionary.save()
        form.save_learning_settings()
        event(dictionary, request.user, 'create_dictionary')
        return redirect('community_dictionary:dictionary', pk=dictionary.pk)
    from .participation import controls
    inventory = list(entitled_dictionaries(request.user))
    invitations = list(Membership.objects.filter(user=request.user, accepted=False,
        status='invited', dictionary__personal=False, dictionary__archived=False).select_related('dictionary'))
    options = learning_options(request, member=True, default_all=True,
        extra_languages=[d.language for d in inventory] +
                        [invite.dictionary.language for invite in invitations])
    selected = options['learning_language']

    def matches_language(dictionary):
        return selected == 'all' or language_key(dictionary.language) == selected

    projects = [controls(request.user, d) for d in inventory if matches_language(d)]
    invitations = [invite for invite in invitations if matches_language(invite.dictionary)]
    from django.db.models import Count
    browsable = [row['dictionary'].pk for row in projects if row['can_browse']]
    counts = {(row['dictionary_id'], row['entry_type']): row['total'] for row in
        Entry.objects.filter(dictionary_id__in=browsable,archived=False,current_text__status='accepted').exclude(word='')
        .values('dictionary_id','entry_type').annotate(total=Count('pk'))}
    from .workflow import suggestion
    from .workflow_data import reading
    with reading():
        for row in projects:
            row['sentence_count'] = counts.get((row['dictionary'].pk,'sentence'),0)
            row['word_count'] = counts.get((row['dictionary'].pk,'word'),0)
            row['next_step'] = suggestion(request.user, row['dictionary']) if row['can_browse'] else None
    from . import discovery
    discoverable = discovery.dictionaries()
    if selected != 'all':
        discoverable = discoverable.filter(pk__in=[d.pk for d in discoverable if matches_language(d)])
    discovery_page = Paginator(discoverable, 12).get_page(request.GET.get('page'))
    return render(request, 'community_dictionary/manage.html', {
        'discovery_rows': [discovery.row(d, request.user) for d in discovery_page],
        'page': discovery_page, 'pending_membership_count': discovery.pending_for(request.user).count(),
        'projects': [row for row in projects if not row['dictionary'].hidden],
        'hidden_projects': [row for row in projects if row['dictionary'].hidden],
        'invitations': [invite for invite in invitations if not invite.dictionary.hidden],
        'hidden_invitations': [invite for invite in invitations if invite.dictionary.hidden],
        'form': form, **options})


@login_required
@require_POST
@transaction.atomic
def join_dictionary(request, pk):
    Dictionary.objects.select_for_update().get(pk=pk)
    membership = get_object_or_404(Membership, dictionary__archived=False, dictionary_id=pk, user=request.user, accepted=False, status='invited', dictionary__personal=False)
    membership.accepted = True
    membership.status = 'active'
    membership.save(update_fields=['accepted', 'status'])
    from django.db.models import F
    Dictionary.objects.filter(pk=pk).update(membership_revision=F('membership_revision') + 1)
    event(membership.dictionary, request.user, 'join_dictionary')
    return redirect('community_dictionary:dictionary', pk=pk)


@login_required
def dictionary(request, pk):
    from .participation import controls
    item = get_object_or_404(entitled_dictionaries(request.user), pk=pk)
    participation = controls(request.user, item)
    if not participation['can_browse']:
        return render(request, 'community_dictionary/participation_status.html', {'project': item, 'participation': participation})
    if item.is_simple:
        from .simple import collection
        from .port_views import no_store
        return no_store(collection(request, item))
    mode = request.GET.get('view') if request.GET.get('view') in {'words', 'sentences'} else 'pictures'
    show = request.GET.get('show', 'accepted') if mode == 'pictures' else 'accepted'
    query = request.GET.get('q', '').strip()[:200]
    category = request.GET.get('category', '')[:80]
    if mode == 'words':
        entries = vocabulary(item).order_by('word', 'pk')
        if query:
            entries = entries.filter(Q(word__icontains=query) | Q(meaning__icontains=query))
    else:
        entries = item.entries.filter(archived=False).select_related('selected_image', 'current_text').prefetch_related('contributions__author')
        if mode == 'sentences':
            entries = entries.filter(entry_type='sentence')
        else:
            entries = entries.exclude(entry_type='word', selected_image__isnull=True, current_text__provenance__origin='picture-description').exclude(
                entry_type='word', selected_image__isnull=True, current_text__provenance__sentence_vocabulary=True)
        if show == 'accepted':
            entries = entries.filter(contributions__status='accepted', contributions__kind__in=['text', 'image', 'audio'])
            if mode == 'pictures':
                from .lexicon import described_picture_sources
                entries = entries.exclude(pk__in=described_picture_sources(item).values('pk'))
        elif show == 'review':
            entries = entries.filter(contributions__status='pending')
        if query:
            linked_sources = valid_links(item).filter(Q(word_entry__word__icontains=query) | Q(word_entry__meaning__icontains=query)).values('image__entry_id')
            entries = entries.filter(Q(word__icontains=query) | Q(meaning__icontains=query) | Q(contributions__word__icontains=query, contributions__status__in=['accepted', 'pending']) | Q(contributions__meaning__icontains=query, contributions__status__in=['accepted', 'pending']) | Q(pk__in=linked_sources))
    if category:
        entries = entries.filter(category=category)
    page = Paginator(entries.distinct(), 24).get_page(request.GET.get('page'))
    categories = item.entries.filter(archived=False).exclude(category='').values_list('category', flat=True).distinct().order_by('category')
    cards = [summary(e, item) for e in page] if mode != 'words' else []
    words = [word_row(e, item) for e in page] if mode == 'words' else []
    from .porting import pending_destination_run
    pending_port = pending_destination_run(request.user, item)
    from .workflow import suggestion
    from .reading import paths as reading_paths
    from .port_views import no_store
    return no_store(render(request, 'community_dictionary/dictionary.html', context(request, item,
        content_first_browse=True, next_step=suggestion(request.user, item, details=True), pending_port=pending_port, participation=participation,
        cards=cards, words=words, mode=mode, page=page, show=show, query=query, category=category, categories=categories,
        reading_starts=reading_paths(item))))


@login_required
def contribute(request, pk, entry_id=None, request_id=None, audio_only=False, picture_only=False):
    dictionary = get_dictionary(request.user, pk)
    from .learning import mode
    personal_mode = mode(request, dictionary)
    if not dictionary.is_simple and request.method == 'GET' and not entry_id and not request_id and personal_mode in {'writing', 'guided'} and request.GET.get('usual') != '1':
        return redirect(f'community_dictionary:{personal_mode}-start', pk=pk)
    entry = get_entry(dictionary, entry_id) if entry_id else None
    response_to = None
    if request_id:
        response_to = get_object_or_404(Request.objects.select_related('entry', 'partnership'), pk=request_id, entry__dictionary=dictionary)
        if not Partner.objects.filter(partnership=response_to.partnership, user=request.user, accepted=True).exists():
            raise Http404
        if request.method == 'GET' and response_to.progress in {'complete', 'withdrawn'}:
            return fail(request, gettext('This request is closed. You can still contribute directly to the entry.'), 409)
        entry = get_entry(dictionary, response_to.entry_id)
    editing = bool(entry and request.GET.get('wording') == '1' and not response_to and not audio_only and not picture_only)
    initial = {'publish_now': is_editor(request.user, dictionary), 'base_version': entry.text_version if entry else 0}
    if entry:
        from .text import field_snapshot
        initial['text_snapshot'] = signing.dumps({'entry': entry.pk, 'fields': field_snapshot(entry)}, salt='community-text-fields')
    if editing:
        initial.update(word=entry.word, meaning=entry.meaning, category=entry.category, edit_text=True)
    if picture_only:
        form = EntryPictureForm(request.POST or None, request.FILES or None, initial=initial)
    elif audio_only:
        form = EntryAudioForm(request.POST or None, request.FILES or None, initial=initial)
    else:
        form = ContributionForm(request.POST or None, request.FILES or None, initial=initial, dictionary=dictionary,
            user=request.user, check_entry=entry if editing and not dictionary.is_simple else None)
        if dictionary.is_simple and (entry is None or editing):
            form.fields['word'].required = True
            form.fields['word'].label = gettext('Word or expression')
    if request.method == 'POST':
        if not form.is_valid():
            return fail(request, form.errors.as_text())
        if response_to and not form.cleaned_data.get('prepared_' + ('photo' if response_to.kind == 'image' else 'audio')):
            return fail(request, gettext('Please add the requested picture or recording.'))
        def create(paths):
            if response_to:
                response_to.refresh_from_db()
                if response_to.progress in {'complete', 'withdrawn'}:
                    raise Conflict(gettext('This request has closed. Reload the entry before contributing.'))
            target = entry or Entry.objects.create(dictionary=dictionary, created_by=request.user)
            before = (target.word, target.meaning)
            from .port_vocabulary import sentence_snapshot
            check_snapshot = sentence_snapshot(target) if form.cleaned_data.get('check_after_save') else None
            publish = bool(is_editor(request.user, dictionary) and form.cleaned_data.get('publish_now'))
            add_contributions(target, request.user, form.cleaned_data, paths, publish=publish, response_to=response_to)
            target.refresh_from_db()
            if not dictionary.is_simple and entry and publish and before != (target.word, target.meaning):
                from .refresh import available
                if available(request.user, target):
                    if check_snapshot:
                        from .improve import auto_start
                        return auto_start(request, target, check_snapshot, form.cleaned_data.get('check_quote', ''))
                    return reverse('community_dictionary:refresh-start', args=[dictionary.pk, target.pk])
            return entry_url(target)
        scope = f'contribute:{entry.pk if entry else 0}:{request_id or 0}'
        return perform(request, dictionary, scope, create)
    template = ('community_dictionary/add_picture.html' if picture_only else
        'community_dictionary/record_audio.html' if audio_only else 'community_dictionary/contribute.html')
    image = summary(entry, dictionary)['image'] if audio_only or picture_only else None
    return render(request, template, context(request, dictionary, entry=entry, image=image, response_to=response_to, editing=editing, form=form))


@login_required
def entry_detail(request, pk, entry_id):
    dictionary = get_dictionary(request.user, pk)
    entry = get_entry(dictionary, entry_id)
    if dictionary.is_simple and entry.entry_type == 'word':
        from . import public_browsing as public
        from .simple import detail
        current = public.words(dictionary).filter(pk=entry.pk).first()
        if current:
            return detail(request, dictionary, current)
    from .reading import navigation as reading_navigation, page_jump
    navigation = reading_navigation(dictionary, entry)
    destination = page_jump(navigation, request.GET)
    if destination:
        return redirect(destination)
    presentation = summary(entry, dictionary)
    from .capture_forms import DescriptionModeForm
    from .capture import image_statuses
    description_modes=DescriptionModeForm(initial={'input_mode':request.session.get(f'capture-{pk}',{}).get('input_mode','text')})
    if 'picture' in request.GET:
        try:
            picture_id = int(request.GET['picture'])
            if not 0 < picture_id < 2**63:
                raise ValueError
        except (ValueError, TypeError):
            raise Http404
        presentation['image'] = get_object_or_404(entry.contributions, pk=picture_id, kind='image', status__in=image_statuses(request.user,dictionary))
        if not presentation['image'].file_path:
            raise Http404
    image = presentation['image']
    can_describe_image=bool(dictionary.sentence_capture_enabled and image and image.file_path and
        image.status in image_statuses(request.user,dictionary))
    extra_words = list(linked_words(image, dictionary)) if image and image.status == 'accepted' else []
    link_form = None
    if image and image.status == 'accepted' and is_editor(request.user, dictionary):
        link_form = LinkWordForm(dictionary=dictionary, source_entry_id=entry.pk)
        link_form.fields['word_entry'].queryset = link_form.fields['word_entry'].queryset.exclude(pk__in=[e.pk for e in extra_words])
    contributions = [c for c in entry.contributions.all() if c.status not in {'removed', 'withdrawn', 'rejected'} or (c.status == 'rejected' and (c.author_id == request.user.pk or is_editor(request.user, dictionary)))]
    from .editorial import matches_previous_sense, verse_lines
    from .lexicon import recordings
    can_restore = (entry.entry_type == 'word' and is_editor(request.user, dictionary)
                   and not recordings(entry, dictionary))
    for contribution in contributions:
        contribution.can_confirm_pronunciation = can_restore and matches_previous_sense(contribution, entry, dictionary)
        contribution.outdated_tts = outdated_tts(contribution, entry, dictionary)
        from .text import FIELDS
        contribution.component_version = getattr(entry, FIELDS.get(contribution.text_field, ('current_text', 'text_version'))[1])
        contribution.is_current_component = contribution.text_field in FIELDS and getattr(entry, FIELDS[contribution.text_field][0] + '_id') == contribution.pk
    members_requests = entry.requests.select_related('partnership', 'created_by', 'completed_with').prefetch_related('responses')
    from .capture import sentence_context
    sentence_data = sentence_context(entry)
    sentence_data['verse_lines'] = verse_lines(entry, entry.word)
    linked_rows = [word_row(e, dictionary) for e in extra_words]
    # Sentence links and picture tags often point to the same word. Keep one
    # playable row per entry (not spelling: identical lemmas can have senses).
    picture_words = {}
    for row in [*sentence_data['sentence_words'], *linked_rows]:
        picture_words.setdefault(row['entry'].pk, row)
    sentence_data['picture_words'] = list(picture_words.values())
    sentence_ids = {row['entry'].pk for row in sentence_data['sentence_words']}
    sentence_data['removable_picture_words'] = [row for row in linked_rows if row['entry'].pk not in sentence_ids]
    if link_form:
        link_form.fields['word_entry'].queryset = link_form.fields['word_entry'].queryset.exclude(pk__in=sentence_ids)
    from .port_vocabulary import pending
    sentence_data['vocabulary_needs_refresh'] = entry.entry_type == 'sentence' and pending(entry)
    sentence_data['reading_navigation'] = navigation
    if image and image.status == 'accepted':
        sentence_data['picture_sentences'] = Entry.objects.filter(dictionary=dictionary, entry_type='sentence', archived=False,
            selected_image__shared_from=image, selected_image__status='accepted').exclude(word='')
        if image.shared_from_id and image.shared_from.entry.dictionary_id == dictionary.pk and image.shared_from.status == 'accepted':
            sentence_data['original_picture'] = image.shared_from
    return render(request, 'community_dictionary/entry.html', context(request, dictionary, **sentence_data, **presentation, description_modes=description_modes, can_describe_image=can_describe_image, linked_words=linked_rows, link_form=link_form, contributions=contributions, audio=[c for c in contributions if c.kind == 'audio' and c.status == 'accepted' and c.file_path and not c.outdated_tts], notes=[c for c in reversed(contributions) if c.kind == 'note' and c.status != 'removed' and c.label != 'Partner request'], requests=members_requests, form=NoteForm(), can_request=Partnership.objects.filter(dictionary=dictionary, partners__user=request.user, partners__accepted=True).exists(), events=dictionary.events.filter(entry=entry).select_related('actor')[:30]), status=400 if navigation and navigation.get('jump_error') else 200)


@login_required
@require_POST
def comment(request, pk, entry_id):
    dictionary = get_dictionary(request.user, pk)
    entry = get_entry(dictionary, entry_id)
    form = NoteForm(request.POST, request.FILES)
    if not form.is_valid():
        return fail(request, form.errors.as_text())
    def create(paths):
        media = write_upload(form.cleaned_data['prepared_audio'], dictionary.pk, paths) if form.cleaned_data.get('prepared_audio') else {}
        note = Contribution.objects.create(entry=entry, author=request.user, kind='note', status='accepted', body=form.cleaned_data['body'], **media)
        event(dictionary, request.user, 'comment', entry, f'Comment {note.pk}' + ('; media permission confirmed' if media else ''))
        return entry_url(entry)
    return perform(request, dictionary, f'comment:{entry.pk}', create)


@login_required
@require_POST
def review(request, pk, contribution_id):
    dictionary = get_dictionary(request.user, pk)
    contribution = get_object_or_404(Contribution.objects.select_related('entry'), pk=contribution_id, entry__dictionary=dictionary)
    action = request.POST.get('action')
    if action == 'withdraw':
        return fail(request, gettext('Use Withdraw my content on the dictionary page.'), 409)
    if action == 'remove':
        from .collections import withdraw
        try:
            require_editor(request.user, dictionary)
            if (contribution.controlled_by_id or contribution.author_id) == request.user.pk:
                raise Conflict(gettext('Use Withdraw my content on the dictionary page for your own material.'))
            withdraw(request.user, [contribution.pk], moderator_dictionary=dictionary)
        except Conflict as exc:
            return fail(request, exc, 409)
        return redirect(entry_url(contribution.entry))
    require_editor(request.user, dictionary)
    try:
        if action == 'confirm-pronunciation':
            from .editorial import confirm_pronunciation
            confirm_pronunciation(request.user, pk, contribution.entry_id, contribution.pk, request.POST)
            return redirect(entry_url(contribution.entry))
        with transaction.atomic():
            Dictionary.objects.select_for_update().get(pk=pk)
            get_dictionary(request.user, pk)
            entry = Entry.objects.select_for_update().get(pk=contribution.entry_id)
            contribution = get_object_or_404(Contribution, pk=contribution.pk, entry=entry)
            contribution.refresh_from_db()
            if action == 'accept':
                accept(contribution, request.user)
            elif action == 'reject':
                if contribution.status != 'pending':
                    raise Conflict(gettext('This contribution is no longer awaiting review.'))
                contribution.status = 'rejected'
                contribution.save(update_fields=['status'])
                event(dictionary, request.user, action, entry, f'Contribution {contribution.pk}: {request.POST.get("reason", "")}'[:400])
            elif action == 'verse':
                from .editorial import set_line_breaks
                set_line_breaks(dictionary, entry, contribution, request.user, request.POST)
            elif action == 'restore':
                from .text import FIELDS
                if contribution.kind != 'text' or contribution.status != 'accepted' or contribution.text_field not in FIELDS:
                    raise Conflict(gettext('Only a shared, accepted text component can be restored.'))
                pointer, counter = FIELDS[contribution.text_field]
                if str(getattr(entry, counter)) != request.POST.get('version'):
                    raise Conflict(gettext('This component changed. Reload before restoring a version.'))
                restored = Contribution.objects.create(entry=entry, author=contribution.author,
                    controlled_by=contribution.controlled_by, kind='text', text_field=contribution.text_field,
                    shared_from=contribution, previous_revision=getattr(entry, pointer),
                    base_version=getattr(entry, counter), provenance={**contribution.provenance, 'restored_by': request.user.pk},
                    **{contribution.text_field: getattr(contribution, contribution.text_field)})
                accept(restored, request.user)
                event(dictionary, request.user, 'restore_text', entry, f'Restored contribution {contribution.pk} as {restored.pk}')
            elif action == 'select':
                if contribution.kind != 'image' or contribution.status != 'accepted':
                    raise Conflict(gettext('Choose an accepted picture.'))
                entry.selected_image = contribution
                entry.save(update_fields=['selected_image'])
                event(dictionary, request.user, 'select_image', entry, f'Contribution {contribution.pk}')
            else:
                return fail(request, gettext('Unknown review action.'))
    except Conflict as exc:
        return fail(request, exc, 409)
    return redirect(entry_url(contribution.entry))


@login_required
@require_POST
def remove_entry(request, pk, entry_id):
    dictionary = get_dictionary(request.user, pk)
    require_editor(request.user, dictionary)
    entry = get_entry(dictionary, entry_id)
    from .collections import withdraw
    with transaction.atomic():
        ids = list(entry.contributions.exclude(status='removed').values_list('pk', flat=True))
        if ids:
            withdraw(request.user, ids, moderator_dictionary=dictionary)
        entry.archived = True
        entry.save(update_fields=['archived'])
        entry.requests.update(withdrawn=True)
        ImageWordLink.objects.filter(word_entry=entry).delete()
        event(dictionary, request.user, 'archive_entry', entry, 'Contributions retained in personal collections')
    return redirect('community_dictionary:dictionary', pk=pk)


@login_required
def ask(request, pk, entry_id):
    dictionary = get_dictionary(request.user, pk)
    entry = get_entry(dictionary, entry_id)
    form = RequestForm(request.POST or None, request.FILES or None, user=request.user, dictionary=dictionary)
    if request.method == 'POST':
        if not form.is_valid():
            return fail(request, form.errors.as_text())
        def create(paths):
            req = Request.objects.create(entry=entry, partnership=form.cleaned_data['partnership'], kind=form.cleaned_data['kind'], note=form.cleaned_data['note'], created_by=request.user)
            if form.cleaned_data.get('prepared_audio') or form.cleaned_data.get('note'):
                media = write_upload(form.cleaned_data['prepared_audio'], dictionary.pk, paths) if form.cleaned_data.get('prepared_audio') else {}
                Contribution.objects.create(entry=entry, author=request.user, kind='note', status='accepted',
                    body=form.cleaned_data.get('note', ''), label='Partner request', request=req, **media)
            event(dictionary, request.user, 'request', entry, f'Request {req.pk}: {req.kind}' + ('; media permission confirmed' if form.cleaned_data.get('prepared_audio') else ''))
            return entry_url(entry)
        return perform(request, dictionary, f'ask:{entry.pk}', create)
    return render(request, 'community_dictionary/ask.html', context(request, dictionary, entry=entry, form=form))


@login_required
def queue(request, pk):
    dictionary = get_dictionary(request.user, pk)
    groups = Partnership.objects.filter(dictionary=dictionary, partners__user=request.user, partners__accepted=True)
    reqs = Request.objects.filter(partnership__in=groups).select_related('entry__selected_image', 'partnership', 'created_by', 'completed_with').prefetch_related('responses', 'entry__contributions')
    selected = request.GET.get('group', '')
    if selected.isdigit():
        reqs = reqs.filter(partnership_id=int(selected))
    show = request.GET.get('show', 'all')
    rows = []
    for req in reqs:
        state = req.progress
        if state in {'complete', 'withdrawn'} and show != 'history':
            continue
        if show == 'history' and state not in {'complete', 'withdrawn'}:
            continue
        if show in {'audio', 'image'} and req.kind != show:
            continue
        if show == 'awaiting' and state != 'awaiting':
            continue
        rows.append({'request': req, 'state': state, **summary(req.entry, dictionary)})
    return render(request, 'community_dictionary/queue.html', context(request, dictionary, rows=rows, groups=groups, show=show, selected=selected))


@login_required
@require_POST
@transaction.atomic
def request_action(request, pk, request_id):
    Dictionary.objects.select_for_update().get(pk=pk)
    dictionary = get_dictionary(request.user, pk)
    req = get_object_or_404(Request, pk=request_id, entry__dictionary=dictionary)
    if req.created_by_id != request.user.pk:
        require_editor(request.user, dictionary)
    action = request.POST.get('action')
    if action not in {'withdraw', 'reopen'}:
        return fail(request, gettext('Unknown request action.'))
    req.withdrawn = action == 'withdraw'
    if action == 'reopen':
        req.completed_with = None
    req.save()
    event(dictionary, request.user, action + '_request', req.entry, f'Request {req.pk}')
    return redirect(entry_url(req.entry))


def member_users(dictionary):
    withdrawn = Participation.objects.filter(dictionary=dictionary, withdrawn=True).values('user_id')
    return get_user_model().objects.filter(is_active=True).filter(Q(pk=dictionary.owner_id) | Q(membership__dictionary=dictionary, membership__accepted=True, membership__status='active')).exclude(pk__in=withdrawn).distinct().order_by('username')


@login_required
@require_POST
@transaction.atomic
def dictionary_visibility(request, pk):
    get_object_or_404(Dictionary.objects.select_for_update(), pk=pk)
    dictionary = get_dictionary(request.user, pk)
    require_owner(request.user, dictionary)
    visibility = request.POST.get('visibility')
    if visibility not in {'visible', 'hidden'}:
        return fail(request, gettext('Choose Visible or Hidden.'), 400)
    hidden = visibility == 'hidden'
    # Hiding keeps member access but closes public access. Unhiding requires a
    # fresh public-sharing decision, rather than silently republishing content.
    if dictionary.hidden != hidden:
        dictionary.hidden = hidden
        dictionary.save(update_fields=['hidden'])
        event(dictionary, request.user, 'dictionary_visibility', detail=visibility)
    if hidden and dictionary.public_browsing_enabled:
        dictionary.public_browsing_enabled = False
        dictionary.public_browsing_revision += 1
        dictionary.save(update_fields=['public_browsing_enabled', 'public_browsing_revision'])
        event(dictionary, request.user, 'public_browsing', detail='Disabled by hiding dictionary')
    if hidden and dictionary.discoverable:
        dictionary.discoverable = False
        dictionary.discovery_revision += 1
        dictionary.save(update_fields=['discoverable', 'discovery_revision'])
        event(dictionary, request.user, 'dictionary_discovery', detail='Disabled by hiding dictionary')
    messages.success(request, gettext('Dictionary hidden from the main list.') if hidden else
                     gettext('Dictionary visible in the main list again.'))
    return redirect('community_dictionary:settings', pk=pk)


@login_required
@require_http_methods(['GET', 'POST'])
@transaction.atomic
def dictionary_settings(request, pk):
    if request.method == 'POST':
        get_object_or_404(Dictionary.objects.select_for_update(), pk=pk)
    dictionary = get_dictionary(request.user, pk)
    # Every active member has personal preferences; dictionary policy remains owner-only.
    form = DictionarySettingsForm(instance=dictionary)
    if request.method == 'POST':
        require_owner(request.user, dictionary)
        form = DictionarySettingsForm(request.POST, instance=dictionary)
        if form.is_valid():
            if set(form.changed_data) & {'sentence_capture_enabled', 'tts_enabled', 'language', 'explanation_language'}:
                dictionary.capture_revision += 1
                from .capture import discard
                from .models import PictureCapture
                discard(PictureCapture.objects.filter(dictionary=dictionary).exclude(status='discarded'))
            if {'image_generation_enabled', 'automatic_word_images'} & set(form.changed_data):
                dictionary.image_generation_revision += 1
                from .image_generation import discard_studies
                from .models import ImageStudy
                discard_studies(ImageStudy.objects.filter(dictionary=dictionary, status__in=['processing', 'ready']))
            form.save()
            event(dictionary, request.user, 'dictionary_settings')
            messages.success(request, gettext('Dictionary settings saved.'))
            return redirect('community_dictionary:settings', pk=pk)
        # Bound form values survive, but style controls reflect saved policy.
        dictionary.refresh_from_db()
    from .capture_limits import usage
    from .capture_limit_views import AllowanceForm
    from .batch_views import RenameForm
    from .public_views import AccessForm
    from .discovery_views import DiscoveryForm
    from .discovery import pending_for
    from django.urls import reverse
    from .guided_views import settings_context
    from .image_generation import daily_usage as image_usage
    return render(request, 'community_dictionary/settings.html', context(request, dictionary, settings_form=form,
        **settings_context(request, dictionary),
        discovery_form=DiscoveryForm(initial={'revision': dictionary.discovery_revision}),
        pending_membership_count=pending_for(request.user).filter(dictionary=dictionary).count(),
        public_access_form=AccessForm(initial={'revision': dictionary.public_browsing_revision}),
        public_url=request.build_absolute_uri(reverse('community_dictionary:public-dictionary', args=[pk])),
        rename_form=RenameForm(initial={'name':dictionary.name}),
        capture_usage=usage(dictionary,request.user),
        image_counts=image_usage(dictionary,request.user),
        capture_allowance_form=AllowanceForm(initial={'daily_limit':dictionary.capture_daily_limit})))


@login_required
@require_http_methods(['GET'])
def dictionary_tools(request, pk):
    dictionary = get_dictionary(request.user, pk)
    require_owner(request.user, dictionary)
    return render(request, 'community_dictionary/tools.html', context(request, dictionary))


@login_required
@transaction.atomic
def people(request, pk):
    if request.method == 'POST':
        get_object_or_404(Dictionary.objects.select_for_update(), pk=pk)
    dictionary = get_dictionary(request.user, pk)
    if dictionary.personal:
        raise Http404
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'settings':
            # Keep forms opened before this update working, with the same checks.
            return dictionary_settings(request, pk)
        elif action == 'invite':
            require_owner(request.user, dictionary)
            user = get_user_model().objects.filter(username=request.POST.get('username', '').strip(), is_active=True).first()
            role = request.POST.get('role', 'member')
            if not user or user.pk == dictionary.owner_id or role not in {'member', 'editor', 'co_owner'}:
                return fail(request, gettext('Choose an existing account other than the owner, and a valid role.'))
            from . import membership as membership_service
            with transaction.atomic():
                locked = Dictionary.objects.select_for_update().get(pk=dictionary.pk)
                existing = Membership.objects.filter(dictionary=dictionary, user=user).first()
                if existing:
                    if existing.role != role:
                        try:
                            decision = membership_service.propose(request.user, locked, 'role', existing, role)
                        except Conflict as exc:
                            return fail(request, exc, 409)
                        messages.success(request, gettext('Role change saved.') if decision.status == 'applied' else
                                         gettext('Role change proposed. A different coordinator must approve it.'))
                    else:
                        messages.success(request, gettext('Membership retained. Use the status controls to reactivate an inactive member.'))
                else:
                    # A new coordinator must first join as an ordinary member.
                    if role != 'member' and locked.membership_policy == 'coordinators':
                        return fail(request, gettext('Invite as a member first, then propose the role change.'), 409)
                    Membership.objects.create(dictionary=dictionary, user=user, role=role)
                    locked.membership_revision += 1
                    locked.save(update_fields=['membership_revision'])
                    event(dictionary, request.user, 'invite', detail=user.username)
                    messages.success(request, gettext('Invitation saved. No email is sent.'))
        elif action == 'remove_member':
            return fail(request, gettext('Use Make inactive. Membership and contribution rights are retained.'), 409)
        elif action == 'create_group':
            name = request.POST.get('name', '').strip()[:100]
            ids = set(request.POST.getlist('partners'))
            valid = list(member_users(dictionary).filter(pk__in=[int(i) for i in ids if i.isdigit()]).exclude(pk=request.user.pk))
            if not name or not valid or len(valid) != len(ids - {str(request.user.pk)}):
                return fail(request, gettext('Name the partnership and choose at least one other dictionary member.'))
            with transaction.atomic():
                group = Partnership.objects.create(dictionary=dictionary, name=name, created_by=request.user)
                Partner.objects.create(partnership=group, user=request.user, accepted=True)
                Partner.objects.bulk_create([Partner(partnership=group, user=user) for user in valid])
                event(dictionary, request.user, 'create_partnership', detail=f'{group.pk}: {name}')
        elif action in {'join_group', 'leave_group'}:
            partner = get_object_or_404(Partner, pk=request.POST.get('partner_id'), user=request.user, partnership__dictionary=dictionary)
            if action == 'join_group':
                partner.accepted = True
                partner.save(update_fields=['accepted'])
            else:
                partner.delete()
            event(dictionary, request.user, action)
        elif action == 'invite_partner':
            group = get_object_or_404(Partnership, pk=request.POST.get('group_id'), dictionary=dictionary, partners__user=request.user, partners__accepted=True)
            user = member_users(dictionary).filter(username=request.POST.get('username', '').strip()).first()
            if not user:
                return fail(request, gettext('Choose someone who has already joined this dictionary.'))
            Partner.objects.get_or_create(partnership=group, user=user)
            event(dictionary, request.user, 'invite_partner', detail=f'{group.pk}: {user.username}')
        else:
            return fail(request, gettext('Unknown membership action.'))
        return redirect('community_dictionary:people', pk=pk)
    my_partners = Partner.objects.filter(user=request.user, partnership__dictionary=dictionary).select_related('partnership')
    group_rows = [{'group': p.partnership, 'membership': p, 'members': p.partnership.partners.select_related('user')} for p in my_partners]
    # Match the existing project collaborator picker: usernames only, owner-only.
    # Include current members because this same form also changes their roles.
    invite_accounts = (
        get_user_model().objects.filter(is_active=True).exclude(pk=dictionary.owner_id)
        .order_by('username').values_list('username', flat=True)
        if is_owner(request.user, dictionary) else []
    )
    memberships = list(dictionary.memberships.exclude(user_id=dictionary.owner_id).select_related('user'))
    for member in memberships:
        member.can_manage = dictionary.owner_id == request.user.pk or member.role != 'co_owner'
    withdrawn_users = set(Participation.objects.filter(dictionary=dictionary, withdrawn=True).values_list('user_id', flat=True))
    for member in memberships:
        member.content_withdrawn = member.user_id in withdrawn_users
    return render(request, 'community_dictionary/people.html', context(request, dictionary, memberships=memberships, can_manage_memberships=is_owner(request.user, dictionary) or (dictionary.membership_policy == 'coordinators' and is_coordinator(request.user, dictionary)), people=member_users(dictionary), invite_accounts=invite_accounts, group_rows=group_rows, image_ladder_rows=image_ladder(request.user), decisions=dictionary.membership_decisions.select_related('member__user', 'proposed_by', 'approved_by')[:30]))


@login_required
def media(request, pk, contribution_id):
    dictionary = get_dictionary(request.user, pk)
    item = get_object_or_404(Contribution, pk=contribution_id, entry__dictionary=dictionary)
    if dictionary.is_simple and item.withdrawal_holds.exists():
        raise Http404
    if not item.file_path or item.status in {'removed', 'withdrawn'}:
        raise Http404
    # Withdrawn material is no longer shared, while editors can inspect rejected proposals.
    if item.status == 'rejected' and item.author_id != request.user.pk and not is_editor(request.user, dictionary):
        raise Http404
    if request.GET.get('thumbnail') == '1' and item.kind == 'image':
        return word_picture_thumbnail(item.file_path)
    return private_media_response(request, item.file_path, item.mime_type, f'contribution-{item.pk}')


def word_picture_thumbnail(relative):
    """Small private bytes, after the normal media permission check on every request."""
    import io
    import warnings
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(path_for(relative)) as source:
                if source.width * source.height > 16_000_000:
                    raise Http404
                image = ImageOps.exif_transpose(source).convert('RGBA')
                image.thumbnail((256, 256))
                background = Image.new('RGB', image.size, 'white')
                background.paste(image, mask=image.getchannel('A'))
                output = io.BytesIO()
                background.save(output, 'JPEG', quality=80)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise Http404
    return HttpResponse(output.getvalue(), content_type='image/jpeg', headers={
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


def private_media_response(request, relative, mime_type, filename):
    path = path_for(relative)
    if not path.is_file():
        raise Http404
    size = path.stat().st_size
    range_header = request.headers.get('Range', '')
    if range_header:
        match = re.fullmatch(r'bytes=(\d*)-(\d*)', range_header)
        if not match or not any(match.groups()):
            return HttpResponse(status=416, headers={'Content-Range': f'bytes */{size}'})
        left, right = match.groups()
        start = int(left) if left else max(0, size - int(right))
        end = min(int(right), size - 1) if left and right else size - 1
        if start >= size or end < start or (not left and int(right) == 0):
            return HttpResponse(status=416, headers={'Content-Range': f'bytes */{size}'})
        def chunks():
            with path.open('rb') as stream:
                stream.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = stream.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
        response = StreamingHttpResponse(chunks(), status=206, content_type=mime_type)
        response['Content-Range'] = f'bytes {start}-{end}/{size}'
        response['Content-Length'] = end - start + 1
    else:
        response = FileResponse(path.open('rb'), content_type=mime_type)
    response['Accept-Ranges'] = 'bytes'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Content-Disposition'] = f'inline; filename="{filename}{path.suffix}"'
    return response


@login_required
@transaction.atomic
def export_dictionary(request, pk):
    dictionary = get_dictionary(request.user, pk)
    require_owner(request.user, dictionary)
    Dictionary.objects.select_for_update().get(pk=pk)
    dictionary = get_dictionary(request.user, pk)
    require_owner(request.user, dictionary)
    sets = [Dictionary.objects.filter(pk=pk), dictionary.memberships.all(), dictionary.partnerships.all(), Partner.objects.filter(partnership__dictionary=dictionary), dictionary.entries.all(), Contribution.objects.filter(entry__dictionary=dictionary).exclude(status__in=['withdrawn', 'removed']), Request.objects.filter(entry__dictionary=dictionary), ImageWordLink.objects.filter(image__entry__dictionary=dictionary, word_entry__dictionary=dictionary), dictionary.events.exclude(action__startswith='accounting_'), dictionary.membership_decisions.all()]
    from .models import SentenceWord, AttentionReport, LanguageCheck
    from .models import LemmaImage
    from .capture import sentence_links
    sets += [sentence_links(dictionary), AttentionReport.objects.filter(entry__dictionary=dictionary, note__entry__dictionary=dictionary),
             LanguageCheck.objects.filter(entry__dictionary=dictionary, text__entry__dictionary=dictionary)]
    # Export durable display/clue decisions, without private attempts, prompts,
    # quotes, usage or example-sentence copies.
    from .lemma_images import current as current_lemma_picture
    sets += [[row for row in LemmaImage.objects.filter(entry__dictionary=dictionary,
        status__in=['ready', 'none', 'removed']).select_related('entry__dictionary') if current_lemma_picture(row)]]
    from .models import ReadingSequence, ReadingSequenceItem
    sets += [ReadingSequence.objects.filter(dictionary=dictionary),
             ReadingSequenceItem.objects.filter(sequence__dictionary=dictionary, entry__dictionary=dictionary)]
    objects = [obj for queryset in sets for obj in queryset]
    media_items = list(Contribution.objects.filter(entry__dictionary=dictionary).exclude(status__in=['withdrawn', 'removed']).exclude(file_path=''))
    user_ids = {dictionary.owner_id}
    for obj in objects:
        for field in ['user_id', 'author_id', 'created_by_id', 'actor_id', 'controlled_by_id', 'proposed_by_id', 'approved_by_id', 'requested_by_id']:
            value = getattr(obj, field, None)
            if value:
                user_ids.add(value)
    users = list(get_user_model().objects.filter(pk__in=user_ids).values('id', 'username'))
    # Spool large bundles to a temporary file instead of holding all media in RAM.
    import tempfile
    output = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('manifest.json', json.dumps({'format': 'clara-community-dictionary', 'version': 4, 'dictionary_id': pk, 'origin': 'mixed' if any(isinstance(obj, Contribution) and obj.provenance for obj in objects) else 'human', 'users': users}, ensure_ascii=False, indent=2))
            records = json.loads(serializers.serialize('json', objects))
            exported_parts = {o.pk for o in objects if isinstance(o, Contribution)}
            exported_entries = {o.pk for o in objects if isinstance(o, Entry)}
            for row in records:
                fields = row['fields']
                if row['model'] == 'community_dictionary.contribution':
                    for field in ['shared_from', 'previous_revision']:
                        if fields.get(field) not in exported_parts:
                            fields[field] = None
                    if fields.get('withdrawn_from') not in exported_entries:
                        fields['withdrawn_from'] = None
                elif row['model'] == 'community_dictionary.entry':
                    fields['collection_source'] = None
                elif row['model'] == 'community_dictionary.dictionary':
                    fields['collection_source'] = None
                    if fields.get('image_style') not in exported_parts:
                        fields['image_style'] = None
                elif row['model'] == 'community_dictionary.lemmaimage':
                    fields.update(study=None, quote={}, analysis={})
                    if fields.get('image') is not None and fields['image'] not in exported_parts:
                        fields.update(image=None, status='removed')
            archive.writestr('records.json', json.dumps(records, ensure_ascii=False, indent=2))
            from .models import ContributionDependency
            links = list(ContributionDependency.objects.filter(derived_id__in=exported_parts).values('source_id','derived_id'))
            archive.writestr('provenance-links.json', json.dumps(links, indent=2))
            archive.writestr('README.txt', 'Portable dictionary export. records.json contains Django-labelled records and original IDs; manifest.json maps contributor IDs to usernames. media/ paths match contribution file_path fields. Reading labels and order are included as community_dictionary.readingsequence and community_dictionary.readingsequenceitem records. Additional picture-to-word links are included as community_dictionary.imagewordlink records; original picture-to-word associations follow the picture contribution’s entry. Credentials and submission receipts are excluded. provenance-links.json retains IDs of additional sources used by derived contributions; external source records are not included. Cross-dictionary withdrawal links require the full server database. This is an interchange export, not a full server backup. Use database plus private-media backups for operational restoration.\n')
            written = set()
            for item in media_items:
                if item.file_path not in written:
                    archive.write(path_for(item.file_path), 'media/' + item.file_path)
                    written.add(item.file_path)
        output.seek(0)
    except Exception:
        output.close()
        raise
    response = FileResponse(output, as_attachment=True, filename=f'community-dictionary-{pk}.zip')
    response['Cache-Control'] = 'private, no-store'
    return response

