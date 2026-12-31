"""Member-only, non-persistent learning games."""
import random
import secrets
import re

from django.utils.translation import gettext
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from . import practice, picture_practice, practice_fund
from .lexicon import outdated_tts
from .models import Contribution
from .permissions import get_dictionary
from .views import context, private_media_response


@login_required
@require_GET
def home(request, pk):
    dictionary = get_dictionary(request.user, pk)
    rows, categories, _ = practice.catalogue(dictionary, request.GET.get('category', ''))
    return render(request, 'community_dictionary/practice.html', context(request, dictionary,
        describe_pictures=not dictionary.is_simple and picture_practice.available(dictionary),
        **page_data(request, dictionary, rows, categories)))


def page_data(request, dictionary, rows, categories, *, public=False):
    modes = [{'value': mode, 'label': gettext(label), 'count': len(practice.eligible(rows, mode))}
             for mode, label in practice.MODES]
    # The visitor and member menus must agree, even before login.
    return dict(practice_payment=practice_fund.mode(practice_fund.current()),
        categories=categories, selected_category=request.GET.get('category', ''),
        practice_modes=modes, has_cards=any(mode['count'] for mode in modes),
        puzzle_count=len(practice.puzzle_candidates(rows)),
        practice_data_url=reverse('community_dictionary:' + ('public-practice-data' if public else 'practice-data'), args=[dictionary.pk]))


@login_required
@require_GET
def data(request, pk):
    dictionary = get_dictionary(request.user, pk)
    rows, _, revision = practice.catalogue(dictionary, request.GET.get('category', ''))
    return game_response(request, rows, revision)


def game_response(request, rows, revision):
    if request.GET.get('validate'):
        return JsonResponse({'valid': request.GET['validate'] == revision})
    game = request.GET.get('game', 'flashcards')
    seed = request.GET.get('seed', '') or secrets.token_hex(16)
    if not re.fullmatch(r'[0-9a-f]{32}', seed):
        return JsonResponse({'error': gettext('Choose a game.')}, status=400)
    rng = random.Random(seed)
    if game == 'flashcards':
        mode = request.GET.get('mode', 'image-text')
        if mode not in dict(practice.MODES):
            return JsonResponse({'error': gettext('Choose a flashcard direction.')}, status=400)
        style = request.GET.get('style', 'recall')
        if style not in {'choice', 'recall'}:
            return JsonResponse({'error': gettext('Choose multiple choice or reveal the answer.')}, status=400)
        if style == 'choice':
            cards = practice.choice_cards(rows, mode, rng=rng)
            if not cards:
                return JsonResponse({'error': gettext('There are not enough distinct answers for multiple choice in this category. Choose another category or use Reveal the answer.')}, status=400)
        else:
            cards = practice.eligible(rows, mode)
            rng.shuffle(cards)
        content = {'cards': cards[:10], 'mode': mode, 'style': style}
    elif game in {'crossword', 'scramble'}:
        content = practice.puzzle(rows, game, seed)
        if content is None:
            return JsonResponse({'error': gettext('We need at least two different picture words that fit together. Try another category or add some shorter words.')}, status=400)
    else:
        return JsonResponse({'error': gettext('Choose a game.')}, status=400)
    return JsonResponse({'game': game, 'revision': revision, 'seed': seed, **content})


@login_required
@require_GET
def media(request, pk, contribution_id):
    dictionary = get_dictionary(request.user, pk)
    from . import public_browsing as public
    parts = public.contributions(dictionary) if dictionary.is_simple else Contribution.objects.all()
    part = get_object_or_404(parts.select_related('entry'), pk=contribution_id,
        entry__dictionary=dictionary, entry__archived=False, status='accepted', kind__in=['image', 'audio'])
    if not part.file_path or outdated_tts(part, part.entry, dictionary):
        raise Http404
    return private_media_response(request, part.file_path, part.mime_type, f'practice-{part.pk}')
