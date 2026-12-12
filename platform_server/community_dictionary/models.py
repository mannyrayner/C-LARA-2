"""Small dictionary records independent of the compilation pipeline."""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext

from .voices import DEFAULT_VOICE, VOICE_CHOICES


class Dictionary(models.Model):
    statistics_public = models.BooleanField(default=False, db_default=False)
    presentation_mode = models.CharField(max_length=8, default="full", db_default="full", choices=[("full", "Full dictionary"), ("simple", "Simple dictionary")])

    @property
    def is_simple(self):
        return self.presentation_mode == "simple"

    sentence_capture_enabled = models.BooleanField(default=False)
    capture_daily_limit = models.PositiveIntegerField(default=10)
    capture_revision = models.PositiveIntegerField(default=0)
    name = models.CharField(max_length=160)
    language = models.CharField(max_length=80)
    explanation_language = models.CharField(max_length=80, blank=True)
    photo_ai_enabled = models.BooleanField(default=True)
    tts_enabled = models.BooleanField(default=True)
    image_generation_enabled = models.BooleanField(default=False)
    automatic_word_images = models.BooleanField(default=True)
    image_generation_revision = models.PositiveIntegerField(default=0)
    image_style = models.ForeignKey('Contribution', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    text_direction = models.CharField(max_length=4, choices=[('auto', 'Automatic'), ('ltr', 'Left to right'), ('rtl', 'Right to left')], default='auto')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    personal = models.BooleanField(default=False)
    # Member-list preference; hidden dictionaries are never public.
    hidden = models.BooleanField(default=False)
    public_browsing_enabled = models.BooleanField(default=False)
    public_browsing_revision = models.PositiveIntegerField(default=0)
    discoverable = models.BooleanField(default=False)
    discovery_revision = models.PositiveIntegerField(default=0)
    show_workflow_suggestions = models.BooleanField(default=True)
    workflow_suggestions_revision = models.PositiveIntegerField(default=0)
    archived = models.BooleanField(default=False)
    collection_source = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='personal_collections')
    membership_policy = models.CharField(max_length=16, default='owner', choices=[('owner', 'Owner manages membership'), ('coordinators', 'Two coordinators approve changes')])
    membership_revision = models.PositiveIntegerField(default=0)
    reading_revision = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [models.UniqueConstraint(fields=['owner', 'collection_source'], condition=models.Q(personal=True), name='cd_personal_collection')]

    def __str__(self):
        return self.name


class DictionaryWordAudioSettings(models.Model):
    """Owner's explicit provider permission; existing recordings are unchanged."""
    dictionary = models.OneToOneField(Dictionary, on_delete=models.CASCADE, related_name='word_audio_settings')
    voice = models.CharField(max_length=100, blank=True)
    revision = models.PositiveIntegerField(default=0)
    authorised_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    language = models.CharField(max_length=80)


class DictionaryLearningSettings(models.Model):
    """Optional generation preferences; existing content is never rewritten."""
    dictionary = models.OneToOneField(Dictionary, on_delete=models.CASCADE, related_name='learning_settings')
    level = models.CharField(max_length=20, default='beginner', choices=[
        ('beginner', 'Beginner'), ('low_intermediate', 'Low intermediate'),
        ('high_intermediate', 'Higher intermediate'), ('advanced', 'Advanced')])


class ContributionPreference(models.Model):
    """A member's durable workflow choice and scoped standing AI consent."""
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    mode = models.CharField(max_length=10, default='manual', choices=[
        ('manual', 'Usual contribution form'), ('writing', 'Writing practice'),
        ('guided', 'Picture, confirm and finish')])
    consent = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['dictionary', 'user'], name='cd_contribution_preference')]


class CommunityProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='community_profile')
    public_name = models.CharField(max_length=100, blank=True)
    introduction = models.TextField(max_length=600, blank=True)
    list_as_contributor = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)


