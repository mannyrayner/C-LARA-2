from django.http import HttpResponseNotFound
from django.urls import path
from .urls import urlpatterns as normal_patterns
from community_dictionary.staging_review_fixture import fixture as review_fixture


urlpatterns = [
    path('accounts/register/', lambda request: HttpResponseNotFound()),
    path('community-dictionaries/staging-review-fixture/', review_fixture,
         name='staging-review-fixture'),
] + normal_patterns
