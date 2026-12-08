from django.http import HttpResponseNotFound
from django.urls import path
from .urls import urlpatterns as normal_patterns
from community_dictionary.staging_review_fixture import fixture as review_fixture
from community_dictionary.simple_staging_fixture import fixture as simple_fixture


urlpatterns = [
    path('community-dictionaries/staging-simple-fixture/', simple_fixture, name='staging-simple-fixture'),
    path('accounts/register/', lambda request: HttpResponseNotFound()),
    path('community-dictionaries/staging-review-fixture/', review_fixture,
         name='staging-review-fixture'),
] + normal_patterns