class LanguageCompetence(models.Model):
    """Private, self-reported evaluation competence, not a language certificate."""
    LEVELS = [(0, 'Not able to assess'), (1, 'Some knowledge'),
              (2, 'Confident enough to assess'), (3, 'Fluent / highly proficient')]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='dictionary_language_competences')
    language = models.CharField(max_length=80)
    language_key = models.CharField(max_length=160)
    reading = models.PositiveSmallIntegerField(choices=LEVELS, default=0)
    listening = models.PositiveSmallIntegerField(choices=LEVELS, default=0)
    variety = models.CharField(max_length=160, blank=True)
    experience = models.CharField(max_length=600, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['language', 'pk']
        constraints = [models.UniqueConstraint(fields=['user', 'language_key'], name='cd_competence_language')]


class EvaluationSet(models.Model):
    """Owner-created sample. Closing releases results and prevents further ratings."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='evaluation_sets')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=160)
    scope = models.CharField(max_length=10, choices=[('sentences', 'Sentence pages'), ('words', 'Word pages'), ('word_audio', 'Word audio only')])
    sampling = models.CharField(max_length=10, choices=[('random', 'Random sample'), ('all', 'All eligible pages')])
    seed = models.CharField(max_length=64)
    population_ids = models.JSONField(default=list)
    mwe_only = models.BooleanField(default=False)
    based_on = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='repetitions')
    language = models.CharField(max_length=80)
    explanation_language = models.CharField(max_length=80, blank=True)
    rubric = models.CharField(max_length=40, default='community-quality-v1')
    allow_visitors = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', 'pk']


class EvaluationItem(models.Model):
    evaluation_set = models.ForeignKey(EvaluationSet, on_delete=models.CASCADE, related_name='items')
    entry = models.ForeignKey('Entry', null=True, on_delete=models.SET_NULL, related_name='+')
    position = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    fingerprint = models.CharField(max_length=64)

    class Meta:
        ordering = ['position', 'pk']
        constraints = [models.UniqueConstraint(fields=['evaluation_set', 'position'], name='cd_evaluation_position')]


class EvaluationUnit(models.Model):
    """A rating target; repeated word recordings/translation versions occur once per set."""
    evaluation_set = models.ForeignKey(EvaluationSet, on_delete=models.CASCADE, related_name='units')
    item = models.ForeignKey(EvaluationItem, on_delete=models.CASCADE, related_name='units')
    dimension = models.CharField(max_length=30)
    key = models.CharField(max_length=64)
    word_index = models.PositiveIntegerField(null=True)
    missing = models.BooleanField(default=False)

    class Meta:
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['evaluation_set', 'dimension', 'key'], name='cd_evaluation_unit')]


class EvaluationSession(models.Model):
    evaluation_set = models.ForeignKey(EvaluationSet, on_delete=models.CASCADE, related_name='sessions')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    # Reserved for later AI comparisons; the human interface can only write human records.
    evaluator_kind = models.CharField(max_length=10, default='human')
    evaluator_metadata = models.JSONField(default=dict)
    competences = models.JSONField(default=dict)
    dimensions = models.JSONField(default=list)
    involvement = models.CharField(max_length=12, choices=[('yes', 'Yes'), ('no', 'No'), ('unsure', 'Not sure')])
    started_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['evaluation_set', 'user'], name='cd_evaluation_session')]


class EvaluationProgress(models.Model):
    session = models.ForeignKey(EvaluationSession, on_delete=models.CASCADE, related_name='progress')
    item = models.ForeignKey(EvaluationItem, on_delete=models.CASCADE, related_name='progress')
    skipped = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['session', 'item'], name='cd_evaluation_progress')]


class EvaluationRating(models.Model):
    SCORES = [('ok', 'Acceptable'), ('minor', 'Minor problem'), ('major', 'Major problem'), ('cannot', 'Cannot judge')]
    session = models.ForeignKey(EvaluationSession, on_delete=models.CASCADE, related_name='ratings')
    unit = models.ForeignKey(EvaluationUnit, on_delete=models.CASCADE, related_name='ratings')
    score = models.CharField(max_length=8, choices=SCORES)
    comment = models.TextField(max_length=1000, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['session', 'unit'], name='cd_evaluation_rating')]


class MembershipRequest(models.Model):
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='membership_requests')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='dictionary_membership_requests')
    message = models.TextField(max_length=1000, blank=True)
    status = models.CharField(max_length=10, default='pending', choices=[('pending', 'Awaiting the owner'), ('approved', 'Approved'), ('declined', 'Declined'), ('cancelled', 'Cancelled')])
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-updated_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['dictionary', 'user'], name='cd_unique_membership_request')]


class Membership(models.Model):
    ROLES = [('member', 'Member'), ('editor', 'Editor'), ('coordinator', 'Coordinator'), ('co_owner', 'Co-owner')]
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='memberships')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=12, choices=ROLES, default='member')
    accepted = models.BooleanField(default=False)
    status = models.CharField(max_length=10, default='invited', choices=[('invited', 'Invited'), ('active', 'Active'), ('inactive', 'Inactive')])

    def save(self, *args, **kwargs):
        # Keep old integrations that create accepted memberships compatible.
        if self._state.adding and self.accepted and self.status == 'invited':
            self.status = 'active'
        super().save(*args, **kwargs)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['dictionary', 'user'], name='cd_unique_member')]


class Participation(models.Model):
    """Voluntary withdrawal is independent of membership and its moderation."""
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='participations')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    withdrawn = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['dictionary', 'user'], name='cd_unique_participation')]


class WithdrawalHold(models.Model):
    """A contribution stays private until every source withdrawal is restored."""
    participation = models.ForeignKey(Participation, on_delete=models.CASCADE, related_name='holds')
    contribution = models.ForeignKey('Contribution', on_delete=models.CASCADE, related_name='withdrawal_holds')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['participation', 'contribution'], name='cd_unique_withdrawal_hold')]


class Partnership(models.Model):
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='partnerships')
    name = models.CharField(max_length=100)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        ordering = ['name', 'pk']

    def __str__(self):
        return self.name


class Partner(models.Model):
    partnership = models.ForeignKey(Partnership, on_delete=models.CASCADE, related_name='partners')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    accepted = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['partnership', 'user'], name='cd_unique_partner')]


class Entry(models.Model):
    entry_type = models.CharField(max_length=12, default='word', choices=[('word', 'Word'), ('sentence', 'Sentence')])
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='entries')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    # These fields are the accepted presentation. Proposed text lives in Contribution.
    word = models.CharField(max_length=255, blank=True)
    meaning = models.TextField(blank=True, max_length=3000)
    category = models.CharField(max_length=80, blank=True)
    text_version = models.PositiveIntegerField(default=0)
    current_text = models.ForeignKey('Contribution', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    selected_image = models.ForeignKey('Contribution', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    current_meaning = models.ForeignKey('Contribution', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    current_category = models.ForeignKey('Contribution', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    meaning_version = models.PositiveIntegerField(default=0)
    category_version = models.PositiveIntegerField(default=0)
    archived = models.BooleanField(default=False)
    collection_source = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='collection_entries')

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['dictionary', 'collection_source'], condition=models.Q(collection_source__isnull=False), name='cd_collection_entry')]

    @property
    def title(self):
        if self.word:
            return self.word
        proposal = next((c for c in self.contributions.all() if c.kind == 'text' and c.status == 'pending' and c.word), None)
        return proposal.word if proposal else f'Entry {self.pk}'


class ReadingSequence(models.Model):
    """An optional reading path, independent of dictionary categories."""
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='reading_sequences')
    label = models.CharField(max_length=160, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['created_at', 'pk']


class ReadingSequenceItem(models.Model):
    sequence = models.ForeignKey(ReadingSequence, on_delete=models.CASCADE, related_name='items')
    entry = models.OneToOneField(Entry, on_delete=models.CASCADE, related_name='reading_item')
    position = models.PositiveIntegerField()

    class Meta:
        ordering = ['position', 'pk']
        constraints = [models.UniqueConstraint(fields=['sequence', 'position'], name='cd_reading_position')]

    def clean(self):
        super().clean()
        if self.entry_id and self.sequence_id and (
                self.entry.dictionary_id != self.sequence.dictionary_id or self.entry.entry_type != 'sentence'):
            raise ValidationError(gettext('Reading sequences contain sentences from the same dictionary.'))


class Request(models.Model):
    KINDS = [('image', 'Picture'), ('audio', 'Recording')]
    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='requests')
    partnership = models.ForeignKey(Partnership, on_delete=models.CASCADE, related_name='requests')
    kind = models.CharField(max_length=8, choices=KINDS)
    note = models.TextField(blank=True, max_length=2000)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    withdrawn = models.BooleanField(default=False)
    completed_with = models.ForeignKey('Contribution', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        ordering = ['-created_at', '-pk']

    @property
    def progress(self):
        if self.withdrawn:
            return 'withdrawn'
        if self.completed_with_id and self.completed_with.status == 'accepted':
            return 'complete'
        if any(c.status == 'pending' for c in self.responses.all() if c.kind == self.kind):
            return 'awaiting'
        return 'open'


class Contribution(models.Model):
    KINDS = [('text', 'Written information'), ('image', 'Picture'), ('audio', 'Recording'), ('note', 'Comment'), ('form', 'Form in sentence')]
    STATUSES = [('pending', 'Awaiting review'), ('accepted', 'Accepted'), ('rejected', 'Changes requested'), ('withdrawn', 'Withdrawn'), ('removed', 'Removed'), ('superseded', 'Earlier copy')]
    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='contributions')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=8, choices=KINDS)
    status = models.CharField(max_length=12, choices=STATUSES, default='pending')
    word = models.CharField(max_length=255, blank=True)
    meaning = models.TextField(blank=True, max_length=3000)
    category = models.CharField(max_length=80, blank=True)
    label = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True, max_length=3000)
    base_version = models.PositiveIntegerField(default=0)
    provenance = models.JSONField(default=dict, blank=True)
    file_path = models.CharField(max_length=200, blank=True)
    mime_type = models.CharField(max_length=80, blank=True)
    file_size = models.PositiveIntegerField(default=0)
    request = models.ForeignKey(Request, null=True, blank=True, on_delete=models.SET_NULL, related_name='responses')
    created_at = models.DateTimeField(default=timezone.now)
    text_field = models.CharField(max_length=10, blank=True, choices=[('word', 'Word or phrase'), ('meaning', 'Translation or explanation'), ('category', 'Category')])
    controlled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='controlled_dictionary_contributions')
    previous_revision = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='later_revisions')
    shared_from = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='shared_copies')
    withdrawn_from = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.PROTECT, related_name='withdrawn_contributions')
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if not self.controlled_by_id:
            self.controlled_by_id = self.author_id
        super().save(*args, **kwargs)

    class Meta:
        ordering = ['-created_at', '-pk']

    def get_status_display(self):
        # Translate presentation at request time without changing stored choices.
        return gettext(self._get_FIELD_display(self._meta.get_field('status')))

    @property
    def component_label(self):
        label = self.get_text_field_display() if self.kind == 'text' and self.text_field else self.get_kind_display()
        return gettext(label)

    @property
    def text_value(self):
        return getattr(self, self.text_field, '') if self.text_field else self.word


class MembershipDecision(models.Model):
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='membership_decisions')
    proposed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    action = models.CharField(max_length=16)
    member = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.PROTECT)
    value = models.CharField(max_length=16, blank=True)
    base_revision = models.PositiveIntegerField()
    status = models.CharField(max_length=12, default='pending')
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']


class ImageWordLink(models.Model):
    sentence_text = models.ForeignKey('Contribution', null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    """An additional word for one accepted picture; its original word is implicit."""
    image = models.ForeignKey(Contribution, on_delete=models.CASCADE, related_name='word_links')
    word_entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='picture_links')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['image', 'word_entry'], name='cd_unique_image_word')]

    def clean(self):
        super().clean()
        if not self.image_id or not self.word_entry_id:
            return
        if self.image.kind != 'image' or self.image.status != 'accepted' or not self.image.file_path:
            raise ValidationError('Choose an accepted picture.')
        if self.image.entry.dictionary_id != self.word_entry.dictionary_id:
            raise ValidationError('The picture and word must belong to the same dictionary.')
        if not self.word_entry.word:
            raise ValidationError('Choose an entry with accepted wording.')
        if self.image.entry_id == self.word_entry_id:
            raise ValidationError('The original word is already associated with this picture.')


class Event(models.Model):
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='events')
    entry = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.SET_NULL)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=40)
    detail = models.CharField(max_length=400, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at', '-pk']


class Submission(models.Model):
    """A committed receipt makes retrying an interrupted POST safe."""
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE)
    scope = models.CharField(max_length=100)
    digest = models.CharField(max_length=64)
    result_url = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class PhotoStudy(models.Model):
    """Private, short-lived learning attempt; a saved entry has its own media copy."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=16, default='processing', choices=[
        (s, s) for s in ['processing', 'candidate', 'unclear', 'failed', 'confirmed', 'saved', 'discarded']])
    file_path = models.CharField(max_length=200, blank=True)
    mime_type = models.CharField(max_length=80, default='image/jpeg')
    file_size = models.PositiveIntegerField(default=0)
    language = models.CharField(max_length=80)
    explanation_language = models.CharField(max_length=80)
    model = models.CharField(max_length=80)
    result = models.JSONField(default=dict, blank=True)
    usage = models.JSONField(default=dict, blank=True)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, null=True)
    personal_key = models.BooleanField(default=False)
    failure_code = models.CharField(max_length=40, blank=True)
    confirmed_at = models.DateTimeField(null=True)
    saved_entry = models.ForeignKey(Entry, on_delete=models.SET_NULL, null=True, blank=True)
    source_entry = models.ForeignKey(Entry, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    source_image_id = models.PositiveBigIntegerField(null=True, blank=True)
    source_text_version = models.PositiveIntegerField(default=0)


class VoicePreference(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE)
    voice = models.CharField(max_length=40, choices=VOICE_CHOICES, default=DEFAULT_VOICE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'dictionary'], name='cd_unique_voice_preference')]


