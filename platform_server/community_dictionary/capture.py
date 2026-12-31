"""Picture capture lifecycle. Never hold a database transaction across a provider call."""
from datetime import timedelta
from decimal import Decimal
import hashlib
import logging
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404
from django.utils import timezone
from projects.billing import (apply_credit_delta, credits_enabled, has_minimum_balance_for_compile,
    estimate_openai_token_cost_usd)
from projects.models import AIUsageCharge, CreditLedgerEntry
from . import capture_ai, photo_ai, tts, word_audio
from .models import (PictureCapture, CaptureSpeech, Contribution, ContributionDependency,
    Dictionary, Entry, ImageWordLink, SentenceWord, Participation, LanguageCheck, AttentionReport)
from .permissions import get_dictionary, is_editor
from .services import Conflict, event, accept
from .storage import path_for, write_upload, delete_file
from .text import FIELDS
from .capture_vocabulary import MAX_EDITED_WORDS

log=logging.getLogger(__name__)

def locks():
    list(Dictionary.objects.select_for_update().order_by('pk').values_list('pk',flat=True))

def fetch(pk,lock=False):
    qs=PictureCapture.objects.select_for_update(of=('self',)) if lock else PictureCapture.objects
    return qs.select_related('dictionary','user','source_image__entry').get(pk=pk)

def image_statuses(user, dictionary):
    return ('accepted', 'pending') if is_editor(user, dictionary) else ('accepted',)


def available_images(user, dictionary):
    return Contribution.objects.filter(entry__dictionary=dictionary, entry__archived=False,
        kind='image', status__in=image_statuses(user, dictionary)).exclude(file_path='')


def allowed(study, *, payment=False):
    if study.input_mode == 'practice':
        from .picture_practice import permitted
        return permitted(study, payment=payment)
    dictionary=get_dictionary(study.user,study.dictionary_id)
    revision=Participation.objects.filter(user=study.user,dictionary=dictionary).values_list('revision',flat=True).first() or 0
    if (not dictionary.sentence_capture_enabled or not dictionary.tts_enabled or
        dictionary.capture_revision!=study.revision or dictionary.membership_revision!=study.membership_revision or
        revision!=study.participation_revision or dictionary.language!=study.language or
        (dictionary.explanation_language or 'English')!=study.explanation_language or
        study.status=='discarded' or study.expires_at<=timezone.now()):
        raise Conflict('The capture settings or your participation changed. Start again from the dictionary.')
    word_audio.validate(dictionary, study.usage.get('word_audio_policy', {}))
    if study.input_mode == 'guided' and study.result.get('guided', {}).get('words'):
        from .guided_words import permitted
        permitted(study, payment=payment)
    permitted_images=image_statuses(study.user,dictionary)
    if study.source_image_id and not Contribution.objects.filter(pk=study.source_image_id,
            entry__dictionary=dictionary,entry__archived=False,status__in=permitted_images,kind='image').exclude(file_path='').exists():
        raise Conflict('The original picture is unavailable or you no longer have permission to describe it.')
    if study.status!='saved':
        for source in study.sources.select_related('entry'):
            permitted_pending=(source.pk==study.source_image_id and source.kind=='image' and
                source.status=='pending' and 'pending' in permitted_images)
            if (source.entry.dictionary_id!=dictionary.pk or (source.status!='accepted' and not permitted_pending) or source.entry.archived or
                (source.text_field and getattr(source.entry,FIELDS[source.text_field][0]+'_id')!=source.pk)):
                raise Conflict('Some source material changed. Please prepare a fresh suggestion.')
    if study.input_mode == 'refresh':
        from .refresh import validate
        validate(study, payment=payment)
    if study.input_mode == 'improve':
        from .improve import validate
        validate(study, payment=payment)
    if payment:
        if study.input_mode != 'improve' and study.usage.get('word_audio_policy', {}).get('method') == 'google_gemini':
            tts.require_google_credit(study.user)
        if not has_minimum_balance_for_compile(study.user):
            raise Conflict('Your balance is too low to continue generating audio.')
        key,personal=photo_ai.api_credentials(study.user)
        if personal!=study.personal_key:
            raise Conflict('Your API payment settings changed. Start a fresh capture.')
        if study.input_mode == 'guided':
            from .guided import consent_values
            expected = consent_values(study.user, dictionary)
            if study.result['guided'].get('words'):
                expected = {**expected, 'words_version': 'guided-words-1'}
            if study.result['guided']['consent'] != expected:
                raise Conflict('The AI prices, payment or dictionary settings changed. Renew the picture workflow in Settings and start a new attempt.')
        return key

