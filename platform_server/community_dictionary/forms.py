from django.utils.translation import gettext, gettext_lazy as _
from django import forms

from .localisation import language_label
from .models import Dictionary, Entry, Partnership, Request
from .storage import prepare_upload
from .voices import VOICE_CHOICES
from . import learning


class DictionaryForm(forms.ModelForm):
    presentation_mode = forms.ChoiceField(required=False, initial="full", label=_("Presentation"),
        choices=[("simple", _("Simple dictionary — words and expressions with pictures and audio")),
                 ("full", _("Full dictionary — pictures, words and sentences"))],
        help_text=_("Changing presentation keeps all existing content. Full dictionary restores sentence browsing and tools."))
    creation_defaults = True
    generation_level = forms.ChoiceField(choices=learning.LEVELS, required=False, initial='beginner',
        label=_('Level of AI-generated language'), help_text=_(
            'Guides new picture descriptions. Keep precise words for what the picture shows; simplify the surrounding grammar. Existing entries are kept.'))
    sentence_capture_enabled = forms.BooleanField(required=False, label=_('Enable Picture descriptions (OpenAI)'), help_text=_('Members can describe a picture by voice or text, confirm its meaning, and publish a sentence with linked words and synthetic audio. Picture, description and up to 200 words/meanings are sent to OpenAI. Each request requires confirmation and incurs API costs.'))
    image_generation_enabled = forms.BooleanField(required=False, label=_('Enable AI picture generation (OpenAI)'), help_text=_('Owners and editors can generate pictures from descriptions. Automatic word pictures, when enabled below, use accepted lemmas and translations. API costs apply.'))
    automatic_word_images = forms.BooleanField(required=False, initial=True,
        label=_('Automatically illustrate new word pages'), help_text=_(
            'For AI-supported languages, send each new accepted lemma and translation to OpenAI. Publish one shared word picture automatically, charged to the dictionary owner. Some words use a No simple picture symbol. Requires AI picture generation above.'))
    photo_ai_enabled = forms.BooleanField(required=False, initial=True, label=_('Enable Learn from a photo (OpenAI)'), help_text=_('Members can choose to send a photo and the language names to OpenAI. Each request requires confirmation and incurs API costs. Uncheck if your community does not permit this processing.'))
    tts_enabled = forms.BooleanField(required=False, initial=True, label=_('Enable saved spoken audio'), help_text=_('Members can generate synthetic audio from accepted words in supported languages, with confirmation and API costs. Human microphone recording works whether this is enabled or not.'))

    class Meta:
        model = Dictionary
        fields = ['name', 'language', 'presentation_mode', 'explanation_language', 'photo_ai_enabled', 'tts_enabled', 'image_generation_enabled', 'automatic_word_images', 'sentence_capture_enabled']
        labels = {'name': _('Name'), 'language': _('Language we are collecting'),
                  'explanation_language': _('Language for explanations (optional)'),
                  'text_direction': _('Text direction')}

    def __init__(self, *args, **kwargs):
        provided = kwargs.get('initial') or {}
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial['generation_level'] = learning.level(self.instance)
        elif self.creation_defaults:
            from .capture_limits import NEW_DICTIONARY_LIMIT
            # Creation policy, like the AI feature defaults below. Existing and
            # restored dictionaries retain their stored, owner-approved limits.
            self.instance.capture_daily_limit = NEW_DICTIONARY_LIMIT
            from .tts import LANGUAGES, language_code
            from .google_fallback import LANGUAGES as extra_languages
            self.ai_languages = sorted(set(LANGUAGES) | set(LANGUAGES.values()) |
                                       set(extra_languages) | set(extra_languages.values()))
            language = self.initial.get('language') or ''
            supported = not language.strip() or bool(language_code(language))
            if 'image_generation_enabled' not in provided:
                self.initial['image_generation_enabled'] = supported
            if 'sentence_capture_enabled' not in provided:
                self.initial['sentence_capture_enabled'] = bool(supported and
                    self.initial.get('tts_enabled', True) and
                    language_code(self.initial.get('explanation_language') or 'English'))

    def clean_presentation_mode(self):
        return self.cleaned_data.get("presentation_mode") or self.instance.presentation_mode or "full"

    def save_learning_settings(self):
        from .models import DictionaryLearningSettings
        # Omitted on old forms/clients: preserve the existing setting.
        value = self.cleaned_data.get('generation_level')
        if value:
            DictionaryLearningSettings.objects.update_or_create(dictionary=self.instance, defaults={'level': value})

    def save(self, commit=True):
        result = super().save(commit=commit)
        if commit: self.save_learning_settings()
        return result

    def clean(self):
        data = super().clean()
        if data.get('tts_enabled'):
            from .tts import language_code
            if not language_code(data.get('language', '')):
                self.add_error('tts_enabled', gettext('Saved TTS is not configured for this language. Keep using human recordings.'))
        if data.get('sentence_capture_enabled'):
            from .tts import language_code
            if not data.get('tts_enabled') or not language_code(data.get('explanation_language') or 'English'):
                self.add_error('sentence_capture_enabled', gettext('Enable saved audio and choose a supported explanation language for picture descriptions.'))
        return data