class AudioStudy(models.Model):
    """A private TTS preview; saving copies it into a reviewed contribution."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE)
    entry = models.ForeignKey(Entry, on_delete=models.SET_NULL, null=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=16, default='processing', choices=[
        (s, s) for s in ['processing', 'ready', 'failed', 'saved', 'discarded']])
    source_text = models.CharField(max_length=255)
    source_text_version = models.PositiveIntegerField()
    source_text_id = models.PositiveBigIntegerField()
    source_meaning = models.TextField(blank=True)
    source_meaning_id = models.PositiveBigIntegerField(null=True, blank=True)
    synthesis = models.JSONField(default=dict, blank=True)
    language = models.CharField(max_length=80)
    language_code = models.CharField(max_length=16)
    model = models.CharField(max_length=80)
    voice = models.CharField(max_length=40)
    personal_key = models.BooleanField(default=False)
    file_path = models.CharField(max_length=200, blank=True)
    mime_type = models.CharField(max_length=80, default='audio/wav')
    file_size = models.PositiveIntegerField(default=0)
    duration_seconds = models.FloatField(null=True)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, null=True)
    saved_contribution = models.ForeignKey(Contribution, on_delete=models.SET_NULL, null=True, blank=True)


class ImageStudy(models.Model):
    """A private, single-call image preview; prompts never go in public logs."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE)
    entry = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.SET_NULL)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=8, choices=[('style', 'Style sample'), ('entry', 'Entry picture')])
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=16, default='processing', choices=[
        (s, s) for s in ['processing', 'ready', 'failed', 'saved', 'discarded']])
    subject = models.CharField(max_length=2000)
    style_description = models.CharField(max_length=2000)
    source_style = models.ForeignKey(Contribution, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    style_baseline_id = models.PositiveBigIntegerField(null=True, blank=True)
    participation_revision = models.PositiveIntegerField(default=0)
    membership_revision = models.PositiveIntegerField(default=0)
    prompt = models.TextField()
    policy_revision = models.PositiveIntegerField(default=0)
    model = models.CharField(max_length=80)
    quality = models.CharField(max_length=16, default='high')
    personal_key = models.BooleanField(default=False)
    usage = models.JSONField(default=dict)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, null=True)
    accounted = models.BooleanField(default=False)
    failure_code = models.CharField(max_length=40, blank=True)
    file_path = models.CharField(max_length=200, blank=True)
    mime_type = models.CharField(max_length=80, blank=True)
    file_size = models.PositiveIntegerField(default=0)
    saved_contribution = models.ForeignKey(Contribution, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')


class ImageBatch(models.Model):
    """An editor's approval for a fixed set of private picture previews."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        PAUSED = 'paused', 'Paused'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE, related_name='image_batches')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    pause_reason = models.CharField(max_length=160, blank=True)
    style_id_at_approval = models.PositiveBigIntegerField()
    style_description = models.CharField(max_length=2000)
    policy_revision = models.PositiveIntegerField()
    membership_revision = models.PositiveIntegerField()
    participation_revision = models.PositiveIntegerField()
    model = models.CharField(max_length=80)
    personal_key = models.BooleanField()
    extra_allowance = models.BooleanField(default=False)
    ceiling_usd = models.DecimalField(max_digits=12, decimal_places=6)
    estimate_usd = models.DecimalField(max_digits=12, decimal_places=6)


class ImageBatchItem(models.Model):
    """A frozen instruction with at most one paid attempt."""

    class Status(models.TextChoices):
        WAITING = 'waiting', 'Queued'
        GENERATING = 'generating', 'Generating'
        READY = 'ready', 'Generated'
        FAILED = 'failed', 'Failed'
        INTERRUPTED = 'interrupted', 'Result unknown'
        STALE = 'stale', 'Entry changed'
        CANCELLED = 'cancelled', 'Cancelled'

    batch = models.ForeignKey(ImageBatch, on_delete=models.CASCADE, related_name='items')
    entry = models.ForeignKey(Entry, null=True, on_delete=models.SET_NULL)
    entry_label = models.CharField(max_length=255)
    snapshot = models.JSONField()
    instruction = models.CharField(max_length=2000)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.WAITING)
    study = models.OneToOneField(ImageStudy, null=True, on_delete=models.SET_NULL, related_name='batch_item')
    started_at = models.DateTimeField(null=True)
    generated_at = models.DateTimeField(null=True)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, null=True)

    class Meta:
        ordering = ['pk']


class LemmaImage(models.Model):
    """One illustration per dictionary lemma/sense; forms share this selection.

    An attempt is claimed before provider I/O. The study retains accounting for
    superseded attempts; revision prevents old workers overwriting a new choice.
    """
    entry = models.OneToOneField(Entry, on_delete=models.CASCADE, related_name='lemma_image')
    image = models.ForeignKey(Contribution, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    status = models.CharField(max_length=16, default='waiting', choices=[
        ('waiting', 'Queued'), ('analysing', 'Planning'), ('generating', 'Generating'),
        ('ready', 'Ready'), ('none', 'No simple picture'), ('failed', 'Failed'), ('removed', 'Hidden')])
    suitability = models.CharField(max_length=16, default='illustration', choices=[
        ('clue', 'Picture clue'), ('illustration', 'Illustration only'), ('none', 'No simple picture')])
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    automatic = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    snapshot = models.JSONField(default=dict)
    quote = models.JSONField(default=dict)
    analysis = models.JSONField(default=dict)
    study = models.ForeignKey(ImageStudy, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(default=timezone.now)


class ContributionDependency(models.Model):
    """Additional source components used by a derived contribution."""
    source = models.ForeignKey(Contribution, on_delete=models.PROTECT, related_name='derived_uses')
    derived = models.ForeignKey(Contribution, on_delete=models.CASCADE, related_name='source_dependencies')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'derived'], name='cd_unique_dependency')]


class LanguagePort(models.Model):
    # A same-dictionary description job shares the port job/review machinery.
    is_description_batch = models.BooleanField(default=False)
    is_audio_batch = models.BooleanField(default=False)

    @property
    def target(self):
        return self.source if (self.is_description_batch or self.is_audio_batch) else self.destination

    @property
    def target_id(self):
        return self.source_id if (self.is_description_batch or self.is_audio_batch) else self.destination_id

    source = models.ForeignKey(Dictionary, on_delete=models.PROTECT, related_name='language_ports')
    destination = models.OneToOneField(Dictionary, null=True, blank=True, on_delete=models.PROTECT, related_name='language_port')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=160)
    language = models.CharField(max_length=80)
    explanation_language = models.CharField(max_length=80)
    voice = models.CharField(max_length=40, choices=VOICE_CHOICES, default=DEFAULT_VOICE)
    created_at = models.DateTimeField(default=timezone.now)


class PortRun(models.Model):
    """An immutable quote, approved once, with a refundable credit reservation."""
    options = models.JSONField(default=dict, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    port = models.ForeignKey(LanguagePort, on_delete=models.CASCADE, related_name='runs')
    stage = models.CharField(max_length=16, default='legacy')  # legacy, sentences, vocabulary
    status = models.CharField(max_length=16, default='estimate')
    source_language = models.CharField(max_length=80)
    source_explanation_language = models.CharField(max_length=80)
    model = models.CharField(max_length=80)
    prices = models.JSONField(default=dict)
    category_plan = models.JSONField(default=dict, blank=True)
    payer = models.CharField(max_length=8)
    estimated_usd = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    allowance_usd = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    reserved_usd = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    released_usd = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    charged_usd = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    settled = models.BooleanField(default=False)
    skipped = models.PositiveIntegerField(default=0)
    protected = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    approved_at = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    queue_error = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        if self._state.adding:
            from .word_audio import quote_run
            quote_run(self)
        super().save(*args, **kwargs)

    class Meta:
        ordering = ['-created_at']


class PortEntryLink(models.Model):
    port = models.ForeignKey(LanguagePort, on_delete=models.CASCADE, related_name='entry_links')
    source = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name='+')
    destination = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name='+')
    source_digest = models.CharField(max_length=64)
    manually_edited = models.BooleanField(default=False)
    destination_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['port', 'source'], name='cd_unique_port_entry')]


class PortItem(models.Model):
    budget_closed = models.BooleanField(default=False)
    source_image = models.ForeignKey(Contribution, null=True, blank=True, on_delete=models.PROTECT, related_name="description_items")
    saved_entry = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.PROTECT, related_name='description_jobs')
    run = models.ForeignKey(PortRun, on_delete=models.CASCADE, related_name='items')
    source_entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name='+')
    sources = models.ManyToManyField(Contribution, related_name='port_previews')
    snapshot = models.JSONField(default=dict)
    destination_digest = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=16, default='waiting', db_index=True)
    phase = models.CharField(max_length=16, blank=True)
    result = models.JSONField(default=dict)
    file_path = models.CharField(max_length=200, blank=True)
    usage = models.JSONField(default=dict)
    translation_cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    audio_cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    estimated_usd = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    allowance_usd = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    uncertain_cost = models.BooleanField(default=False)
    invalidated = models.BooleanField(default=False)
    message = models.CharField(max_length=300, blank=True)
    needs_attention = models.BooleanField(default=False, db_index=True)
    attention_note = models.CharField(max_length=500, blank=True)
    review_values = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.UniqueConstraint(fields=['run', 'source_entry'], condition=models.Q(source_image__isnull=True), name='cd_unique_port_item'),
            models.UniqueConstraint(fields=['run', 'source_image'], condition=models.Q(source_image__isnull=False), name='cd_unique_image_job'),
        ]


class PictureCapture(models.Model):
    """One private picture/description attempt. A claim commits before each API call."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dictionary = models.ForeignKey(Dictionary, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    source_image = models.ForeignKey(Contribution, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=12, default='waiting')
    language = models.CharField(max_length=80)
    explanation_language = models.CharField(max_length=80)
    input_language = models.CharField(max_length=80)
    input_mode = models.CharField(max_length=8, default='text')
    description = models.CharField(max_length=1000, blank=True)
    file_path = models.CharField(max_length=200, blank=True)
    recording_path = models.CharField(max_length=200, blank=True)
    model = models.CharField(max_length=80)
    personal_key = models.BooleanField(default=False)
    voice = models.CharField(max_length=40, default=DEFAULT_VOICE)
    revision = models.PositiveIntegerField(default=0)
    membership_revision = models.PositiveIntegerField(default=0)
    participation_revision = models.PositiveIntegerField(default=0)
    result = models.JSONField(default=dict)
    sources = models.ManyToManyField(Contribution, related_name='+')
    usage = models.JSONField(default=dict)
    saved_entry = models.ForeignKey(Entry, null=True, on_delete=models.SET_NULL, related_name='+')

    def save(self, *args, **kwargs):
        if self._state.adding and self.input_mode != 'practice':
            from .word_audio import policy
            chosen = policy(self.dictionary)
            if chosen:
                self.usage = {**self.usage, 'word_audio_policy':chosen}
        super().save(*args, **kwargs)


class CaptureSpeech(models.Model):
    capture = models.ForeignKey(PictureCapture, on_delete=models.CASCADE, related_name='speech')
    entry = models.ForeignKey(Entry, null=True, on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=12)  # feedback or vocabulary/sentence audio
    status = models.CharField(max_length=12, default='waiting')
    text = models.CharField(max_length=255)
    meaning = models.CharField(max_length=1000, blank=True)
    language = models.CharField(max_length=80)
    text_id = models.PositiveBigIntegerField(null=True)
    meaning_id = models.PositiveBigIntegerField(null=True)
    file_path = models.CharField(max_length=200, blank=True)  # feedback only
    report = models.JSONField(default=dict)
    contribution = models.ForeignKey(Contribution, null=True, on_delete=models.SET_NULL, related_name='+')


class SentenceWord(models.Model):
    sentence_text = models.ForeignKey(Contribution, on_delete=models.CASCADE, related_name='sentence_words')
    word_entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='sentence_uses')
    word_text = models.ForeignKey(Contribution, on_delete=models.PROTECT, related_name='+')
    surface = models.CharField(max_length=100)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['sentence_text', 'word_entry'], name='cd_sentence_word_unique')]