def charge_request_type(study, suffix):
    value = f'capture:{study.pk}:{suffix}'
    if len(value) > AIUsageCharge._meta.get_field('request_type').max_length:
        # Keep the capture UUID and a stable stage identifier. PostgreSQL
        # enforces this field's limit; SQLite silently accepts longer values.
        value = f'capture:{study.pk}:{hashlib.sha256(suffix.encode()).hexdigest()[:16]}'
    return value


def charge(study, operation, cost, model, suffix, provider='openai'):
    if (study.personal_key and provider == 'openai') or cost is None:
        return
    cost=Decimal(cost).quantize(Decimal('.000001'))
    request_type = charge_request_type(study, suffix)
    ledger=None
    if cost and credits_enabled():
        ledger=apply_credit_delta(user=study.user,amount_usd=-cost,entry_type=CreditLedgerEntry.ENTRY_USAGE,
            description='Community picture description: '+operation,
            metadata={'provider':provider,'model':model,'operation':operation,'request_type':request_type,'cost_usd':str(cost)})
    AIUsageCharge.objects.create(user=study.user,provider=provider,model=model,
        operation='community_capture',request_type=request_type,cost_usd=cost,
        status=AIUsageCharge.STATUS_CHARGED if ledger else AIUsageCharge.STATUS_SKIPPED,ledger_entry=ledger,
        notes=('Google synthesis usage/estimate before allowances and tax; provider invoice is authoritative.' if provider=='google' else
               'Returned token usage, or estimated TTS duration/input cost; provider invoice is authoritative.'))

def account(study_id, stage, response, *, transcription=False, ticket=None):
    with transaction.atomic():
        study=fetch(study_id,True)
        if stage in study.usage:
            return
        usage=getattr(response,'usage',None)
        counts={k:max(0,int(getattr(usage,k,0) or 0)) for k in ['input_tokens','output_tokens']} if usage else {}
        cost=capture_ai.transcription_cost(response) if transcription else (
            estimate_openai_token_cost_usd(study.model,counts['input_tokens'],counts['output_tokens']) if counts else None)
        study.usage={**study.usage,stage:{'cost_usd':str(cost) if cost is not None else None, 'tokens':counts}}
        study.save(update_fields=['usage'])
        if ticket is not None:
            from . import practice_fund
            practice_fund.metered(ticket, usage)
        else:
            charge(study,stage,cost,capture_ai.ASR_MODEL if transcription else study.model,stage)

