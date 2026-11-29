"""The page's view is separate from the signed-in person's dictionary role."""
from django import template
from django.urls import reverse
from django.utils.translation import gettext as _

from community_dictionary.models import Membership
from community_dictionary.permissions import dictionaries_for

register = template.Library()


def switch_url(request, dictionary, visitor):
    page = getattr(getattr(request, 'resolver_match', None), 'url_name', '')
    routes = {
        'public-dictionary': 'dictionary', 'dictionary': 'public-dictionary',
        'public-practice': 'practice', 'practice': 'public-practice',
        'public-entry': 'entry', 'public-word': 'word',
    }
    destination = routes.get(page, 'dictionary' if visitor else 'public-dictionary')
    args = [dictionary.pk]
    # Public entries are accepted and safe to open as a member. A member page
    # can contain private/pending work, so its visitor link returns to browsing.
    if page in {'public-entry', 'public-word'}:
        args.append(request.resolver_match.kwargs['entry_id'])
    url = reverse('community_dictionary:' + destination, args=args)
    if page in {'public-dictionary', 'dictionary', 'public-practice', 'practice'}:
        query = request.GET.copy()
        for key in list(query):
            if key not in {'view', 'q', 'category'}:
                del query[key]
        if query:
            url += '?' + query.urlencode()
    return url


@register.inclusion_tag('community_dictionary/dictionary_view.html', takes_context=True)
def dictionary_view(context):
    dictionary, request = context.get('dictionary'), context.get('request')
    if not dictionary or not request:
        return {}
    visitor = bool(context.get('public_browsing'))
    if visitor:
        return {'view_label': _('Visitor view'), 'visitor': True,
                'switch_url': switch_url(request, dictionary, True) if context.get('member_view') else '',
                'switch_label': _('Switch to member view')}
    # Use the same active-access boundary as member pages, rather than treating
    # a pending invitation, staff status or retained attribution as membership.
    if not request.user.is_authenticated or not dictionaries_for(request.user).filter(pk=dictionary.pk).exists():
        return {}
    if dictionary.owner_id == request.user.pk:
        role = _('Owner')
    else:
        membership_role = Membership.objects.filter(dictionary=dictionary, user=request.user,
            accepted=True, status='active').values_list('role', flat=True).first()
        role = {'member': _('Member'), 'editor': _('Editor'),
                'coordinator': _('Coordinator'), 'co_owner': _('Co-owner')}.get(membership_role, '')
    public_available = dictionary.public_browsing_enabled and not dictionary.hidden and not dictionary.archived
    return {'view_label': _('Member view'), 'role_label': role,
            'switch_url': switch_url(request, dictionary, False) if public_available else '',
            'switch_label': _('Switch to visitor view')}