class AttentionReport(models.Model):
    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='attention_reports')
    note = models.OneToOneField(Contribution, on_delete=models.CASCADE, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    resolved_at = models.DateTimeField(null=True)


class LanguageCheck(models.Model):
    """Check applies to these exact revisions, never silently to later edits."""
    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='language_checks')
    text = models.ForeignKey(Contribution, on_delete=models.CASCADE, related_name='+')
    meaning = models.ForeignKey(Contribution, null=True, on_delete=models.CASCADE, related_name='+')
    checked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)


class VocabularyState(models.Model):
    """Acceptance applies to exact sentence/image/language revisions."""
    sentence = models.OneToOneField(Entry, on_delete=models.CASCADE, related_name='vocabulary_state')
    snapshot = models.JSONField(default=dict)
    words = models.JSONField(default=list)
    recipe = models.CharField(max_length=80)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    accepted_at = models.DateTimeField(default=timezone.now)


class PortSpeech(models.Model):
    """One durable speech claim per shared word revision in a vocabulary run."""
    run = models.ForeignKey(PortRun, on_delete=models.CASCADE, related_name='speech')
    item = models.ForeignKey(PortItem, on_delete=models.CASCADE, related_name='speech')
    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name='+')
    text = models.ForeignKey(Contribution, on_delete=models.PROTECT, related_name='+')
    meaning = models.ForeignKey(Contribution, null=True, on_delete=models.PROTECT, related_name='+')
    status = models.CharField(max_length=16, default='waiting', db_index=True)
    started_at = models.DateTimeField(null=True)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    report = models.JSONField(default=dict)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['run','entry','text'], name='cd_port_shared_speech')]