def prepare(study_id):
    with transaction.atomic():
        locks(); study=fetch(study_id,True)
        if study.input_mode in {'refresh', 'improve', 'practice'}:
            return  # Fixed sentences use the vocabulary-only processor.
        if study.status != ('approved' if study.input_mode in {'writing', 'guided'} else 'waiting'):
            return
        key=allowed(study,payment=True)
        study.status='processing'; study.save(update_fields=['status'])
    try:
        description=(study.result['writing']['approved_text'] if study.input_mode=='writing' else study.description)
        if study.input_mode=='voice':
            response=capture_ai.transcribe(path_for(study.recording_path),tts.language_code(study.input_language),key)
            account(study.pk,'transcription',response,transcription=True)
            description=getattr(response,'text','').strip()
            if not 0<len(description)<=1000:
                raise ValueError('description_length')
        current=fetch(study.pk); allowed(current,payment=True)
        from .learning import level
        generation_level = study.result['guided']['level'] if study.input_mode == 'guided' else level(study.dictionary)
        words=[]
        for source in current.sources.filter(text_field='word').select_related('entry'):
            words.append({'id':source.entry_id,'lemma':source.word,'meaning':source.entry.meaning})
        response=capture_ai.interpret(path_for(study.file_path).read_bytes(),{
            'target_language':study.language,'explanation_language':study.explanation_language,
            'generation_level': generation_level,
            'input_language':study.input_language,'input_mode':(
                'approved-writing' if study.input_mode == 'guided' and study.result['guided'].get('words') and
                study.input_language == study.language else
                {'writing':'approved-writing', 'guided':'approved-picture'}.get(study.input_mode, study.input_mode)),
            'description':description,'vocabulary':words},model=study.model,api_key=key)
        account(study.pk,'interpretation',response)
        result=capture_ai.parse(response)
        result['recipe']=capture_ai.VERSION
        if study.input_mode == 'writing':
            if result['outcome'] != 'ready' or result['sentence'] != description:
                raise ValueError('approved_writing_changed')
            result['writing'] = study.result['writing']
        if study.input_mode == 'guided':
            field = 'sentence' if study.result['guided'].get('words') and study.input_language == study.language else 'translation'
            if result['outcome'] != 'ready' or result[field] != description:
                raise ValueError('approved_picture_meaning_changed')
            result['guided'] = study.result['guided']
        # A model-supplied ID is only a candidate, not an authorization or edit.
        eligible={row['id']:row for row in words}
        for word in result['words']:
            old=eligible.get(word['existing_id'])
            if word['existing_id'] and (not old or old['lemma']!=word['lemma'] or old['meaning']!=word['meaning']):
                word['existing_id']=0
        with transaction.atomic():
            locks(); current=fetch(study.pk,True); allowed(current)
            current.result=result
            if current.input_mode != 'writing': current.description=description
            current.status=result['outcome']; current.save(update_fields=['result','description','status'])
            if current.input_mode=='voice':
                CaptureSpeech.objects.create(capture=current,kind='feedback',text=result['feedback'],language=current.input_language)
        # Speech is separately claimed; failure leaves the written preview usable.
    except Exception as exc:
        log.warning('Picture capture %s failed (%s)',study_id,type(exc).__name__)
        PictureCapture.objects.filter(pk=study_id,status='processing').update(status='failed')

def component(entry,user,field,value,provenance,sources=()):
    part=Contribution.objects.create(entry=entry,author=user,controlled_by=user,kind='text',text_field=field,
        status='accepted',provenance=provenance,**{field:value})
    pointer,counter=FIELDS[field]
    setattr(entry,field,value); setattr(entry,pointer,part); setattr(entry,counter,1)
    entry.save()
    ContributionDependency.objects.bulk_create([ContributionDependency(source=s,derived=part) for s in sources])
    return part

def plan_speech(study,entry):
    from .lexicon import recordings
    if recordings(entry,study.dictionary):
        return
    CaptureSpeech.objects.create(capture=study,kind='entry',entry=entry,text=entry.word,
        meaning=entry.meaning,language=study.language,text_id=entry.current_text_id,meaning_id=entry.current_meaning_id)

