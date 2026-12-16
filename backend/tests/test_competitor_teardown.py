import subprocess

import pytest
from sqlalchemy import select

from app import llm, media, patterns, runner
from app.config import settings
from app.db import SessionLocal
from app.media_providers import OpenAIProvider
from app.models import Run, RunWorkflow, UsageEvent
from app.modules import COMPONENT_CATEGORIES, REVIEW_MODULES, get_module


@pytest.fixture(autouse=True)
def roomy_queue(monkeypatch):
    monkeypatch.setattr(settings, 'max_concurrent_runs', 50)


def make_video(path, audio=True):
    """Three 2-second shots (red, blue, green); the sound drops out during the blue one."""
    colours = [f'color=c={c}:s=360x640:d=2:r=25' for c in ('red', 'blue', 'green')]
    args = ['ffmpeg', '-nostdin', '-loglevel', 'error', '-y']
    for c in colours:
        args += ['-f', 'lavfi', '-i', c]
    graph = '[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]'
    maps = ['-map', '[v]']
    if audio:
        args += ['-f', 'lavfi', '-i', 'sine=f=440:d=2', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono',
                 '-f', 'lavfi', '-i', 'sine=f=660:d=2']
        graph += ';[4:a]atrim=0:2[q];[3:a][q][5:a]concat=n=3:v=0:a=1[a]'
        maps += ['-map', '[a]', '-shortest']
    subprocess.run(args + ['-filter_complex', graph, *maps, str(path)], check=True)
    return path


# --- The module ------------------------------------------------------------
def test_the_teardown_sits_with_the_reviews_and_guards_its_inputs():
    module = get_module('competitor_video')
    assert module in REVIEW_MODULES and module.kind == 'review' and module.tier == 'deep'
    fields = {f.name: f for f in module.fields}
    assert fields['video'].required and fields['video'].type == 'file'
    assert fields['own_video'].type == 'file' and not fields['own_video'].required
    assert fields['evidence'].assist == 'none'      # what the ad achieved is observed, never guessed
    assert fields['competitor'].assist == 'extract'
    for category in COMPONENT_CATEGORIES:
        assert category in module.instructions
    for rule in ('MEASURED BY CODE', 'Never invent views', 'Never take their words', '"components"'):
        assert rule in module.instructions, rule


# --- Measuring the video ---------------------------------------------------
def test_probe_measures_cuts_aspect_and_silence(tmp_path):
    profile = media.probe_video(make_video(tmp_path / 'ad.mp4'))
    assert profile.duration == pytest.approx(6.0, abs=0.1)
    assert (profile.width, profile.height) == (360, 640)
    assert profile.cuts == [2.0, 4.0]
    assert profile.has_audio and profile.silences == [(2.0, 4.0)]
    block = media.describe_profile(profile, 'COMPETITOR VIDEO')
    assert '(9:16)' in block and 'Shots: 3 (2 cuts)' in block and 'Cut times: 2.0s, 4.0s' in block
    assert 'Silent stretches (2.0s in total): 2.0-4.0s' in block

    silent = media.probe_video(make_video(tmp_path / 'silent.mp4', audio=False))
    assert not silent.has_audio and 'NO audio track' in media.describe_profile(silent, 'X')


def test_phone_footage_stored_sideways_reads_as_portrait(tmp_path):
    land, turned = tmp_path / 'land.mp4', tmp_path / 'turned.mp4'
    subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    'color=c=red:s=640x360:d=1:r=25', '-c:v', 'libx264', str(land)], check=True)
    made = subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-y', '-display_rotation', '90',
                           '-i', str(land), '-c', 'copy', str(turned)])
    if made.returncode:
        pytest.skip('this ffmpeg cannot write rotation metadata')
    profile = media.probe_video(turned)
    assert (profile.width, profile.height) == (360, 640)


def test_frames_follow_the_edit_not_the_clock():
    P = media.VideoProfile
    cut_fast = media.teardown_timestamps(P(duration=30.0, cuts=[4.0, 4.6, 10.0, 22.0]), 20)
    assert cut_fast[:7] == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]      # the hook, densely
    for shot_middle in (4.3, 7.3, 16.0, 26.0):                      # every shot, even a 0.6s one
        assert shot_middle in cut_fast
    assert cut_fast[-1] == 29.6                                     # the end card
    busy = media.teardown_timestamps(P(duration=60.0, cuts=[i * 1.5 for i in range(1, 40)]), 20)
    assert len(busy) <= 20 and busy[-1] == 59.6
    assert len(media.teardown_timestamps(P(duration=6.0, cuts=[]), 20)) <= 10  # no padding a short clip


