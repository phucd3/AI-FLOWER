"""Community opt-in cannot change LIVE/Academic capabilities."""
import pytest
from pydantic import ValidationError
from app.config import Settings,settings
from app.main import storefront_mode
from test_commercial_runtime import commercial_settings


def test_community_defaults_closed_and_allows_only_explicit_test_profile():
    assert not commercial_settings().marketplace_community_enabled
    assert commercial_settings(marketplace_community_enabled=True).marketplace_community_enabled


@pytest.mark.parametrize('changes',[{'commercial_data_mode':'LIVE'},{'commercial_operational_guard_enabled':True},{'recovery_mode':True}])
def test_community_rejects_nonqualified_commercial_profile(changes):
    with pytest.raises(ValidationError,match='isolated Commercial TEST'):
        commercial_settings(marketplace_community_enabled=True,**changes)


@pytest.mark.parametrize('profile',['test','academic_demo','dev'])
def test_community_rejects_general_or_academic_profile(profile):
    with pytest.raises(ValidationError,match='isolated Commercial TEST'):
        if profile=='academic_demo':commercial_settings(app_env=profile,marketplace_community_enabled=True)
        else:Settings(_env_file=None,app_env=profile,database_url='sqlite:///:memory:',marketplace_community_enabled=True)


def test_storefront_capability_never_leaks_into_live_or_academic(monkeypatch):
    monkeypatch.setattr(settings,'marketplace_community_enabled',True)
    monkeypatch.setattr(settings,'app_env','commercial_live');monkeypatch.setattr(settings,'commercial_data_mode','TEST')
    monkeypatch.setattr(settings,'commercial_operational_guard_enabled',False);monkeypatch.setattr(settings,'recovery_mode',False)
    assert storefront_mode()['community_enabled'] is True
    monkeypatch.setattr(settings,'commercial_data_mode','LIVE');assert storefront_mode()['community_enabled'] is False
    monkeypatch.setattr(settings,'app_env','academic_demo');assert storefront_mode()['community_enabled'] is False
