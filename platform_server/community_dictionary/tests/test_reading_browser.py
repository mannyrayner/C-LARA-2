"""Keyboard navigation on real member and public reading pages."""
import importlib.util
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse

from community_dictionary import reading
from community_dictionary.models import Contribution, Dictionary, Entry
from community_dictionary.services import accept
from .test_workflow import recording


@skipUnless(importlib.util.find_spec('playwright'), 'Optional Chromium browser dependency is not installed')
class ReadingKeyboardBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        media_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(COMMUNITY_DICTIONARY_MEDIA_ROOT=media_root))
        self.owner = get_user_model().objects.create_user('reader')
        self.dictionary = Dictionary.objects.create(
            name='Keyboard reading fixture', language='English', owner=self.owner,
            public_browsing_enabled=True,
        )
        self.entries = []
        for text in ['Opening passage', 'Middle passage', 'Final passage']:
            entry = Entry.objects.create(dictionary=self.dictionary, created_by=self.owner, entry_type='sentence')
            accept(Contribution.objects.create(entry=entry, author=self.owner, kind='text', text_field='word', word=text), self.owner)
            entry.refresh_from_db()
            self.entries.append(entry)
        reading.save_sequence(self.dictionary, self.owner, self.dictionary.reading_revision, 'Keyboard story', self.entries)
        (media_root / 'reading.wav').write_bytes(recording().read())
        Contribution.objects.create(entry=self.entries[1], author=self.owner, controlled_by=self.owner,
            kind='audio', status='accepted', file_path='reading.wav', mime_type='audio/wav')

    def test_arrow_keys_move_between_passages_without_stealing_control_keys(self):
        from playwright.sync_api import expect, sync_playwright

        def arrow_is_unhandled(locator, key, **options):
            return locator.evaluate('''(element, options) => element.dispatchEvent(new KeyboardEvent('keydown', {
                bubbles: true, cancelable: true, ...options,
            }))''', {'key': key, **options})

        self.client.force_login(self.owner)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                for route in ['entry', 'public-entry']:
                    with self.subTest(route=route), browser.new_context() as context:
                        if route == 'entry':
                            context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                                'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url}])
                        opening, middle, ending = [self.live_server_url + reverse('community_dictionary:' + route,
                            args=[self.dictionary.pk, entry.pk]) for entry in self.entries]
                        page = context.new_page()
                        page.goto(opening)
                        expect(page.locator('[aria-keyshortcuts="ArrowRight"]')).to_have_count(1)
                        self.assertTrue(arrow_is_unhandled(page.locator('body'), 'ArrowLeft'))
                        page.keyboard.press('ArrowRight')
                        page.wait_for_url(middle, wait_until='domcontentloaded')

                        for selector in ['#reading-page-number', '.reading-audio audio', '.reading-audio [data-word-listen]']:
                            self.assertTrue(arrow_is_unhandled(page.locator(selector), 'ArrowRight'))
                        for modifier in ['altKey', 'ctrlKey', 'metaKey', 'shiftKey', 'repeat', 'isComposing']:
                            self.assertTrue(arrow_is_unhandled(page.locator('body'), 'ArrowRight', **{modifier: True}))
                        page.keyboard.press('ArrowRight')
                        page.wait_for_url(ending, wait_until='domcontentloaded')

                        expect(page.locator('[aria-keyshortcuts="ArrowLeft"]')).to_have_count(1)
                        self.assertTrue(arrow_is_unhandled(page.locator('body'), 'ArrowRight'))
                        page.keyboard.press('ArrowLeft')
                        page.wait_for_url(middle, wait_until='domcontentloaded')
                        page.keyboard.press('ArrowLeft')
                        page.wait_for_url(opening, wait_until='domcontentloaded')
            finally:
                browser.close()