# --- A run, end to end -----------------------------------------------------
async def upload(api, brand, path):
    response = await api.post(f'/api/brands/{brand}/assets', data={'kind': 'video'},
                              files={'file': (path.name, path.read_bytes(), 'video/mp4')})
    assert response.status_code == 201, response.text
    return response.json()['id']


def capture(monkeypatch):
    seen = []

    async def stream(request):
        seen.append(request)
        yield llm.Chunk('text', 'تحليل\n```json\n{"total": 81, "formula": "هوك ألم ← ديمو", "components": []}\n```')
        yield llm.Chunk('usage', usage=llm.Usage(model=request.model, input_tokens=1, output_tokens=1))
    monkeypatch.setattr(llm, 'stream', stream)
    return seen


def transcriber(monkeypatch, key='sk-test', fail=False):
    calls = []

    async def provider_key(db, name):
        assert name == 'openai'
        return key

    async def transcribe(self, path):
        calls.append(path)
        if fail:
            raise RuntimeError('OpenAI down')
        return {'language': 'arabic', 'segments': [
            {'start': 0.0, 'end': 1.9, 'text': ' ريحة بيتك إيه دي؟ '},
            {'start': 4.0, 'end': 5.8, 'text': 'اطلبه دلوقتي'}]}, 'req_1'
    monkeypatch.setattr(runner, 'provider_key', provider_key)
    monkeypatch.setattr(OpenAIProvider, 'transcribe_segments', transcribe)
    return calls


async def start(api, brand, inputs):
    response = await api.post('/api/runs', json={'brand_id': brand, 'module_key': 'competitor_video',
                                                 'inputs': inputs})
    assert response.status_code == 201, response.text
    await runner.execute(response.json()['id'])
    return response.json()['id']


async def test_the_model_gets_measured_facts_frames_by_shot_and_the_timed_transcript(env, monkeypatch, tmp_path):
    api, brand = env['api'], env['brand']
    seen, calls = capture(monkeypatch), transcriber(monkeypatch)
    theirs = await upload(api, brand, make_video(tmp_path / 'theirs.mp4'))
    ours = await upload(api, brand, make_video(tmp_path / 'ours.mp4', audio=False))

    rid = await start(api, brand, {'video_asset_id': theirs, 'own_video_asset_id': ours,
                                   'competitor': 'Febreze', 'evidence': 'شغال من 40 يوم'})
    request = seen[0]
    context = request.context_text
    assert 'COMPETITOR VIDEO — MEASURED BY CODE' in context and 'Cut times: 2.0s, 4.0s' in context
    assert 'OUR VIDEO — MEASURED BY CODE' in context and 'NO audio track' in context
    assert '[0.0-1.9s] ريحة بيتك إيه دي؟' in context and 'language: arabic' in context
    assert 'شغال من 40 يوم' in request.task and 'Febreze' in request.task
    labels = request.image_labels
    assert any(label.startswith('[COMPETITOR FRAME @ 0.0s]') for label in labels)
    assert any(label.startswith('[OUR VIDEO FRAME') for label in labels)
    assert len(calls) == 1  # our silent video has nothing to transcribe

    async with SessionLocal() as db:
        run = await db.get(Run, rid)
        events = (await db.scalars(select(UsageEvent).where(UsageEvent.operation == 'transcription'))).all()
    assert run.status == 'done' and run.scores['formula'] == 'هوك ألم ← ديمو'
    assert '_own_video_path' in run.inputs
    assert [(e.provider, e.cost_usd, e.units) for e in events] == [('openai', None, 0.1)]

    # The same upload analysed again reuses its transcript instead of paying twice.
    await start(api, brand, {'video_asset_id': theirs})
    assert len(calls) == 1
    assert '[0.0-1.9s] ريحة بيتك إيه دي؟' in seen[1].context_text


async def test_without_a_transcript_the_spoken_track_is_declared_unknown(env, monkeypatch, tmp_path):
    api, brand = env['api'], env['brand']
    seen = capture(monkeypatch)
    calls = transcriber(monkeypatch, key='')
    video = await upload(api, brand, make_video(tmp_path / 'a.mp4'))
    await start(api, brand, {'video_asset_id': video})
    assert 'NOT transcribed (no transcription service connected)' in seen[0].context_text and not calls

    supplied = await upload(api, brand, make_video(tmp_path / 'b.mp4'))
    await start(api, brand, {'video_asset_id': supplied, 'transcript': 'إنت لسه بتستخدم معطر؟'})
    assert 'supplied by the operator' in seen[1].context_text and 'إنت لسه بتستخدم معطر؟' in seen[1].context_text