class DictionarySettingsForm(DictionaryForm):
    creation_defaults = False
    class Meta(DictionaryForm.Meta):
        fields = ['name', 'language', 'presentation_mode', 'explanation_language', 'text_direction', 'photo_ai_enabled', 'tts_enabled', 'image_generation_enabled', 'automatic_word_images', 'sentence_capture_enabled']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['text_direction'].choices = [
            (value, gettext(label)) for value, label in self.fields['text_direction'].choices]


class PhotoStudyForm(forms.Form):
    photo = forms.FileField(label=_('Take or choose a photo'), widget=forms.FileInput(attrs={'accept': 'image/*', 'capture': 'environment'}))
    ai_consent = forms.BooleanField(label=_('I have permission to send this photo to OpenAI for this analysis, at the cost shown above.'))

    def clean_photo(self):
        return prepare_upload(self.cleaned_data['photo'], 'image')

    def __init__(self, *args, existing_image=False, **kwargs):
        super().__init__(*args, **kwargs)
        if existing_image:
            self.fields.pop('photo')
            self.fields['base_version'] = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


class PhotoSaveForm(forms.Form):
    word = forms.CharField(max_length=255, label=_('Word'))
    meaning = forms.CharField(max_length=3000, required=False, label=_('Meaning or translation'))
    consent = forms.BooleanField(label=_('I have permission to share this photo with the dictionary.'))
    publish_now = forms.BooleanField(required=False, label=_('Accept this entry now (editors only)'))


class AudioGenerateForm(forms.Form):
    source_text_id = forms.IntegerField(widget=forms.HiddenInput)
    source_text_version = forms.IntegerField(widget=forms.HiddenInput)
    voice = forms.ChoiceField(choices=VOICE_CHOICES, label=_('Voice'), help_text=_('Your selection is remembered for this dictionary. Generate a preview to hear it before saving. Choosing another voice and generating again is a new paid request.'))
    pronunciation_guidance = forms.CharField(required=False, max_length=1000,
        widget=forms.Textarea(attrs={'rows': 3}), label=_('Pronunciation guidance (optional)'),
        help_text=_('Help the voice with sounds, stress or names, or explain how to read a symbol. These instructions are sent to OpenAI but should not be spoken. The displayed wording stays unchanged. Listen to the new preview before using it.'))
    ai_consent = forms.BooleanField(label=_('I have permission to send this wording, language, available meaning and any pronunciation guidance to OpenAI for audio, including one retry for silent audio, at the costs shown above.'))


class AudioSaveForm(forms.Form):
    consent = forms.BooleanField(label=_('I have listened to this synthetic recording and have permission to share it with the dictionary.'))
    publish_now = forms.BooleanField(required=False, label=_('Accept this recording now (editors only)'))


class UploadForm(forms.Form):
    audio = forms.FileField(required=False, label=_('Audio'))
    consent = forms.BooleanField(required=False, label=_('I have permission to share these pictures or recordings with this dictionary.'))

    def clean(self):
        data = super().clean()
        for field, kind in [('photo', 'image'), ('audio', 'audio')]:
            upload = data.get(field)
            if upload:
                if not data.get('consent'):
                    self.add_error('consent', gettext('Confirm permission to share your media with the dictionary.'))
                try:
                    data['prepared_' + field] = prepare_upload(upload, kind)
                except forms.ValidationError as exc:
                    self.add_error(field, exc)
        return data


