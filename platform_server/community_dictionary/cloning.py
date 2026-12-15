"""Owner-requested private snapshots; edits separate, content custody retained."""
from copy import deepcopy

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from .capture import locks
from .collections import COPY_FIELDS, controller
from .models import (Contribution, ContributionDependency, Dictionary, Entry,
                     ImageWordLink, LemmaImage, ReadingSequence, ReadingSequenceItem,
                     SentenceWord, VocabularyState)
from .permissions import get_dictionary, require_owner
from .public_browsing import contributions
from .services import Conflict, event, submit_once
from .storage import path_for
from .views import context


class CloneForm(forms.Form):
    name = forms.CharField(label=_("Name of the private copy"), max_length=160)
    confirm_copy = forms.BooleanField(label=_("I have permission to copy this accepted reading material."))


@transaction.atomic
def create(source, user, name):
    # Match withdrawal's global dictionary lock order before taking row locks.
    locks()
    source = get_dictionary(user, source.pk)
    require_owner(user, source)
    originals = list(contributions(source).exclude(kind='note').order_by('pk'))
    if not originals:
        raise Conflict('There is no accepted material to copy.')
    for part in originals:
        if part.file_path and not path_for(part.file_path).is_file():
            raise Conflict('An accepted media file is missing. No copy was created.')
    settings = {key: getattr(source, key) for key in (
        'language', 'explanation_language', 'text_direction', 'presentation_mode',
        'sentence_capture_enabled', 'photo_ai_enabled', 'tts_enabled', 'show_workflow_suggestions')}
    target = Dictionary.objects.create(owner=user, name=name, automatic_word_images=False,
                                       image_generation_enabled=False, **settings)
    from .learning import copy_level
    copy_level(source, target)
    entry_ids = {p.entry_id for p in originals}
    old_entries = list(source.entries.filter(pk__in=entry_ids, archived=False).order_by('pk'))
    copied_entries = Entry.objects.bulk_create([Entry(dictionary=target, created_by=user,
        entry_type=old.entry_type, created_at=old.created_at) for old in old_entries], batch_size=500)
    entries = dict(zip((old.pk for old in old_entries), copied_entries))
    copied_parts = Contribution.objects.bulk_create([Contribution(entry=entries[old.entry_id],
            author_id=old.author_id, controlled_by_id=controller(old), status='accepted',
            shared_from=old, created_at=old.created_at,
            **{key:getattr(old,key) for key in COPY_FIELDS}) for old in originals], batch_size=500)
    parts = dict(zip((old.pk for old in originals), copied_parts))
    for old in originals:
        new = parts[old.pk]
        metadata = deepcopy(old.provenance)
        for key in ('source_text_id', 'source_meaning_id', 'sentence_form'):
            if metadata.get(key) in parts:
                metadata[key] = parts[metadata[key]].pk
        if isinstance(metadata.get('form_basis'), dict):
            basis = metadata['form_basis']
            for key in ('sentence','sentence_meaning','word_text','word_meaning'):
                if basis.get(key) in parts:
                    basis[key] = parts[basis[key]].pk
            if basis.get('word_entry') in entries:
                basis['word_entry'] = entries[basis['word_entry']].pk
        metadata.update(cloned_from=old.pk)
        new.provenance = metadata
        # Form audio requires a local form parent; source dependency below still
        # retains the original clip's custody/withdrawal chain.
        if old.kind == 'audio' and old.shared_from_id in parts:
            new.shared_from = parts[old.shared_from_id]
    Contribution.objects.bulk_update(copied_parts, ['provenance','shared_from'], batch_size=500)
    dependencies = {(old.pk, parts[old.pk].pk) for old in originals}
    for source_id, derived_id in ContributionDependency.objects.filter(derived_id__in=parts).values_list('source_id','derived_id'):
        dependencies.add((parts[source_id].pk if source_id in parts else source_id, parts[derived_id].pk))
    ContributionDependency.objects.bulk_create([ContributionDependency(source_id=s,derived_id=d)
        for s,d in sorted(dependencies)], batch_size=500, ignore_conflicts=True)
    for old in old_entries:
        new = entries[old.pk]
        for field, pointer, counter in [('word','current_text','text_version'),
                ('meaning','current_meaning','meaning_version'),('category','current_category','category_version')]:
            original_id = getattr(old, pointer+'_id')
            copied = parts.get(original_id)
            if copied and copied.entry_id == new.pk and copied.kind == 'text' and copied.text_field == field:
                setattr(new,pointer,copied)
                setattr(new,field,getattr(copied,field))
                setattr(new,counter,getattr(old,counter))
        new.selected_image = parts.get(old.selected_image_id)
    Entry.objects.bulk_update(copied_entries,['current_text','current_meaning','current_category',
        'word','meaning','category','text_version','meaning_version','category_version','selected_image'],batch_size=500)
    SentenceWord.objects.bulk_create([SentenceWord(sentence_text=parts[link.sentence_text_id],
        word_entry=entries[link.word_entry_id],word_text=parts[link.word_text_id],surface=link.surface)
        for link in SentenceWord.objects.filter(sentence_text_id__in=parts,word_text_id__in=parts,word_entry_id__in=entries)],batch_size=500)
    image_links = []
    for link in ImageWordLink.objects.filter(image_id__in=parts,word_entry_id__in=entries):
        if link.sentence_text_id and link.sentence_text_id not in parts:
            continue
        image_links.append(ImageWordLink(image=parts[link.image_id],word_entry=entries[link.word_entry_id],
            sentence_text=parts.get(link.sentence_text_id),created_by=user))
    ImageWordLink.objects.bulk_create(image_links,batch_size=500)
    from .lemma_images import basis as lemma_basis, current as lemma_current
    for row in LemmaImage.objects.filter(entry_id__in=entries,status__in=['ready','none','removed']).select_related('entry__dictionary'):
        if not lemma_current(row):
            continue
        if row.image_id and row.image_id not in parts:
            continue
        LemmaImage.objects.create(entry=entries[row.entry_id],image=parts.get(row.image_id),
            status=row.status,suitability=row.suitability,requested_by=user,snapshot=lemma_basis(entries[row.entry_id]))
    for sequence in source.reading_sequences.all():
        items = list(sequence.items.filter(entry_id__in=entries).order_by('position','pk'))
        if items:
            copied = ReadingSequence.objects.create(dictionary=target,label=sequence.label,created_by=user)
            ReadingSequenceItem.objects.bulk_create([ReadingSequenceItem(sequence=copied,
                entry=entries[item.entry_id],position=n) for n,item in enumerate(items,1)])
    if source.image_style_id in parts:
        target.image_style = parts[source.image_style_id]
        target.save(update_fields=['image_style'])
    # Preserve only currently valid vocabulary acceptance, recomputing digests
    # using the copied identities. No tasks, receipts or AI authorisations copy.
    from .port_vocabulary import current_state, sentence_snapshot
    for state in VocabularyState.objects.filter(sentence_id__in=entries):
        if current_state(state.sentence,state):
            words = []
            for word in state.words:
                if word['entry'] not in entries or word['text'] not in parts or (word['meaning'] and word['meaning'] not in parts):
                    break
                words.append({**word,'entry':entries[word['entry']].pk,'text':parts[word['text']].pk,
                              'meaning':parts[word['meaning']].pk if word['meaning'] else None})
            else:
                sentence = entries[state.sentence_id]
                VocabularyState.objects.create(sentence=sentence,snapshot=sentence_snapshot(sentence),
                    words=words,recipe=state.recipe,accepted_by=user)
    event(source,user,'private_clone',detail=f'Private copy {target.pk}; {len(entries)} entries')
    event(target,user,'cloned_from',detail=f'Accepted content copied from dictionary {source.pk}; no AI requests')
    return target


@login_required
def clone_view(request, pk):
    source = get_dictionary(request.user,pk)
    require_owner(request.user,source)
    form = CloneForm(request.POST or None,initial={'name':source.name[:144]+' — private copy'})
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                locks()
                current = get_dictionary(request.user,pk)
                require_owner(request.user,current)
                def make(_paths):
                    target = create(current,request.user,form.cleaned_data['name'])
                    return reverse('community_dictionary:dictionary',args=[target.pk])
                result = submit_once(request,current,'private-clone',make)
            return redirect(result)
        except Conflict as exc:
            form.add_error(None,str(exc))
    return render(request,'community_dictionary/clone.html',context(request,source,form=form,
        submission_id=request.POST.get('submission_id') or context(request)['submission_id']))