def publish(study_id, user, *, vocabulary=None):
    paths=[]
    try:
        with transaction.atomic():
            locks(); study=fetch(study_id,True)
            if study.input_mode in {'refresh', 'improve', 'practice'}:
                raise Conflict('Use the sentence update workflow for this attempt.')
            if study.user_id!=user.pk: raise Http404
            allowed(study)
            if study.status=='saved': return study.saved_entry
            if study.status!='ready': raise Conflict('Prepare and confirm the suggested meaning first.')
            data=dict(study.result)
            if study.input_mode == 'writing' and data.get('sentence') != data.get('writing',{}).get('approved_text'):
                raise Conflict('The final sentence must match the version you approved.')
            if study.input_mode == 'guided':
                field = 'sentence' if data.get('guided', {}).get('words') and study.input_language == study.language else 'translation'
                if not data.get('guided', {}).get('approved_description') or data.get(field) != data['guided']['approved_description']:
                    raise Conflict('The final meaning must match the description you approved.')
            if vocabulary is not None:
                # Revalidate under the same lock as publication. No IDs supplied by
                # the browser are trusted; matching below is by local lemma/sense.
                if not vocabulary.is_valid():
                    raise Conflict('Please correct the vocabulary suggestions first.')
                data['suggested_words']=data['words']
                data['words']=vocabulary.words()
                if [(w['lemma'],w['meaning'],w['surface'],w.get('form_meaning','')) for w in data['words']] != [
                        (w['lemma'],w['meaning'],w['surface'],w.get('form_meaning','')) for w in data['suggested_words']]:
                    data['vocabulary_edited_by']=user.pk
                study.result=data
            # Confirmation is also the editor's approval of this pending source.
            # Both changes commit together; provider calls/preview never approve it.
            if study.source_image_id and study.source_image.status=='pending':
                accept(study.source_image,user)
            entry=Entry.objects.create(dictionary=study.dictionary,created_by=user,entry_type='sentence')
            provenance={'origin':'picture-description','model':study.model,'recipe':data.get('recipe','picture-description-v1'),
                'capture_id':str(study.pk),'meaning_confirmed_by':user.pk,'language':study.language,
                'explanation_language':study.explanation_language,'source_image_id':study.source_image_id,
                'input_mode':study.input_mode,'input_language':study.input_language,'description':study.description,
                'suggested_words':data.get('suggested_words',data['words']),
                'confirmed_words':data['words'],'vocabulary_reviewed_by':user.pk}
            if study.input_mode == 'writing':
                # The private attempt retains the learner's original and feedback.
                # Neither belongs in shared contributions, history or exports.
                provenance.pop('description', None)
                provenance.pop('vocabulary_reviewed_by', None)
                provenance.update(writing_practice=True, writing_recipe=data['writing']['version'],
                    approved_text_by=user.pk, vocabulary_generated_automatically=True)
            if study.input_mode == 'guided':
                provenance.pop('vocabulary_reviewed_by', None)
                provenance.update(guided_picture=True, guided_recipe=data['guided']['version'],
                    generation_level=data['guided']['level'], vocabulary_generated_automatically=True,
                    target_language_generated_automatically=True)
                if data['guided'].get('words'):
                    provenance.update(started_with_words=True, authoritative_language=study.input_language,
                        target_language_generated_automatically=study.input_language != study.language)
            source=study.source_image
            image_provenance = source.provenance if source else {'origin': 'human'}
            if study.input_mode == 'guided' and data['guided'].get('words'):
                from .guided_words import image_provenance as generated_provenance
                image_provenance = generated_provenance(study)
            image=Contribution.objects.create(entry=entry,kind='image',status='accepted',
                author=source.author if source else user,controlled_by=(source.controlled_by or source.author) if source else user,
                shared_from=source,provenance=image_provenance,
                **write_upload((path_for(study.file_path).read_bytes(),'image/jpeg','.jpg'),study.dictionary_id,paths))
            entry.selected_image=image; entry.save(update_fields=['selected_image'])
            sentence=component(entry,user,'word',data['sentence'],provenance,[image])
            component(entry,user,'meaning',data['translation'],provenance,[sentence])
            from .capture_vocabulary import publish_words
            for target in publish_words(sentence,data['words'],user,provenance,[image]):
                plan_speech(study,target)
            plan_speech(study,entry)
            from .sentence_forms import capture_speech
            capture_speech(study, entry)
            transaction.on_commit(lambda:queue_audio(str(study.pk)))
            study.status='saved'; study.saved_entry=entry; study.save(update_fields=['status','saved_entry','result'])
            event(study.dictionary,user,'capture_confirmed',entry,'Contributor confirmed meaning; language not expert checked')
            return entry
    except Exception:
        for path in paths: delete_file(path)
        raise