class ContributionForm(UploadForm):
    photo = forms.FileField(required=False, label=_('Photo'))
    word = forms.CharField(max_length=255, required=False, label=_('Word or phrase (optional)'))
    meaning = forms.CharField(max_length=3000, required=False, widget=forms.Textarea(attrs={'rows': 3}), label=_('Meaning or context (optional)'))
    category = forms.CharField(max_length=80, required=False, label=_('Category (optional)'))
    label = forms.CharField(max_length=200, required=False, label=_('About this recording or picture (optional)'))
    edit_text = forms.BooleanField(required=False)
    base_version = forms.IntegerField(min_value=0, required=False)
    text_snapshot = forms.CharField(required=False, widget=forms.HiddenInput)
    publish_now = forms.BooleanField(required=False)

    def __init__(self, *args, dictionary=None, user=None, check_entry=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['meaning'].label = gettext('Meaning or translation (optional)')
        self.fields['meaning'].widget.attrs.update(rows=2, placeholder=gettext('A translation or short explanation'))
        self.fields['word'].widget.attrs['dir'] = dictionary.text_direction if dictionary else 'auto'
        if dictionary and user and not dictionary.personal:
            from .permissions import is_editor
            if is_editor(user, dictionary):
                from .views import member_users
                self.fields['contributor'] = forms.ModelChoiceField(queryset=member_users(dictionary), required=False, label=_('Contributor'), empty_label=_('Myself'))
                self.fields['contributor_permission'] = forms.BooleanField(required=False, label=_('I have this person’s permission to contribute this material and give them control of it.'))
        if dictionary:
            self.fields['word'].label = gettext('Word or phrase in %(language)s (optional)') % {'language': language_label(dictionary.language)}
            if dictionary.explanation_language:
                self.fields['meaning'].label = gettext('Meaning or translation in %(language)s (optional)') % {'language': language_label(dictionary.explanation_language)}
        if check_entry and user:
            from . import improve, refresh
            from .services import Conflict
            from django.core import signing
            if refresh.available(user, check_entry):
                try:
                    quote = improve.quote_values(user, check_entry)
                    self.fields['check_after_save'] = forms.BooleanField(required=False, initial=True,
                        label=_('Check both descriptions after saving (AI)'),
                        help_text=gettext('Sends these descriptions, picture and recent edits to OpenAI for a suggestion. Estimated check cost: US$%(cost)s.') % {
                            'cost': str(improve.check_estimate(quote['policy']['rates']))})
                    self.fields['check_quote'] = forms.CharField(required=False,max_length=16000,widget=forms.HiddenInput,
                        initial=signing.dumps(quote,salt=improve.SALT))
                except Conflict:
                    pass  # Editing remains available when AI is unconfigured.

    def clean(self):
        data = super().clean()
        if data.get('contributor') and not data.get('contributor_permission'):
            self.add_error('contributor_permission', gettext('Confirm that you have this person’s permission.'))
        for field in ('word', 'meaning', 'category'):
            if field not in self.data:
                data.pop(field, None)
        if not any(data.get(k) for k in ['photo', 'audio', 'word', 'meaning', 'category', 'edit_text']):
            raise forms.ValidationError(gettext('Add a picture, recording or some written information.'))
        return data


class WordChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, entry):
        meaning = ' '.join(entry.meaning.split())
        return f'{entry.word} — {meaning[:90]}' if meaning else entry.word


class LinkWordForm(forms.Form):
    word_entry = WordChoiceField(queryset=Entry.objects.none(), label=_('Existing word or phrase'), empty_label=_('Choose a word…'))

    def __init__(self, *args, dictionary, source_entry_id, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['word_entry'].queryset = dictionary.entries.filter(archived=False).exclude(word='').exclude(pk=source_entry_id).order_by('word', 'pk')


class EntryPictureForm(UploadForm):
    photo = forms.FileField(label=_('Picture'))
    label = forms.CharField(max_length=200, required=False, label=_('About this picture (optional)'))
    publish_now = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # This entry point only adds a picture; existing words/audio are untouched.
        self.fields.pop('audio')


class EntryAudioForm(UploadForm):
    label = forms.CharField(max_length=200, required=False, label=_('About this recording (optional)'))
    publish_now = forms.BooleanField(required=False)

    def clean(self):
        data = super().clean()
        if not data.get('audio'):
            self.add_error('audio', gettext('Record or choose an audio file before saving.'))
        return data


class NoteForm(UploadForm):
    body = forms.CharField(max_length=3000, required=False, widget=forms.Textarea(attrs={'rows': 3}), label=_('Comment (optional if you record it)'))

    def clean(self):
        data = super().clean()
        if not data.get('body') and not data.get('audio'):
            raise forms.ValidationError(gettext('Write or record a comment.'))
        return data


class RequestForm(UploadForm):
    partnership = forms.ModelChoiceField(queryset=Partnership.objects.none(), label=_('Ask this partnership'))
    kind = forms.ChoiceField(choices=[(value, _(label)) for value, label in Request.KINDS], label=_('What would help?'))
    note = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={'rows': 3}), label=_('Explain your request (optional)'))

    def __init__(self, *args, user, dictionary, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['partnership'].queryset = Partnership.objects.filter(dictionary=dictionary, partners__user=user, partners__accepted=True)
