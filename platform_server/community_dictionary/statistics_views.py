"""Owner-controlled resource information; platform accounting is staff-only."""
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from . import cost_records, overheads, public_browsing, resource_statistics
from .models import Dictionary
from .permissions import get_dictionary, is_owner, require_owner
from .public_views import context as public_context, visitor_page
from .services import event
from .views import context


class VisibilityForm(forms.Form):
    previous = forms.ChoiceField(choices=[('private', 'Private'), ('shared', 'Shared')], widget=forms.HiddenInput)
    statistics_public = forms.BooleanField(required=False,
        label=gettext_lazy('Share resource information with people who can view this dictionary'),
        help_text=gettext_lazy('Owners and co-owners can always see it. Sharing shows dates and estimated costs to members and, if public browsing is enabled, visitors. It does not change access to the dictionary.'))


class OverheadForm(forms.Form):
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    month = forms.RegexField(r'^20\d\d-(0[1-9]|1[0-2])$', label=gettext_lazy('Month (YYYY-MM)'))
    pro_usd = forms.DecimalField(min_value=0, max_value=1000000, decimal_places=6,
        label=gettext_lazy('C-LARA Pro subscription, USD per month (including tax)'))
    aws_aud = forms.DecimalField(min_value=0, max_value=1000000, decimal_places=6,
        label=gettext_lazy('C-LARA AWS servers, AUD per month (estimate)'))
    usd_per_aud = forms.DecimalField(min_value=Decimal('0.000001'), max_value=1000000, decimal_places=6,
        label=gettext_lazy('USD per AUD'))
    rate_date = forms.DateField(label=gettext_lazy('Exchange-rate date'), widget=forms.DateInput(attrs={'type': 'date'}))
    rate_source = forms.CharField(max_length=300, label=gettext_lazy('Exchange-rate source'))


class ReconciliationForm(forms.Form):
    previous = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    mode = forms.ChoiceField(label=gettext_lazy('Historical cost status'), choices=[
        ('unavailable', gettext_lazy('Cost not available')),
        ('estimate', gettext_lazy('Reconstructed historical estimate'))])
    value = forms.DecimalField(required=False, min_value=0, max_value=1000000,
        decimal_places=6, label=gettext_lazy('Historical API estimate (USD)'))
    through = forms.DateTimeField(label=gettext_lazy('Requests started through (UTC)'),
        help_text=gettext_lazy('Use an ISO date and time with +00:00. The estimate replaces recorded costs for this covered period; later requests are added once.'))
    source = forms.CharField(max_length=160, label=gettext_lazy('Source and limitations'),
        widget=forms.Textarea(attrs={'rows': 3}),
        help_text=gettext_lazy('Shown to the same viewers as resource information. Do not enter private account details.'))


@login_required
@require_http_methods(['GET', 'POST'])
def reconcile_costs(request, pk):
    if not request.user.is_active or not request.user.is_staff:
        raise Http404
    dictionary = get_dictionary(request.user, pk)
    current = cost_records.reconciliation(dictionary)
    initial = {'previous': current['id'] if current else 0, 'mode': 'unavailable',
        'through': timezone.now().isoformat()}
    if current:
        initial.update(current)
        initial.update(previous=current['id'], value=current.get('amount'))
    form = ReconciliationForm(request.POST if request.method == 'POST' else None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        try:
            cost_records.reconcile(dictionary, request.user, previous=data['previous'], mode=data['mode'],
                value=data['value'], through=data['through'], source=data['source'])
        except (ValueError, cost_records.Conflict) as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, _('Historical cost reconciliation saved.'))
            return redirect('community_dictionary:resource-information', pk=pk)
    return render(request, 'community_dictionary/resource_reconciliation.html', {
        'dictionary': dictionary, 'form': form, 'current': current},
        status=400 if request.method == 'POST' else 200)


@login_required
@require_safe
def information(request, pk):
    dictionary = get_dictionary(request.user, pk)
    owner = is_owner(request.user, dictionary)
    if not owner and not dictionary.statistics_public:
        raise Http404
    return render(request, 'community_dictionary/resource_information.html', context(
        request, dictionary, information=resource_statistics.information(dictionary),
        visibility_form=VisibilityForm(initial={'previous': 'shared' if dictionary.statistics_public else 'private',
            'statistics_public': dictionary.statistics_public}) if owner else None))


@visitor_page
def public_information(request, pk):
    dictionary = get_object_or_404(public_browsing.dictionaries(), pk=pk, statistics_public=True)
    return render(request, 'community_dictionary/resource_information.html', public_context(
        request, dictionary, information=resource_statistics.information(dictionary)))


@login_required
@require_POST
def visibility(request, pk):
    form = VisibilityForm(request.POST)
    if not form.is_valid():
        raise Http404
    with transaction.atomic():
        dictionary = get_dictionary(request.user, pk)
        dictionary = Dictionary.objects.select_for_update().get(pk=dictionary.pk)
        require_owner(request.user, dictionary)
        previous = 'shared' if dictionary.statistics_public else 'private'
        if previous != form.cleaned_data['previous']:
            return render(request, 'community_dictionary/error.html', {
                'message': _('Resource information visibility changed. Reload before saving.')}, status=409)
        selected = form.cleaned_data['statistics_public']
        if selected != dictionary.statistics_public:
            dictionary.statistics_public = selected
            dictionary.save(update_fields=['statistics_public'])
            event(dictionary, request.user, 'statistics_visibility', detail='shared' if selected else 'owners_only')
    messages.success(request, _('Resource information visibility saved.'))
    return redirect('community_dictionary:resource-information', pk=pk)


@login_required
@require_http_methods(['GET', 'POST'])
def manage_overheads(request):
    if not request.user.is_active or not request.user.is_staff:
        raise Http404
    try:
        schedule = overheads.load()
    except overheads.Unavailable as exc:
        return render(request, 'community_dictionary/error.html', {'message': str(exc)}, status=503)
    month = request.GET.get('month', timezone.localdate().strftime('%Y-%m'))
    initial = {'month': month, 'revision': schedule['revision'], **schedule['months'].get(month, {})}
    form = OverheadForm(request.POST if request.method == 'POST' else None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        row = {key: str(data[key]) for key in ('pro_usd', 'aws_aud', 'usd_per_aud', 'rate_date', 'rate_source')}
        try:
            overheads.save_month(data['month'], row, revision=data['revision'], actor=request.user.pk)
        except (overheads.Unavailable, overheads.Conflict) as exc:
            form.add_error(None, str(exc))
        except OSError:
            form.add_error(None, _('The schedule could not be saved. Reload to check its recorded state before retrying.'))
        else:
            messages.success(request, _('Monthly overhead estimate saved.'))
            return redirect('community_dictionary:resource-overheads')
    rows = [{'month': key, **value, 'pool': overheads.pool(value)}
            for key, value in sorted(schedule['months'].items(), reverse=True)]
    return render(request, 'community_dictionary/resource_overheads.html', {
        'form': form, 'overhead_rows': rows, 'schedule_revision': schedule['revision']},
        status=400 if request.method == 'POST' else 200)
