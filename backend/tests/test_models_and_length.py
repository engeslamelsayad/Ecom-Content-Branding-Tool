"""Latest models everywhere, and outputs short enough to be cheap."""
from app import llm, prompting
from app.config import settings
from app.modules import ALL_MODULES, CONTENT, get_module, word_budget


def test_routing_lands_on_the_latest_models_even_from_old_settings(monkeypatch):
    monkeypatch.setattr(settings, 'model_deep', 'claude-opus-5')     # a pinned env var
    monkeypatch.setattr(settings, 'model_fast', 'claude-sonnet-5')
    assert llm.model_for('deep') == 'claude-opus-5-5'
    assert llm.model_for('fast') == 'claude-sonnet-5-5'
    # An old run's saved override follows its model to the successor.
    assert llm.model_for('deep', 'claude-sonnet-5') == 'claude-sonnet-5-5'
    assert llm.model_for('fast', 'not-a-model') == 'claude-sonnet-5-5'
    assert set(llm.PRICING) == {'claude-opus-5-5', 'claude-sonnet-5-5'}


def test_cost_uses_each_models_own_rates():
    million = 1_000_000
    assert llm.Usage(model='claude-opus-5-5', input_tokens=million).cost_usd == 4.0
    assert llm.Usage(model='claude-opus-5-5', output_tokens=million).cost_usd == 20.0
    # Cache reads are 0.05x on the 5.5 models: $0.20 and $0.10 per million.
    assert round(llm.Usage(model='claude-opus-5-5', cache_read_tokens=million).cost_usd, 4) == 0.2
    assert round(llm.Usage(model='claude-sonnet-5-5', cache_read_tokens=million).cost_usd, 4) == 0.1
    # A refusal fallback can serve an older model; it is costed at its own price.
    assert llm.Usage(model='claude-opus-5', output_tokens=million).cost_usd == 25.0
    assert round(llm.Usage(model='claude-opus-5', cache_read_tokens=million).cost_usd, 4) == 0.5
    assert llm.Usage(model='unknown', output_tokens=million).cost_usd == 20.0


def test_requests_always_send_effort_and_never_disable_thinking():
    params = llm.Request(skill_text='s', context_text='c', task='t', model='claude-opus-5-5').build()
    assert params['output_config'] == {'effort': 'medium'}
    assert params['thinking']['type'] == 'adaptive'
    assert not {'temperature', 'top_p', 'top_k', 'tool_choice'} & set(params)


def test_effort_is_kept_low_where_writing_does_not_need_more():
    for module in ALL_MODULES:
        assert module.effort in ('medium', 'high'), module.key
        if module.tab == CONTENT:
            assert module.effort == 'medium', module.key


def test_every_request_carries_a_binding_length_budget():
    hooks = get_module('hooks')
    task = prompting.build_task(hooks, {'product': 'ERASE'})
    assert '## Length (binding)' in task
    assert f'Keep the whole deliverable under about {word_budget(hooks)} words' in task
    assert task.index('## Length (binding)') < task.index('Begin the deliverable now.')

    plan = get_module('full_plan')
    section = prompting.build_task(plan, {}, plan.sections[0][1])
    assert f'Keep this section under about {word_budget(plan)} words' in section
    assert 'in full depth' not in section

    assert all(word_budget(m) <= 1500 for m in ALL_MODULES if m.tab == CONTENT)
    assert 'Never truncate' not in prompting.OPERATING_RULES
    assert 'length\n   budget in the REQUEST is binding' in prompting.OPERATING_RULES


def test_the_teardown_is_one_script_and_capped_tables():
    text = get_module('competitor_video').instructions
    assert 'One complete script' in text and 'two complete scripts' not in text
    assert 'at most\neight rows' in text and 'at most seven rows' in text
    assert '## 11.' not in text and '## 10. خطة الاختبار' in text


async def test_catalog_offers_only_the_latest_models_and_accepts_old_ids(env):
    api = env['api']
    catalog = (await api.get('/api/catalog')).json()
    assert [m['id'] for m in catalog['models']] == ['claude-opus-5-5', 'claude-sonnet-5-5']
    assert catalog['defaults'] == {'deep': 'claude-opus-5-5', 'fast': 'claude-sonnet-5-5'}
    # A browser still holding the old bundle sends an old id; it is not refused.
    response = await api.post('/api/runs', json={
        'brand_id': env['brand'], 'module_key': 'hooks', 'model': 'claude-opus-5',
        'inputs': {'product': 'ERASE'}})
    assert response.status_code == 201, response.text
    bad = await api.post('/api/runs', json={
        'brand_id': env['brand'], 'module_key': 'hooks', 'model': 'gpt-x', 'inputs': {}})
    assert bad.status_code == 422