def speech_allowed(clip, *, payment=False):
    key=allowed(clip.capture,payment=payment)
    if clip.capture.input_mode == 'practice':
        from .practice_recognition import KINDS, clip_spec
        if not clip.capture.dictionary.tts_enabled or not tts.language_code(clip.language):
            raise Conflict('Saved audio is unavailable for this language.')
        info = clip.capture.result.get('practice', {})
        if clip.kind in KINDS.values():
            spec = clip_spec(info, clip.kind, clip.text_id)
            if (not spec or clip.entry_id or clip.meaning_id or clip.contribution_id or
                    clip.capture.status not in {'transcript', 'waiting', 'processing', 'feedback'} or
                    info.get('mode') != 'voice' or clip.language != clip.capture.language or
                    clip.text != spec['text'] or clip.meaning != spec['meaning']):
                raise Conflict('Open the current recognition suggestion before listening.')
        elif (clip.kind != 'feedback' or clip.entry_id or clip.capture.status != 'feedback' or
                clip.text != info.get('feedback', {}).get('text')):
            raise Conflict('Open the current practice feedback before listening.')
    if clip.kind == 'form':
        from .sentence_forms import current
        part = Contribution.objects.filter(pk=clip.text_id, entry_id=clip.entry_id, kind='form').select_related('entry__dictionary').first()
        if not part or not current(part) or part.word != clip.text or part.meaning != clip.meaning:
            raise Conflict('This sentence form changed. Use its current version.')
        return key
    if clip.entry_id:
        entry=Entry.objects.get(pk=clip.entry_id)
        if (entry.archived or entry.dictionary_id!=clip.capture.dictionary_id or
            entry.current_text_id!=clip.text_id or entry.current_meaning_id!=clip.meaning_id or entry.word!=clip.text):
            raise Conflict('The words changed; generate audio from the updated entry.')
    return key

def available_audio(clip):
    if clip.kind == 'form':
        from .sentence_forms import audio
        part = Contribution.objects.filter(pk=clip.text_id, entry_id=clip.entry_id).select_related('entry__dictionary').first()
        return audio(part) if part else None
    if clip.entry_id:
        from .lexicon import recordings
        available = recordings(clip.entry, clip.capture.dictionary)
        return available[0] if available else None
    return None


def failed_audio(study):
    failed, seen = [], set()
    for clip in study.speech.filter(status='failed').order_by('-pk'):
        key = (clip.kind, clip.text_id)
        if key not in seen and not available_audio(clip):
            clip.failure_reason = tts.failure_message(clip.report)
            failed.append(clip); seen.add(key)
    return failed


def reuse_form_audio(clip_id):
    paths = []
    try:
        with transaction.atomic():
            locks()
            clip = CaptureSpeech.objects.select_for_update().select_related('capture__dictionary','capture__user').get(pk=clip_id)
            if clip.status != 'waiting' or clip.kind != 'form':
                return False
            speech_allowed(clip)  # Local reuse has no API cost or payment requirement.
            from .sentence_forms import reuse_audio
            part = Contribution.objects.select_related('entry__dictionary').get(pk=clip.text_id)
            reused = reuse_audio(part, clip.capture.usage.get('word_audio_policy', {}).get('voice',clip.capture.voice), paths)
            if not reused:
                return False
            clip.contribution, clip.status = reused, 'ready'
            clip.report = {'reused_audio':reused.pk}
            clip.save(update_fields=['contribution','status','report'])
            return True
    except Exception:
        for path in paths:
            delete_file(path)
        raise


