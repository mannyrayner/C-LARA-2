"""One accepted word collection, reusing the existing permissions and media.

No provider calls, content conversion, spelling-based grouping or new selectors.
The shared word picture is authoritative; a usable entry picture is the fallback.
"""
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import render
from django.urls import reverse

from . import public_browsing as public


def usable_media(part):
    from .storage import path_for
    try:
        return bool(part.file_path and path_for(part.file_path).is_file())
    except (OSError, ValidationError):
        return False


def picture(entry, dictionary, *, shared=None):
    from .lemma_images import picture as shared_picture
    entry.dictionary = dictionary
    images = ([p for p in entry.public_media if p.kind == 'image'] if hasattr(entry, 'public_media') else
              list(public.contributions(dictionary).filter(entry=entry, kind='image').exclude(file_path='')))
    images = [part for part in images if usable_media(part)]
    shared = shared_picture(entry) if shared is None else shared
    return (next((p for p in images if p.pk == shared.get('id')), None) or
            next((p for p in images if p.pk == entry.selected_image_id), None) or next(iter(images), None))


def query_context(request):
    # Only local, bounded collection filters are carried through. Never a user URL.
    return urlencode({k: request.GET[k][:200 if k == 'q' else 80] for k in ('q', 'category', 'page')
                      if request.GET.get(k)})


def row(entry, dictionary, *, visitor=False, query=''):
    data = public.row(entry, dictionary)
    image = picture(entry, dictionary, shared=data['lemma_picture'])
    route = 'public-' if visitor else ''
    data['url'] = reverse('community_dictionary:' + route + 'entry', args=[dictionary.pk, entry.pk])
    if query:
        data['url'] += '?' + query
    data['image'] = image
    data['image_url'] = reverse('community_dictionary:' + route + 'media', args=[dictionary.pk, image.pk]) if image else ''
    audio = next((part for part in public.media_for(entry, dictionary) if part.kind == 'audio' and usable_media(part)), None)
    data['audio'] = public.media_row(audio) if audio and visitor else audio
    return data


def collection(request, dictionary, *, visitor=False):
    from .public_views import context as visitor_context
    from .views import context
    query = request.GET.get('q', '').strip()[:200]
    category = request.GET.get('category', '')[:80]
    entries = public.words(dictionary).order_by('public_word', 'pk')
    categories = entries.exclude(public_category='').values_list('public_category', flat=True).distinct().order_by('public_category')
    if query:
        entries = entries.filter(Q(public_word__icontains=query) | Q(public_meaning__icontains=query))
    if category:
        entries = entries.filter(public_category=category)
    page = Paginator(entries, 24).get_page(request.GET.get('page'))
    values = dict(rows=[row(e, dictionary, visitor=visitor, query=query_context(request)) for e in page],
                  page=page, query=query, category=category, categories=categories,
                  content_first_browse=True)
    if not visitor:
        from .participation import controls
        values['participation'] = controls(request.user, dictionary)
    return render(request, 'community_dictionary/simple_collection.html',
                  (visitor_context if visitor else context)(request, dictionary, **values))


def detail(request, dictionary, entry, *, visitor=False):
    from .public_views import context as visitor_context
    from .views import context
    from .forms import NoteForm
    from .lexicon import outdated_tts
    from .permissions import is_editor
    from .text import FIELDS
    data = row(entry, dictionary, visitor=visitor)
    route = 'public-dictionary' if visitor else 'dictionary'
    back = reverse('community_dictionary:' + route, args=[dictionary.pk])
    if query_context(request):
        back += '?' + query_context(request)
    values = dict(row=data, entry=entry, image=data['image'], back_url=back)
    if not visitor:
        parts = [c for c in entry.contributions.all() if c.status in {'accepted', 'pending'} or
                 (c.status == 'rejected' and (c.author_id == request.user.pk or is_editor(request.user, dictionary)))]
        for part in parts:
            part.outdated_tts = outdated_tts(part, entry, dictionary)
            part.component_version = getattr(entry, FIELDS.get(part.text_field, ('current_text', 'text_version'))[1])
            part.is_current_component = part.text_field in FIELDS and getattr(entry, FIELDS[part.text_field][0] + '_id') == part.pk
        values.update(contributions=parts, pending=sum(c.status == 'pending' for c in parts),
                      notes=[c for c in reversed(parts) if c.kind == 'note'], form=NoteForm(),
                      events=dictionary.events.filter(entry=entry).select_related('actor')[:30])
    return render(request, 'community_dictionary/simple_entry.html',
                  (visitor_context if visitor else context)(request, dictionary, **values))
