"""Fixed synthetic Simple/Full fixtures, absent from production routing."""
import io
import wave

from django.db import transaction
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from PIL import Image

from .models import Contribution, Dictionary, Entry, LemmaImage
from .staging_review_fixture import staging_only, require, FixtureChanged
from .storage import write_upload, delete_file

WORDS = [('Evening star', 'A bright point in the sky', 'Sky', 'word'),
         ('The silver moon', 'A complete multiword title', 'Titles', 'word'),
         ('A sentence stays in Full mode.', 'Sentence fixture', 'Sentences', 'sentence')]


def prepare(user):
    from . import lemma_images
    paths = []
    try:
        with transaction.atomic():
            require(user.username == 'staging-owner' and user.is_active and not user.is_staff and not user.is_superuser)
            get_user_model().objects.select_for_update().get(pk=user.pk)
            result = {}
            for mode in ('simple', 'full'):
                dictionary, created = Dictionary.objects.get_or_create(owner=user, name='Staging presentation review: ' + mode,
                    defaults={'presentation_mode': mode, 'language': 'English', 'explanation_language': 'English',
                              'photo_ai_enabled': False, 'tts_enabled': False, 'image_generation_enabled': False,
                              'public_browsing_enabled': mode == 'simple'})
                require(not any((dictionary.archived, dictionary.hidden, dictionary.personal, dictionary.discoverable,
                                 dictionary.photo_ai_enabled, dictionary.tts_enabled, dictionary.image_generation_enabled)))
                require(dictionary.public_browsing_enabled == (mode == 'simple'))
                if created:
                    for word, meaning, category, kind in WORDS:
                        e = Entry.objects.create(dictionary=dictionary, created_by=user, entry_type=kind)
                        for field, value in [('word', word), ('meaning', meaning), ('category', category)]:
                            c = Contribution.objects.create(entry=e, author=user, kind='text', status='accepted',
                                text_field=field, **{field: value}, provenance={'method': 'simple_staging_fixture'})
                            setattr(e, field, value)
                            setattr(e, 'current_' + {'word': 'text'}.get(field, field), c)
                        e.save()
                    e = dictionary.entries.get(word=WORDS[0][0])
                    pictures = []
                    for colour in ('blue', 'yellow'):
                        data = io.BytesIO(); Image.new('RGB', (48, 36), colour).save(data, 'PNG')
                        pictures.append(Contribution.objects.create(entry=e, author=user, kind='image', status='accepted',
                            label='Synthetic staging picture', **write_upload((data.getvalue(), 'image/png', '.png'), dictionary.pk, paths)))
                    e.selected_image = pictures[0]; e.save(update_fields=['selected_image'])
                    LemmaImage.objects.create(entry=e, requested_by=user, image=pictures[1], status='ready',
                        suitability='clue', snapshot=lemma_images.basis(e))
                    data = io.BytesIO()
                    with wave.open(data, 'wb') as stream:
                        stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(8000); stream.writeframes(b'\x00\x00' * 16000)
                    Contribution.objects.create(entry=e, author=user, kind='audio', status='accepted',
                        label='Synthetic silent staging recording', **write_upload((data.getvalue(), 'audio/wav', '.wav'), dictionary.pk, paths))
                entries = list(dictionary.entries.order_by('pk'))
                require([(e.word, e.meaning, e.category, e.entry_type) for e in entries] == WORDS)
                require(all(e.created_by_id == user.pk and not e.archived and e.current_text and
                            e.current_text.status == 'accepted' for e in entries))
                for e in entries:
                    require(e.contributions.count() == (6 if e.pk == entries[0].pk else 3))
                    require(not e.contributions.exclude(status='accepted', author=user).exists())
                    require(not e.contributions.filter(withdrawal_holds__isnull=False).exists())
                    for field, pointer in [('word', e.current_text), ('meaning', e.current_meaning), ('category', e.current_category)]:
                        require(pointer is not None and pointer.entry_id == e.pk and pointer.kind == 'text' and
                                pointer.text_field == field and getattr(pointer, field) == getattr(e, field))
                first = entries[0]
                shared = LemmaImage.objects.filter(entry=first).first()
                require(shared is not None and shared.status == 'ready' and shared.suitability == 'clue' and
                        lemma_images.current(shared) and shared.image_id != first.selected_image_id and
                        first.contributions.filter(pk=shared.image_id, kind='image', status='accepted').exists() and
                        first.contributions.filter(pk=first.selected_image_id, kind='image', status='accepted').exists())
                # Inspect an estimate in staging without granting its synthetic
                # owner staff permission. No provider request or charge occurs.
                from . import cost_records
                if mode == 'simple' and cost_records.reconciliation(dictionary) is None:
                    cost_records.reconcile(dictionary, user, previous=0, mode='estimate', value='12.50',
                        through=timezone.now(), source='Synthetic staging estimate for presentation review; not real expenditure.')
                result[mode] = {'dictionary_url': reverse('community_dictionary:dictionary', args=[dictionary.pk]),
                    'public_url': reverse('community_dictionary:public-dictionary', args=[dictionary.pk]),
                    'entry_url': reverse('community_dictionary:entry', args=[dictionary.pk, entries[0].pk]),
                    'sentence_url': reverse('community_dictionary:entry', args=[dictionary.pk, entries[-1].pk]),
                    'settings_url': reverse('community_dictionary:settings', args=[dictionary.pk])}
            return {'schema': 1, 'fixtures': result, 'provider_calls': False}
    except Exception:
        for path in paths:
            delete_file(path)
        raise


@staging_only
@login_required
@require_POST
def fixture(request):
    if set(request.POST) - {'schema', 'csrfmiddlewaretoken'} or request.POST.get('schema') != '1':
        return JsonResponse({'status': 'refused'}, status=400)
    if request.user.username != 'staging-owner' or request.user.is_staff or request.user.is_superuser:
        return JsonResponse({'status': 'refused'}, status=403)
    try:
        return JsonResponse(prepare(request.user))
    except FixtureChanged:
        return JsonResponse({'status': 'fixture_changed'}, status=409)