def speak(clip_id):
    if reuse_form_audio(clip_id):
        return
    with transaction.atomic():
        locks()
        clip=CaptureSpeech.objects.select_for_update().select_related('capture__dictionary','capture__user').get(pk=clip_id)
        if clip.status!='waiting': return
        key=speech_allowed(clip,payment=True)
        if clip.entry_id and available_audio(clip):
            clip.status='ready'; clip.save(update_fields=['status']); return
        ticket = None
        if clip.capture.input_mode == 'practice':
            from . import practice_fund
            ticket = practice_fund.reserve(clip.capture, 'speech', clip.pk)
        clip.status='running'; clip.save(update_fields=['status'])
        if clip.capture.input_mode == 'refresh':
            clip.report = {'refresh_started_at': timezone.now().isoformat()}
            clip.save(update_fields=['report'])
    report={}; prepared=None
    def check():
        fresh=CaptureSpeech.objects.select_related('capture__dictionary','capture__user').get(pk=clip_id)
        if fresh.status!='running': raise Conflict('This audio attempt was cancelled.')
        speech_allowed(fresh,payment=True)
    try:
        options = dict(language=tts.language_code(clip.language),model=tts.MODEL,
            voice=clip.capture.voice,api_key=key,meaning=clip.meaning,
            meaning_language=clip.capture.result.get('practice', {}).get('feedback_language', clip.capture.explanation_language),
            report=report,before_request=check,
            speech_kind='sentence' if clip.kind in {'feedback', 'help_phrase'} or (clip.entry_id and clip.kind != 'form' and clip.entry.entry_type=='sentence') else 'entry')
        if clip.capture.input_mode == 'practice':
            # Private practice consent and estimates cover OpenAI speech. The
            # dictionary's Google word policy applies to published vocabulary.
            prepared,_ = tts.synthesize(clip.text, **options)
        else:
            prepared,_ = word_audio.synthesize(clip.text, dictionary=clip.capture.dictionary,
                expected=clip.capture.usage.get('word_audio_policy', {}), **options)
    except Exception as exc:
        code=tts.record_failure(report,exc)
        log.warning('Capture speech %s failed (%s; stage=%s; reason=%s)',
            clip_id,type(exc).__name__,report.get('stage','setup'),code)
    paths=[]
    try:
        with transaction.atomic():
            locks()
            current=CaptureSpeech.objects.select_for_update().select_related('capture__dictionary','capture__user').get(pk=clip_id)
            if not current.report or (current.capture.input_mode == 'refresh' and not current.report.get('accounted')):
                if ticket is not None:
                    practice_fund.speech(ticket, report)
                else:
                    charge(current.capture,'speech',tts.report_cost(report),report.get('model',tts.MODEL),f'speech:{clip_id}', provider=report.get('provider','openai'))
                current.report={'accounted':True,**report} if current.status!='discarded' else {'accounted':True}
            try: speech_allowed(current)
            except (Conflict,Http404): prepared=None
            if current.status=='running':
                if prepared:
                    if current.kind == 'form':
                        from .sentence_forms import publish_audio
                        current.contribution = publish_audio(Contribution.objects.select_related('entry__dictionary').get(pk=current.text_id),
                            current.capture.user, prepared, paths, {**word_audio.metadata(report,current.capture.voice), 'synthesis':report, 'capture_id':str(current.capture_id)})
                    elif current.entry_id:
                        media=write_upload(prepared,current.capture.dictionary_id,paths)
                        entry=Entry.objects.get(pk=current.entry_id)
                        audio=Contribution.objects.create(entry=entry,author=current.capture.user,controlled_by=current.capture.user,
                            kind='audio',status='accepted',provenance={'origin':'synthetic',**word_audio.metadata(report,current.capture.voice),
                            'source_text':current.text,'source_meaning_id':current.meaning_id,'language':current.language,
                            'voice':report.get('voice',current.capture.voice),'capture_id':str(current.capture_id),
                            'instructions_version':report.get('instructions_version',''),
                            'speech_kind':report.get('speech_kind',''),
                            'pronunciation_guidance':report.get('guidance',{}),'english_homographs':report.get('english_homographs',[])},**media)
                        for part_id in [current.text_id,current.meaning_id]:
                            if part_id: ContributionDependency.objects.get_or_create(source_id=part_id,derived=audio)
                        current.contribution=audio
                    else: current.file_path=write_upload(prepared,current.capture.dictionary_id,paths)['file_path']
                    current.status='ready'
                else: current.status='failed'
            current.save()
    except Exception:
        for path in paths: delete_file(path)
        raise

