"""A visitor preview must never look like the person's privileged member view."""
from django.test import Client, TestCase
from django.urls import reverse

from community_dictionary.localisation import UI_COOKIE
from community_dictionary.models import Membership, Participation
from . import test_workflow as workflow


class DictionaryViewTests(TestCase):
    setUp = workflow.WorkflowTests.setUp

    def url(self, name):
        return reverse('community_dictionary:' + name, args=[self.dictionary.pk])

    def banner(self, response):
        self.assertEqual(response.status_code, 200)
        return response.content.decode().split('<aside class="dictionary-view', 1)[1].split('</aside>', 1)[0]

    def publish(self):
        self.dictionary.public_browsing_enabled = True
        self.dictionary.save()

    def test_every_member_role_is_named_on_dictionary_and_practice_pages(self):
        for user, role in [(self.owner, 'Owner'), (self.member, 'Member'),
                           (self.member, 'Editor'), (self.member, 'Coordinator'),
                           (self.member, 'Co-owner')]:
            if user != self.owner:
                Membership.objects.filter(dictionary=self.dictionary, user=user).update(
                    role={'Member': 'member', 'Editor': 'editor', 'Coordinator': 'coordinator', 'Co-owner': 'co_owner'}[role])
            self.client.force_login(user)
            for page in ['dictionary', 'practice']:
                with self.subTest(role=role, page=page):
                    banner = self.banner(self.client.get(self.url(page)))
                    self.assertIn('<strong>Member view</strong>', banner)
                    self.assertIn(' · ' + role, banner)
                    self.assertNotIn('Switch to visitor view', banner)  # Still private.

    def test_owner_public_preview_is_clearly_visitor_and_returns_to_member_practice(self):
        self.publish()
        self.client.force_login(self.owner)
        response = self.client.get(self.url('public-practice'), {'category': 'Sea & sky'})
        banner = self.banner(response)
        self.assertIn('<strong>Visitor view</strong>', banner)
        self.assertNotIn(' · Owner', banner)
        self.assertIn('Switch to member view', banner)
        self.assertIn(self.url('practice') + '?category=Sea+%26+sky', banner)
        member = self.client.get(self.url('practice'), {'category': 'Sea & sky'})
        self.assertIn(self.url('public-practice') + '?category=Sea+%26+sky', self.banner(member))

    def test_guests_outsiders_and_unaccepted_or_inactive_members_get_no_member_switch(self):
        self.publish()
        guest = Client()
        clients = [guest]
        for user in [self.outsider, self.member]:
            client = Client(); client.force_login(user); clients.append(client)
        for accepted, status in [(False, 'invited'), (True, 'inactive')]:
            Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(accepted=accepted, status=status)
            for client in clients:
                banner = self.banner(client.get(self.url('public-practice')))
                self.assertIn('<strong>Visitor view</strong>', banner)
                self.assertNotIn('Switch to member view', banner)
        Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(accepted=True, status='active')
        Participation.objects.create(dictionary=self.dictionary, user=self.member, withdrawn=True)
        self.assertNotIn('Switch to member view', self.banner(clients[-1].get(self.url('public-practice'))))

    def test_switch_keeps_browse_filters_without_carrying_unrelated_parameters(self):
        self.publish()
        response = self.client.get(self.url('public-dictionary'), {'view': 'words', 'q': 'cat', 'unrelated': 'omit-this'})
        banner = self.banner(response)
        self.assertIn(self.url('dictionary') + '?view=words&amp;q=cat', banner)
        self.assertNotIn('omit-this', banner)

    def test_banner_is_translated_in_french_and_slovak(self):
        self.publish()
        for language, visitor, member, role, action in [
            ('fr', 'Vue visiteur', 'Vue membre', 'Membre', 'Passer à la vue membre'),
            ('sk', 'Zobrazenie pre návštevníkov', 'Zobrazenie pre členov', 'Člen', 'Prejsť na zobrazenie pre členov'),
        ]:
            self.client.cookies[UI_COOKIE] = language
            self.assertIn(visitor, self.banner(self.client.get(self.url('public-practice'))))
            self.assertIn(action, self.banner(self.client.get(self.url('public-practice'))))
            banner = self.banner(self.client.get(self.url('practice')))
            self.assertIn(member, banner)
            self.assertIn(' · ' + role, banner)

    def test_members_see_sharing_status_and_explanation_while_owner_roles_keep_controls(self):
        self.dictionary.discoverable = True
        self.dictionary.save()
        settings = self.url('settings')
        discovery_action = 'action="' + self.url('discovery-setting') + '"'
        public_action = 'action="' + self.url('public-access') + '"'
        explanation = 'Only owners and co-owners can change discoverability and public browsing.'
        for role in ['member', 'editor', 'coordinator']:
            Membership.objects.filter(dictionary=self.dictionary, user=self.member).update(role=role)
            response = self.client.get(settings)
            self.assertContains(response, explanation)
            self.assertContains(response, 'On — listed in Find dictionaries')
            self.assertContains(response, 'Off — members only')
            self.assertNotContains(response, discovery_action)
            self.assertNotContains(response, public_action)
        for user in [self.owner, self.member]:
            if user == self.member:
                Membership.objects.filter(dictionary=self.dictionary, user=user).update(role='co_owner')
            self.client.force_login(user)
            response = self.client.get(settings)
            self.assertContains(response, discovery_action)
            self.assertContains(response, public_action)
            self.assertNotContains(response, explanation)
