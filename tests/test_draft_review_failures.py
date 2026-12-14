"""Provider failures do not become repeated attempts or opaque draft errors."""
import pytest

from standard_knowledge_service_v2.application.draft_consistency import review_drafts
from standard_knowledge_service_v2.decomposition.model_errors import MESSAGES, ModelCallError
from test_draft_consistency_review import Client, draft, profiles, reply, cited_pipeline


@pytest.mark.parametrize('code', ['missing_api_key', 'authentication_failed',
    'network_permission_denied', 'rate_limited', 'http_error', 'review_limit_reached'])
def test_permanent_or_delayed_provider_errors_stop_after_one_attempt(code):
    client = Client([ModelCallError(code)] * 3)
    kept, report = review_drafts(client, '设置为120kW', {}, [draft()], profiles(), reserve=1)
    assert not kept and len(client.calls) == 1
    assert report['reason_code'] == code and report['reason'] == MESSAGES[code]


@pytest.mark.parametrize('code', ['network_timeout', 'network_error', 'provider_unavailable'])
def test_transient_failure_can_recover_without_losing_verified_parameters(code):
    client = Client([ModelCallError(code), reply()])
    kept, report = review_drafts(client, '设置为120kW', {}, [draft()], profiles(), reserve=1)
    assert report['status'] == 'corrected' and len(client.calls) == 2
    assert kept[0]['parameters'] == {'power_kw': 120}


def test_terminal_provider_failure_is_visible_and_does_not_remove_an_independent_task(monkeypatch):
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    app, params, before, query, client = cited_pipeline(monkeypatch)
    original = client.complete
    def complete(system, user):
        if 'DRAFT_CONSISTENCY_REVIEW' in system:
            raise ModelCallError('authentication_failed')
        return original(system, user)
    client.complete = complete
    data = app.analyze(AnalysisRequest(query, parameters=params)).data
    assert data['draft_consistency']['reason_code'] == 'authentication_failed'
    assert data['draft_consistency']['calls'] == 1
    assert MESSAGES['authentication_failed'] in data['answer']['text']
    assert len(app.simulation_runtime._sessions[before['session_id']].commands) == 1
