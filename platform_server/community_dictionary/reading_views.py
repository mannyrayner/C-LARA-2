"""Editor-only ordering controls; readers use the existing entry routes."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext, gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import reading
from .models import ReadingSequence, ReadingSequenceItem
from .permissions import get_dictionary, require_editor
from .services import Conflict
from .views import context, fail


class SentenceChoice(forms.ModelChoiceField):
    def label_from_instance(self, entry):
        return (entry.public_category + ' · ' if entry.public_category else '') + entry.public_word


class SequenceForm(forms.Form):
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    label = forms.CharField(max_length=160, required=False, label=_('Sequence label'),
        help_text=_('Optional. Shown on each sentence and in Start reading. Without a label, the chooser shows the opening sentence.'))
    entries = forms.ModelMultipleChoiceField(queryset=None, label=_('Sentences'))

    def __init__(self, *args, dictionary, sequence=None, **kwargs):
        self.dictionary, self.sequence = dictionary, sequence
        super().__init__(*args, **kwargs)
        available = reading.sentences(dictionary)
        if sequence:
            available = available.filter(Q(reading_item__isnull=True) | Q(reading_item__sequence=sequence))
        else:
            available = available.filter(reading_item__isnull=True)
        self.fields['entries'].queryset = available.order_by('public_category', 'created_at', 'pk')
        if not self.is_bound:
            self.initial.update(revision=dictionary.reading_revision,
                label=sequence.label if sequence else '',
                entries=list(sequence.items.values_list('entry_id', flat=True)) if sequence else [])

    def clean_entries(self):
        available = {str(e.pk): e for e in self.cleaned_data['entries']}
        submitted = self.data.getlist('entries') if hasattr(self.data, 'getlist') else self.data.get('entries', [])
        if len(submitted) != len(set(submitted)):
            raise forms.ValidationError(_('Choose each sentence once.'))
        return [available[str(pk)] for pk in submitted]

    def choices_in_order(self):
        selected = [str(pk) for pk in (self['entries'].value() or [])]
        available = list(self.fields['entries'].queryset)
        positions = {pk: i for i, pk in enumerate(selected)}
        available.sort(key=lambda e: positions.get(str(e.pk), len(positions)))
        return [{'id': e.pk, 'word': e.public_word, 'category': e.public_category,
                 'checked': str(e.pk) in positions} for e in available]


class PlacementForm(forms.Form):
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    placement = forms.ChoiceField(label=_('Place this sentence'), choices=[
        ('after', _('After another sentence')), ('before', _('Before another sentence')),
        ('remove', _('Outside any reading sequence'))])
    relative_to = SentenceChoice(queryset=None, required=False, label=_('Other sentence'))

    def __init__(self, *args, dictionary, entry, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['relative_to'].queryset = reading.sentences(dictionary).exclude(pk=entry.pk).order_by(
            'public_category', 'created_at', 'pk')
        self.initial['revision'] = dictionary.reading_revision

    def clean(self):
        data = super().clean()
        if data.get('placement') != 'remove' and not data.get('relative_to'):
            self.add_error('relative_to', _('Choose another sentence.'))
        return data


def _dictionary(request, pk):
    dictionary = get_dictionary(request.user, pk)
    require_editor(request.user, dictionary)
    return dictionary


@login_required
@never_cache
@require_http_methods(['GET'])
def overview(request, pk):
    dictionary = _dictionary(request, pk)
    visible = {p['id']: p for p in reading.paths(dictionary, include_short=True)}
    sequences = []
    for sequence in dictionary.reading_sequences.all():
        path = visible.get(sequence.pk)
        sequences.append({'id': sequence.pk, 'title': sequence.label or (
            path['title'] if path else gettext('Untitled sequence')),
            'count': len(path['entries']) if path else 0})
    return render(request, 'community_dictionary/reading_sequences.html',
        context(request, dictionary, sequences=sequences))


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def edit(request, pk, sequence_id=None):
    dictionary = _dictionary(request, pk)
    sequence = get_object_or_404(ReadingSequence, pk=sequence_id, dictionary=dictionary) if sequence_id else None
    form = SequenceForm(request.POST if request.method == 'POST' else None,
        dictionary=dictionary, sequence=sequence)
    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        if action not in {'save', 'dissolve'} or (action == 'dissolve' and not sequence):
            return fail(request, gettext('Choose a reading-order action.'))
        if action == 'dissolve':
            revision = forms.IntegerField(min_value=0)
            try:
                reading.dissolve_sequence(dictionary, request.user,
                    revision.clean(request.POST.get('revision')), sequence.pk)
            except forms.ValidationError:
                return fail(request, gettext('Reload this page before saving.'))
            except Conflict as exc:
                return fail(request, exc, 409)
            messages.success(request, gettext('Reading sequence removed. Its sentences are unchanged.'))
            return redirect('community_dictionary:reading-sequences', pk=pk)
        if form.is_valid():
            try:
                sequence = reading.save_sequence(dictionary, request.user,
                    form.cleaned_data['revision'], form.cleaned_data['label'],
                    form.cleaned_data['entries'], sequence.pk if sequence else None)
            except Conflict as exc:
                return fail(request, exc, 409)
            messages.success(request, gettext('Reading order saved. Start reading appears when at least two sentences are available.'))
            return redirect('community_dictionary:reading-sequence-edit', pk=pk, sequence_id=sequence.pk)
    choices = form.choices_in_order()
    available_ids = {c['id'] for c in choices}
    unavailable = sequence.items.exclude(entry_id__in=available_ids).count() if sequence else 0
    return render(request, 'community_dictionary/reading_sequence_edit.html', context(
        request, dictionary, sequence=sequence, form=form, sentence_choices=choices,
        unavailable_count=unavailable), status=400 if form.errors else 200)


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def place(request, pk, entry_id):
    dictionary = _dictionary(request, pk)
    entry = get_object_or_404(reading.sentences(dictionary), pk=entry_id)
    form = PlacementForm(request.POST if request.method == 'POST' else None,
        dictionary=dictionary, entry=entry)
    if request.method == 'POST' and form.is_valid():
        try:
            reading.move_sentence(dictionary, request.user, form.cleaned_data['revision'],
                entry, form.cleaned_data['placement'], form.cleaned_data.get('relative_to'))
        except Conflict as exc:
            return fail(request, exc, 409)
        messages.success(request, gettext('Reading order saved.'))
        return redirect('community_dictionary:entry', pk=pk, entry_id=entry.pk)
    current = ReadingSequenceItem.objects.filter(entry=entry, sequence__dictionary=dictionary).select_related('sequence').first()
    return render(request, 'community_dictionary/reading_place.html', context(
        request, dictionary, entry=entry, form=form, sequence=current.sequence if current else None,
        reading_navigation=reading.navigation(dictionary, entry)), status=400 if form.errors else 200)