async def test_a_failed_transcription_never_fails_the_teardown(env, monkeypatch, tmp_path):
    api, brand = env['api'], env['brand']
    seen = capture(monkeypatch)
    transcriber(monkeypatch, fail=True)
    rid = await start(api, brand, {'video_asset_id': await upload(api, brand, make_video(tmp_path / 'a.mp4'))})
    assert 'NOT transcribed (transcription failed)' in seen[0].context_text
    async with SessionLocal() as db:
        assert (await db.get(Run, rid)).status == 'done'
        assert not (await db.scalars(select(UsageEvent).where(UsageEvent.operation == 'transcription'))).all()


async def test_the_competitor_video_is_required_and_the_second_video_is_this_tools_alone(env, tmp_path):
    api, brand = env['api'], env['brand']
    response = await api.post('/api/runs', json={'brand_id': brand, 'module_key': 'competitor_video', 'inputs': {}})
    assert response.status_code == 422
    video = await upload(api, brand, make_video(tmp_path / 'a.mp4', audio=False))
    response = await api.post('/api/runs', json={'brand_id': brand, 'module_key': 'review_video', 'inputs': {
        'video_asset_id': video, 'own_video_asset_id': video}})
    assert response.status_code == 422


# --- The pattern library ---------------------------------------------------
def test_pooling_counts_across_videos_and_drops_malformed_model_output():
    def teardown(rid, competitor, components, total=70):
        return patterns.Teardown(run_id=rid, title=rid, competitor=competitor, created_at='',
                                 approved=False, scores={'total': total, 'formula': f'f-{rid}',
                                                         'components': components})
    hook = {'name': 'ألم بالاسم', 'category': 'هوك كلامي', 'strength': 9, 'transferable': 'ينفع ينتقل'}
    pooled = patterns.pool([
        teardown('a', 'Febreze', [hook, {'name': 'ديمو', 'category': 'الديمو والإثبات', 'strength': 7}]),
        teardown('b', 'Glade', [dict(hook, strength=7), {'name': 'x', 'category': 'اختراع الموديل'},
                                'نص مش كائن', {'category': 'هوك بصري'}, {'name': 'y', 'strength': True}], 90),
        teardown('c', 'Febreze', 'not a list'),
    ])
    first = pooled['categories'][0]
    assert (first['category'], first['videos'], first['competitors']) == ('هوك كلامي', 2, 2)
    assert first['avg_strength'] == 8.0 and first['transferable'] == 2
    # Equal reach: the rated category outranks the unrated one.
    assert [c['category'] for c in pooled['categories']][1:] == ['الديمو والإثبات', patterns.OTHER]
    other = next(c for c in pooled['categories'] if c['category'] == patterns.OTHER)
    assert other['count'] == 2 and all(e['strength'] is None for e in other['examples'])
    assert pooled['videos'] == 3 and pooled['competitors'][0] == {'name': 'Febreze', 'videos': 2}
    assert [f['run_id'] for f in pooled['formulas']] == ['b', 'a', 'c']


async def test_the_pattern_endpoint_reads_only_this_brands_finished_teardowns(env):
    api, brand = env['api'], env['brand']
    component = {'name': 'هوك', 'category': 'هوك بصري', 'strength': 8}
    async with SessionLocal() as db:
        for owner, module, status, parent in ((brand, 'competitor_video', 'done', None),
                                              (brand, 'competitor_video', 'running', None),
                                              (brand, 'review_video', 'done', None),
                                              (env['other_brand'], 'competitor_video', 'done', None)):
            run = Run(brand_id=owner, module_key=module, title=module, status=status, parent_run_id=parent,
                      inputs={'competitor': 'Febreze'}, scores={'components': [component], 'formula': 'f'})
            db.add(run)
            await db.flush()
            db.add(RunWorkflow(run_id=run.id, status='approved'))
        await db.commit()
    data = (await api.get(f'/api/brands/{brand}/competitor-patterns')).json()
    assert data['videos'] == 1 and data['categories'][0]['videos'] == 1
    assert data['formulas'][0]['approved'] and data['competitors'] == [{'name': 'Febreze', 'videos': 1}]

    env['as_user']('other')
    assert (await api.get(f'/api/brands/{brand}/competitor-patterns')).status_code in (403, 404)