def discard(query):
    """Erase private previews; never remove separately published contributions."""
    for study in query.select_for_update():
        paths=[study.file_path,study.recording_path]+list(study.speech.exclude(file_path='').values_list('file_path',flat=True))
        image_attempt = study.result.get('guided', {}).get('words', {}).get('image_attempt')
        if image_attempt:
            from .image_generation import discard_studies
            from .models import ImageStudy
            discard_studies(ImageStudy.objects.filter(pk=image_attempt, user_id=study.user_id,
                dictionary_id=study.dictionary_id))
        study.status='discarded'; study.result={}; study.description=''; study.file_path=study.recording_path=''
        study.save(update_fields=['status','result','description','file_path','recording_path'])
        study.speech.update(status='discarded',text='',meaning='',file_path='',report={})
        study.sources.clear()
        for path in paths:
            if path: transaction.on_commit(lambda path=path:delete_file(path))

def sentence_links(dictionary):
    return SentenceWord.objects.filter(sentence_text__entry__dictionary=dictionary,
        sentence_text__status='accepted',sentence_text_id=F('sentence_text__entry__current_text_id'),
        sentence_text__entry__archived=False,word_entry__dictionary=dictionary,word_entry__archived=False,
        word_text__status='accepted',word_text_id=F('word_entry__current_text_id'))

def linked_sentences(entry):
    links=sentence_links(entry.dictionary).filter(word_entry=entry)
    return Entry.objects.filter(pk__in=links.values('sentence_text__entry_id')).order_by('-created_at')

def sentence_context(entry):
    from .lexicon import word_row
    links=sentence_links(entry.dictionary).filter(sentence_text__entry=entry).select_related('word_entry')
    checked=LanguageCheck.objects.filter(entry=entry,text_id=entry.current_text_id,meaning_id=entry.current_meaning_id).first()
    reports=AttentionReport.objects.filter(entry=entry,note__entry=entry,note__status='accepted',resolved_at__isnull=True)
    from .sentence_forms import presentation as form_presentation
    return {'sentence_words':[{'surface':link.surface, 'form':form_presentation(link), **word_row(link.word_entry,entry.dictionary)} for link in links],
        'related_sentences':linked_sentences(entry), 'language_check':checked,'attention_count':reports.count(),
        'automatic_publication':any(p and p.provenance.get('automatic_publication')
            for p in [entry.current_text,entry.current_meaning]),
        'capture_origin':bool(entry.current_text and entry.current_text.provenance.get('origin')=='picture-description')}



def queue_audio(study_id):
    """One bounded job per capture; existing laptop/production Q adapters work.

    Queue payloads contain only an ID. Browser continuation claims the same rows,
    so refreshing or broker redelivery never repeats a paid attempt.
    """
    try:
        from django_q.tasks import async_task
        async_task('community_dictionary.capture.run_audio',study_id,
            q_options={'task_name':f'picture-audio-{study_id}','timeout':900,'ack_failure':True})
    except Exception:
        log.warning('Could not enqueue picture audio %s; browser continuation remains available',study_id)


def run_audio(study_id):
    from django.db import close_old_connections
    close_old_connections()
    try:
        ids=list(CaptureSpeech.objects.filter(capture_id=study_id,kind__in=['entry','form'],status='waiting').order_by('pk').values_list('pk',flat=True)[:2*MAX_EDITED_WORDS+1])
        for clip_id in ids:
            try:
                speak(clip_id)
            except (Conflict,Http404,PictureCapture.DoesNotExist,CaptureSpeech.DoesNotExist):
                CaptureSpeech.objects.filter(pk=clip_id,status='waiting').update(status='failed')
    finally:
        close_old_connections()
