"""Real Chromium review of synthetic data, reusable before staging review.

This disposable-server test is not a staging deployment or human acceptance.
"""
import importlib.util
import os
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from community_dictionary import reading
from community_dictionary.models import Dictionary, Entry, Contribution
from community_dictionary.services import accept
from community_dictionary.simple_staging_fixture import prepare
from .test_workflow import recording


@skipUnless(importlib.util.find_spec('playwright'), 'Optional Chromium browser dependency is not installed')
class SimpleBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.config = override_settings(COMMUNITY_DICTIONARY_MEDIA_ROOT=Path(self.temp.name),
            PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'], OPENAI_API_KEY='')
        self.config.enable(); self.addCleanup(self.config.disable)
        self.owner = get_user_model().objects.create_user('staging-owner', password='disposable-browser-fixture')
        self.fixtures = prepare(self.owner)['fixtures']

    def test_mobile_historical_cost_correction_and_public_unavailable_state(self):
        from playwright.sync_api import sync_playwright, expect
        from community_dictionary.models import Event
        from community_dictionary.cost_records import COVERAGE
        self.owner.is_staff = True; self.owner.save()
        dictionary = Dictionary.objects.get(name='Staging presentation review: simple')
        Event.objects.filter(dictionary=dictionary, action=COVERAGE).delete()
        Event.objects.filter(dictionary=dictionary, action='accounting_reconciliation').delete()
        dictionary.statistics_public = True; dictionary.save()
        def url(name):
            return self.live_server_url + reverse('community_dictionary:' + name, args=[dictionary.pk])
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_context(viewport={'width':390,'height':844}).new_page()
                page.goto(self.live_server_url + reverse('community_dictionary:login'))
                page.locator('[name="username"]').fill('staging-owner')
                page.locator('[name="password"]').fill('disposable-browser-fixture')
                page.get_by_role('button', name='Log in', exact=True).click()
                page.goto(url('resource-information'))
                expect(page.locator('[data-statistic="api"]')).to_have_text('Cost not available')
                page.get_by_role('link', name='Reconcile historical costs', exact=True).click()
                page.get_by_label('Historical cost status').select_option('estimate')
                page.get_by_label('Historical API estimate (USD)').fill('111.3093')
                page.get_by_label('Requests started through (UTC)').fill(timezone.now().isoformat())
                page.get_by_label('Source and limitations').fill('Synthetic tranche record; approximate, not an invoice.')
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.get_by_role('button', name='Save historical reconciliation', exact=True).click()
                expect(page.locator('[data-statistic="api"]')).to_have_text('Approximately USD 111.31')
                visitor = browser.new_context(viewport={'width':390,'height':844}).new_page()
                visitor.goto(url('public-resource-information'))
                expect(visitor.get_by_text('Reconstructed API estimate', exact=True)).to_have_count(1)
                expect(visitor.get_by_role('link', name='Reconcile historical costs', exact=True)).to_have_count(0)
                self.assertTrue(visitor.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.goto(url('resource-reconciliation'))
                page.get_by_label('Historical cost status').select_option('unavailable')
                page.get_by_label('Requests started through (UTC)').fill(timezone.now().isoformat())
                page.get_by_label('Source and limitations').fill('Synthetic revision: insufficient evidence for a total.')
                page.get_by_role('button', name='Save historical reconciliation', exact=True).click()
                visitor.reload()
                expect(visitor.locator('[data-statistic="api"]')).to_have_text('Cost not available')
            finally:
                browser.close()
        self.assertEqual(Event.objects.filter(dictionary=dictionary, action='accounting_reconciliation').count(), 2)

    def test_mobile_collection_audio_contribution_and_reversible_mode(self):
        from playwright.sync_api import sync_playwright, expect
        def url(path): return self.live_server_url + path
        full = Dictionary.objects.get(name='Staging presentation review: full')
        before = list(Entry.objects.filter(dictionary=full).values())
        parts = list(Contribution.objects.filter(entry__dictionary=full).values())
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(viewport={'width':390,'height':844})
                page = context.new_page()
                page.goto(url(reverse('community_dictionary:login')))
                page.locator('[name="username"]').fill('staging-owner')
                page.locator('[name="password"]').fill('disposable-browser-fixture')
                page.get_by_role('button', name='Log in', exact=True).click()
                page.goto(url(self.fixtures['simple']['dictionary_url']))
                page.get_by_role('link', name='Resource information', exact=True).click()
                expect(page.get_by_role('heading', name='Resource information', exact=True)).to_have_count(1)
                expect(page.get_by_text('Visible only to owners and co-owners.', exact=True)).to_have_count(1)
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                sharing = page.get_by_label('Share resource information with people who can view this dictionary')
                sharing.check()
                page.get_by_role('button', name='Save information visibility', exact=True).click()
                expect(sharing).to_be_checked()
                viewer = browser.new_context(viewport={'width':390,'height':844}).new_page()
                viewer.goto(url(self.fixtures['simple']['public_url']))
                viewer.get_by_role('link', name='Resource information', exact=True).click()
                expect(viewer.get_by_role('heading', name='Resource information', exact=True)).to_have_count(1)
                expect(viewer.get_by_role('button', name='Save information visibility', exact=True)).to_have_count(0)
                sharing.uncheck()
                page.get_by_role('button', name='Save information visibility', exact=True).click()
                self.assertEqual(viewer.reload().status, 404)
                page.goto(url(self.fixtures['simple']['dictionary_url']))
                expect(page.locator('.simple-card')).to_have_count(2)
                expect(page.get_by_role('link', name='Sentences', exact=True)).to_have_count(0)
                expect(page.get_by_role('link', name='Start reading', exact=True)).to_have_count(0)
                card = page.locator('.simple-card').filter(has_text='Evening star')
                missing = page.locator('.simple-card').filter(has_text='The silver moon')
                placeholder = missing.get_by_text('No picture available', exact=True)
                # A page can fit the viewport while an overflow-hidden card clips
                # its text. Check the missing-image panel itself at phone width.
                self.assertTrue(placeholder.evaluate('e => { const s = getComputedStyle(e); return parseFloat(s.fontSize) <= 16 && e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight; }'))
                self.assertAlmostEqual(card.locator('.card-image').evaluate('e => e.getBoundingClientRect().height'),
                    missing.locator('.card-image').evaluate('e => e.getBoundingClientRect().height'), delta=1)
                image = card.locator('img').get_attribute('src')
                button = card.locator('[data-word-listen]')
                button.click(); expect(button).to_have_attribute('aria-pressed', 'true')
                button.click(); expect(button).to_have_attribute('aria-pressed', 'false')
                card.get_by_role('link').click()
                expect(page.locator('.entry-image')).to_have_attribute('src', image)
                expect(page.get_by_role('link', name='Word page →', exact=True)).to_have_count(0)
                page.get_by_role('link', name='Back to collection', exact=True).click()
                page.get_by_label('Search words, translations and meanings', exact=True).fill('silver')
                page.get_by_label('Category', exact=True).select_option('Titles')
                page.get_by_role('button', name='Search', exact=True).click()
                expect(page.locator('.simple-card')).to_have_count(1)
                page.locator('.simple-card').get_by_role('link').click()
                page.get_by_role('link', name='Back to collection', exact=True).click()
                expect(page.get_by_label('Search words, translations and meanings', exact=True)).to_have_value('silver')
                expect(page.get_by_label('Category', exact=True)).to_have_value('Titles')
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'))

                for mode in ('simple', 'full'):
                    page.goto(url(self.fixtures['full']['settings_url']))
                    page.get_by_label('Presentation').select_option(mode)
                    page.get_by_role('button', name='Save settings', exact=True).click()
                    page.goto(url(self.fixtures['full']['dictionary_url']) + '?view=sentences')
                    if mode == 'simple':
                        expect(page.locator('.simple-card')).to_have_count(2)
                        expect(page.get_by_text('A sentence stays in Full mode.', exact=True)).to_have_count(0)
                    else:
                        expect(page.get_by_role('link', name='Sentences', exact=True)).to_have_count(1)
                        expect(page.get_by_role('heading', name='A sentence stays in Full mode.', exact=True)).to_have_count(1)

                # Exercise the creation choice and ordinary no-sentence contribution.
                page.goto(url(reverse('community_dictionary:manage')))
                page.get_by_text('Create a dictionary', exact=True).click()
                form = page.locator('[data-dictionary-create]')
                form.get_by_label('Name').fill('Browser-created Simple dictionary')
                form.get_by_label('Language we are collecting').fill('English')
                form.get_by_label('Presentation').select_option('simple')
                for field in ('photo_ai_enabled','tts_enabled','image_generation_enabled','sentence_capture_enabled','automatic_word_images'):
                    form.locator('[name="' + field + '"]').uncheck()
                form.get_by_role('button', name='Create dictionary', exact=True).click()
                expect(page.locator('.simple-collection')).to_have_count(1)
                page.get_by_role('link', name='+ Contribute', exact=True).click()
                page.get_by_label('Word or expression').fill('Det sjunde inseglet')
                page.locator('[name="meaning"]').fill('The Seventh Seal')
                page.get_by_role('button', name='Save', exact=True).first.click()
                expect(page.get_by_role('heading', name='Det sjunde inseglet', exact=True)).to_have_count(1)
                expect(page.get_by_text('No recording available', exact=True)).to_have_count(1)
                expect(page.get_by_text('No picture available', exact=True)).to_have_count(1)

                visitor = browser.new_context(viewport={'width':390,'height':844}).new_page()
                visitor.goto(url(self.fixtures['simple']['public_url']))
                expect(visitor.locator('.simple-card')).to_have_count(2)
                expect(visitor.get_by_role('link', name='+ Contribute', exact=True)).to_have_count(0)
                response = visitor.goto(url(self.fixtures['full']['public_url']))
                self.assertEqual(response.status, 404)
                # Files are synthetic and kept only in the native CI artifact.
                output = os.environ.get('SIMPLE_BROWSER_SCREENSHOT')
                if output:
                    page.goto(url(self.fixtures['simple']['dictionary_url']))
                    page.screenshot(path=output, full_page=True)
            finally:
                browser.close()

        self.assertEqual(before, list(Entry.objects.filter(dictionary=full).values()))
        self.assertEqual(parts, list(Contribution.objects.filter(entry__dictionary=full).values()))
        created = Dictionary.objects.get(name='Browser-created Simple dictionary')
        self.assertTrue(created.is_simple)
        self.assertFalse(created.public_browsing_enabled or created.discoverable)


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
                for route, width in [('entry', 1280), ('public-entry', 390)]:
                    with self.subTest(route=route), browser.new_context(viewport={'width': width, 'height': 480}) as context:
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
                        page.wait_for_url(middle + '#reading-passage', wait_until='domcontentloaded')
                        listen = page.locator('#reading-passage [data-word-listen]')
                        expect(listen).to_be_visible()
                        offset = listen.evaluate('''control => {
                            const nav = document.querySelector('.dictionary-nav');
                            const headerBottom = getComputedStyle(nav).position === 'sticky' ? nav.getBoundingClientRect().bottom : 0;
                            return control.getBoundingClientRect().top - headerBottom;
                        }''')
                        self.assertGreaterEqual(offset, 0)
                        self.assertLessEqual(offset, 16)

                        for selector in ['#reading-page-number', '.reading-audio audio', '.reading-audio [data-word-listen]']:
                            self.assertTrue(arrow_is_unhandled(page.locator(selector), 'ArrowRight'))
                        for modifier in ['altKey', 'ctrlKey', 'metaKey', 'shiftKey', 'repeat', 'isComposing']:
                            self.assertTrue(arrow_is_unhandled(page.locator('body'), 'ArrowRight', **{modifier: True}))
                        page.keyboard.press('ArrowRight')
                        page.wait_for_url(ending + '#reading-passage', wait_until='domcontentloaded')

                        expect(page.locator('[aria-keyshortcuts="ArrowLeft"]')).to_have_count(1)
                        self.assertTrue(arrow_is_unhandled(page.locator('body'), 'ArrowRight'))
                        page.keyboard.press('ArrowLeft')
                        page.wait_for_url(middle + '#reading-passage', wait_until='domcontentloaded')
                        page.keyboard.press('ArrowLeft')
                        page.wait_for_url(opening + '#reading-passage', wait_until='domcontentloaded')
            finally:
                browser.close()
