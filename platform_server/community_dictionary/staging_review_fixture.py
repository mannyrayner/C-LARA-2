"""Fixed, repeatable reading fixtures, reachable only through staging's URLconf."""
import os

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import HttpResponseNotFound, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import Contribution, Dictionary, Entry, ReadingSequence, ReadingSequenceItem


FIXTURES = {
    'single': (('A short test story', ('The little boat leaves the harbour.',
                                      'The little boat reaches the island.')),),
    'multiple': (('The garden', ('A red flower grows in the garden.',
                                'A bee visits the red flower.')),
                 ('The night sky', ('The moon rises above the trees.',
                                    'The stars shine above the moon.'))),
}


def isolated_staging():
    database = settings.DATABASES['default']
    return (os.environ.get('CLARA_STAGING_MODE') == '1'
            and settings.ROOT_URLCONF == 'platform_server.staging_urls'
            and database.get('ENGINE') == 'django.db.backends.postgresql'
            and database.get('HOST') == '127.0.0.1'
            and database.get('NAME') == database.get('USER') == 'clara_staging')


class FixtureChanged(ValueError):
    pass


def require(ok):
    if not ok:
        raise FixtureChanged('fixed_fixture_changed')


@transaction.atomic
def prepare(user):
    """Create fixed synthetic records once; never repair or overwrite changed data."""
    require(user.username == 'staging-owner' and user.is_active
            and not user.is_staff and not user.is_superuser)
    get_user_model().objects.select_for_update().get(pk=user.pk)
    result = {}
    for key, stories in FIXTURES.items():
        dictionary, created = Dictionary.objects.get_or_create(
            owner=user, name='Staging browser review: ' + key,
            defaults={'language': 'English', 'explanation_language': 'English',
                      'photo_ai_enabled': False, 'tts_enabled': False,
                      'image_generation_enabled': False})
        require(not any((dictionary.public_browsing_enabled, dictionary.discoverable,
                         dictionary.archived, dictionary.hidden, dictionary.personal,
                         dictionary.photo_ai_enabled, dictionary.tts_enabled,
                         dictionary.image_generation_enabled)))
        if created:
            for label, words in stories:
                sequence = ReadingSequence.objects.create(dictionary=dictionary, label=label,
                                                          created_by=user)
                for position, word in enumerate(words):
                    entry = Entry.objects.create(dictionary=dictionary, created_by=user,
                        entry_type='sentence', word=word, text_version=1)
                    text = Contribution.objects.create(entry=entry, author=user, kind='text',
                        text_field='word', status='accepted', word=word,
                        provenance={'method': 'staging_browser_review_fixture'})
                    entry.current_text = text
                    entry.save(update_fields=['current_text'])
                    ReadingSequenceItem.objects.create(sequence=sequence, entry=entry,
                                                       position=position)
            dictionary.reading_revision = 1
            dictionary.save(update_fields=['reading_revision'])
        sequences = list(dictionary.reading_sequences.order_by('pk'))
        require(len(sequences) == len(stories)
                and dictionary.entries.count() == sum(len(words) for _, words in stories))
        starts = []
        for sequence, (label, words) in zip(sequences, stories):
            items = list(sequence.items.select_related('entry__current_text').order_by('position'))
            require(sequence.label == label and len(items) == len(words))
            for position, (item, word) in enumerate(zip(items, words)):
                entry, text = item.entry, item.entry.current_text
                require(item.position == position and entry.dictionary_id == dictionary.pk
                    and entry.created_by_id == user.pk and entry.entry_type == 'sentence'
                    and not entry.archived and entry.word == word and text is not None
                    and text.entry_id == entry.pk and text.author_id == user.pk
                    and text.kind == 'text' and text.text_field == 'word'
                    and text.status == 'accepted' and text.word == word
                    and text.provenance == {'method': 'staging_browser_review_fixture'}
                    and not text.withdrawal_holds.exists())
            starts.append(reverse('community_dictionary:entry', args=[dictionary.pk, items[0].entry_id]))
        result[key] = {'dictionary_url': reverse('community_dictionary:dictionary', args=[dictionary.pk]),
                       'starts': starts, 'story_count': len(stories)}
    return {'schema': 1, 'fixtures': result, 'provider_calls': False}


def staging_only(view):
    def guarded(request, *args, **kwargs):
        if not isolated_staging():
            return HttpResponseNotFound()
        return view(request, *args, **kwargs)
    return guarded


@staging_only
@login_required
@require_POST
def fixture(request):
    if (set(request.POST) - {'schema', 'csrfmiddlewaretoken'}
            or request.POST.get('schema') != '1'):
        return JsonResponse({'status': 'refused', 'reason': 'fixed_fixture_request_required'}, status=400)
    if (request.user.username != 'staging-owner' or request.user.is_staff
            or request.user.is_superuser or not request.user.is_active):
        return JsonResponse({'status': 'refused', 'reason': 'staging_fixture_owner_required'}, status=403)
    try:
        from .staging_image_batch_check import check
        check()
        return JsonResponse(prepare(request.user))
    except FixtureChanged:
        return JsonResponse({'status': 'refused', 'reason': 'fixed_fixture_changed'}, status=409)
