"""Executes a module run in the background and streams it to whoever is watching.

A run outlives the HTTP request that started it: the browser tab can be closed
and reopened, and a 13-module plan keeps writing. Subscribers attach to a live
buffer; late joiners get everything already produced, then follow along.

Single-instance by design -- the buffer lives in this process. Scaling past one
worker would mean moving the broker to Redis; the persisted Run row is already
the durable record either way.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from . import llm, media, prompting, transcribe
from .db import SessionLocal
from .models import Brand, Product, Run, RunRevision, RunWorkflow, UsageEvent
from .config import settings
from .integrations import provider_key
from .media_providers import OpenAIProvider
from .modules import Module, get_module
from .skill_engine import registry

log = logging.getLogger(__name__)

SCORE_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)
SECTION_MARKER = re.compile(r"<!--section:[^>]*-->")


@dataclass
class RunStream:
    chunks: list[dict] = field(default_factory=list)
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    done: bool = False

    def publish(self, event: dict) -> None:
        self.chunks.append(event)
        for queue in list(self.subscribers):
            queue.put_nowait(event)

    def finish(self) -> None:
        self.done = True
        for queue in list(self.subscribers):
            queue.put_nowait({"type": "end"})


class Broker:
    def __init__(self) -> None:
        self._streams: dict[str, RunStream] = {}

    def open(self, run_id: str) -> RunStream:
        stream = RunStream()
        self._streams[run_id] = stream
        return stream

    def get(self, run_id: str) -> RunStream | None:
        return self._streams.get(run_id)

    def drop(self, run_id: str) -> None:
        self._streams.pop(run_id, None)


broker = Broker()


# ---------------------------------------------------------------------------
# Asset preparation for the review modules
# ---------------------------------------------------------------------------
async def _prepare_assets(module: Module, inputs: dict, brand_id: str, stream: RunStream,
                          run_id: str = "", user_id: str | None = None
                          ) -> tuple[list[media.PreparedImage], str]:
    """Returns the images to attach plus any extra text context."""
    if module.kind != "review":
        return [], ""

    if module.key == "competitor_video":
        return await _prepare_teardown(inputs, brand_id, stream, run_id, user_id)

    if module.key == "review_static":
        path = inputs.get("_image_path")
        if not path:
            raise ValueError("لازم ترفع صورة الإعلان.")
        return [media.prepare_image(media.Path(path), "[STATIC AD CREATIVE]")], ""

    if module.key == "review_video":
        path = inputs.get("_video_path")
        if not path:
            raise ValueError("لازم ترفع ملف الفيديو.")
        stream.publish({"type": "status", "text": "بستخرج فريمات من الفيديو…"})
        frames = await asyncio.to_thread(media.extract_frames, media.Path(path))
        images = media.frames_to_images(frames)
        stamps = ", ".join(f"{ts:.1f}s" for ts, _ in frames)
        extra = f"## Frames supplied\nSampled at: {stamps}\n"
        if transcript := inputs.get("transcript"):
            extra += f"\n## Script / transcript supplied\n{transcript}\n"
        else:
            extra += "\nNo transcript was supplied — judge the visual track only and say so.\n"
        return images, extra

    if module.key == "review_landing":
        url = (inputs.get("url") or "").strip()
        if not url:
            raise ValueError("لازم تحط رابط الصفحة.")
        stream.publish({"type": "status", "text": "بفتح الصفحة وباخد لقطة كاملة…"})
        capture = await media.capture_page(url, brand_id)
        images = await asyncio.to_thread(media.slice_tall_screenshot, capture.screenshot)
        extra = (
            f"## Page captured\n- URL: {capture.final_url}\n- Title: {capture.title}\n\n"
            f"## Extracted page copy\n```\n{capture.text}\n```\n"
        )
        return images, extra

    return [], ""


TEARDOWN_FRAMES = 20     # the competitor video: hook, every shot, the end card
COMPARISON_FRAMES = 10   # our own video, when supplied for the gap analysis


async def _prepare_teardown(inputs: dict, brand_id: str, stream: RunStream, run_id: str,
                            user_id: str | None) -> tuple[list[media.PreparedImage], str]:
    """Measure each video, sample it by shot, and map its sound and what is said."""
    if not inputs.get("_video_path"):
        raise ValueError("لازم ترفع فيديو المنافس.")
    images: list[media.PreparedImage] = []
    blocks: list[str] = []
    for source, key, limit, supplied, voice, name in (
        ("COMPETITOR", "_video_path", TEARDOWN_FRAMES, inputs.get("transcript"),
         inputs.get("_audio_path"), "فيديو المنافس"),
        ("OUR VIDEO", "_own_video_path", COMPARISON_FRAMES, None, None, "فيديو عندنا"),
    ):
        if not inputs.get(key):
            continue
        video = media.Path(inputs[key])
        stream.publish({"type": "status", "text": f"بقيس القطعات والإيقاع والصوت في {name}…"})
        profile = await asyncio.to_thread(media.probe_video, video)
        frames = await asyncio.to_thread(media.extract_frames, video, None,
                                         media.teardown_timestamps(profile, limit))
        images += media.frames_to_images(frames, source)
        block = media.describe_profile(profile, f"{source} VIDEO" if source == "COMPETITOR" else source)
        block += "- Frames supplied at: " + ", ".join(f"{ts:.1f}s" for ts, _ in frames) + "\n"
        block += await _sound(video, profile, voice, supplied, source, name,
                              brand_id, stream, run_id, user_id)
        blocks.append(block)
    return images, "\n".join(blocks)


async def _sound(video: media.Path, profile: media.VideoProfile, voice: str | None,
                 supplied: str | None, source: str, name: str, brand_id: str,
                 stream: RunStream, run_id: str, user_id: str | None) -> str:
    """The sound map and what is said. Never blocks the teardown."""
    track, note, audio = video, "", None
    if voice:
        try:
            audio = await asyncio.to_thread(media.probe_audio, media.Path(voice))
            track = media.Path(voice)
            note = ("\nSound source: a separate audio file the operator uploaded for this video. "
                    "Its timestamps match the video's only if it is the full soundtrack.\n")
        except Exception as exc:
            log.warning("uploaded audio %s unreadable: %s", voice, exc)
            stream.publish({"type": "status", "text": "ملف الصوت اللي رفعته مش مقروء، فهستخدم صوت "
                                                      "الفيديو نفسه."})
    if audio is None:
        if not profile.has_audio:
            return "\n### What is said\nThe file has no audio track.\n"
        try:
            audio = await asyncio.to_thread(media.probe_audio, video)
        except Exception as exc:  # the map is an enrichment, never a reason to stop
            log.warning("audio map of %s failed: %s", video.name, exc)
    duration = audio.duration if audio else profile.duration
    spoken, speech = await _speech(track, duration, supplied, name, brand_id, stream, run_id, user_id)
    return note + spoken + ("\n" + media.describe_audio(audio, speech, source) if audio else "")


async def _speech(track: media.Path, duration: float, supplied: str | None, name: str,
                  brand_id: str, stream: RunStream, run_id: str,
                  user_id: str | None) -> tuple[str, list[tuple[float, float]] | None]:
    """What is said, with timestamps where possible, and the spans that hold speech."""
    if supplied and supplied.strip():
        return f"\n### What is said (supplied by the operator)\n{supplied.strip()}\n", None
    # Saved beside the upload, so a resumed or repeated run never pays for it twice.
    cached = track.with_name(f"{track.stem}_transcript.json")
    if cached.is_file():
        transcript = json.loads(cached.read_text(encoding="utf-8"))
    else:
        transcript = await _transcribe(track, duration, name, brand_id, stream, run_id, user_id)
        if transcript is None:
            return ("\n### What is said\nNOT transcribed: the spoken track is UNKNOWN. Say so, and "
                    "do not guess at a voiceover or a spoken hook.\n", None)
        cached.write_text(json.dumps(transcript, ensure_ascii=False), encoding="utf-8")
    segments = [(float(seg.get("start", 0)), float(seg.get("end", 0)), str(seg.get("text", "")).strip())
                for seg in transcript.get("segments") or [] if str(seg.get("text", "")).strip()]
    speech = [(a, b) for a, b, _ in segments]
    if not segments:
        return ("\n### What is said\nTranscribed, and no speech was found: the audio is music or "
                "sound only.\n", speech)
    language = transcript.get("language") or "unknown"
    confidence = transcript.get("language_probability")
    if isinstance(confidence, (int, float)) and confidence < 0.5:
        # An unsure detection can write Arabic speech phonetically in Latin letters.
        language += (f" — detected with only {confidence:.0%} confidence: if the lines read like "
                     "Arabic in Latin letters, read them as the Arabic they spell")
    return (f"\n### What is said (auto-transcribed, language: {language}; check names and numbers, "
            "a transcription can mishear them)\n"
            + "\n".join(f"[{a:.1f}-{b:.1f}s] {text}" for a, b, text in segments) + "\n", speech)


async def _transcribe(track: media.Path, duration: float, name: str, brand_id: str,
                      stream: RunStream, run_id: str, user_id: str | None) -> dict | None:
    """OpenAI when it is connected; otherwise, or if it fails, our own server."""
    async with SessionLocal() as db:
        key = await provider_key(db, "openai")
    if key:
        stream.publish({"type": "status", "text": f"بفرّغ الكلام في {name} بالتوقيت…"})
        try:
            audio = await asyncio.to_thread(media.extract_audio, track)
            if audio is None:
                raise ValueError("تعذّر استخراج الصوت")
            transcript, _ = await OpenAIProvider(key).transcribe_segments(audio)
        except Exception as exc:
            log.warning("OpenAI transcription of %s failed: %s", track.name, exc)
            stream.publish({"type": "status", "text": "تفريغ OpenAI فشل، هجرّب التفريغ على السيرفر."})
        else:
            async with SessionLocal() as db:
                brand = await db.get(Brand, brand_id)
                # Whisper bills by the minute; the provider returns no price, so none is invented.
                db.add(UsageEvent(brand_id=brand_id, client_id=brand.client_id, user_id=user_id,
                                  operation="transcription", reference_id=run_id, provider="openai",
                                  model="whisper-1", cost_usd=None, units=round(duration / 60, 2)))
                await db.commit()
            return transcript
    if not transcribe.available():
        stream.publish({"type": "status", "text": f"مفيش محرك تفريغ متاح، فالكلام في {name} مش هيتفرّغ. "
                                                  "لو عايز تحليل الكلام اكتبه في خانته."})
        return None
    if not transcribe.is_downloaded():
        stream.publish({"type": "status", "text": "أول مرة: بنزّل محرك التفريغ على السيرفر "
                                                  "(حوالي 1.6GB، مرة واحدة بس)…"})
    stream.publish({"type": "status", "text": f"بفرّغ الكلام في {name} على السيرفر "
                                              "(بياخد تقريبًا قد مدة الفيديو)…"})
    try:
        return await asyncio.to_thread(transcribe.transcribe, track)
    except Exception as exc:  # optional enrichment: the teardown goes on without it
        log.warning("local transcription of %s failed: %s", track.name, exc)
        stream.publish({"type": "status", "text": f"تفريغ الكلام في {name} فشل، والتحليل هيكمل من "
                                                  "الصورة بس."})
        return None


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
async def execute(run_id: str, model_override: str | None = None) -> None:
    stream = broker.get(run_id) or broker.open(run_id)
    usage_total = llm.Usage()
    collected: list[str] = []
    target_section = ""
    parent_id: str | None = None
    completed = []
    last_checkpoint = time.monotonic()

    try:
        async with SessionLocal() as db:
            run = await db.get(Run, run_id)
            if run is None:
                raise RuntimeError("run disappeared")
            brand = await db.scalar(
                select(Brand).where(Brand.id == run.brand_id).options(
                    selectinload(Brand.products).selectinload(Product.source),
                    selectinload(Brand.avatars),
                    selectinload(Brand.competitors),
                    selectinload(Brand.voc_entries),
                )
            )
            module = get_module(run.module_key)
            inputs = dict(run.inputs or {})
            completed = inputs.get('_completed_sections', [])
            model_override = model_override or inputs.get('_model_override')
            usage_total = llm.Usage(model=run.model, input_tokens=run.input_tokens,
                                    output_tokens=run.output_tokens, cache_read_tokens=run.cache_read_tokens,
                                    cache_write_tokens=run.cache_write_tokens)
            if completed and run.output_md:
                # Keep completed sections only; restart an interrupted section explicitly.
                pending_marker = next((f'<!--section:{k}-->' for k, _ in module.sections
                                       if k not in completed), None)
                prior = run.output_md.split(pending_marker)[0] if pending_marker else run.output_md
                collected.append(prior)
                stream.publish({'type': 'text', 'text': prior})
            target_section = run.section_key or ""
            parent_id = run.parent_run_id
            run_user = run.user_id
            run.status = "running"
            await db.commit()

        images, extra_context = await _prepare_assets(module, inputs, brand.id, stream,
                                                      run_id, run_user)
        references = await _load_references(brand.id, inputs.get('_references') or [], stream)

        skill_text = registry.compose(module.skill, list(module.refs))
        context_text = "\n\n".join(filter(None, [
            prompting.OPERATING_RULES,
            prompting.brand_context(brand, product=inputs.get("product")),
            extra_context,
            references,
        ]))
        model = llm.model_for(module.tier, model_override)

        # A multi-section module is a sequence of calls sharing one cached
        # prefix, so each section can later be regenerated on its own.
        sections = list(module.sections) or [("", "")]
        if target_section:
            sections = [s for s in sections if s[0] == target_section]
            if not sections:
                raise RuntimeError(f"unknown section: {target_section}")
        single = len(sections) == 1 and not sections[0][0]

        for index, (section_key, section_title) in enumerate(sections, start=1):
            if section_key and section_key in completed:
                continue
            if not single:
                stream.publish({
                    "type": "section",
                    "key": section_key,
                    "title": section_title,
                    "index": index,
                    "total": len(sections),
                })
                collected.append(f"\n\n<!--section:{section_key}-->\n")

            request = llm.Request(
                skill_text=skill_text,
                context_text=context_text + ('\n\n## Earlier completed sections of THIS plan\n' + ''.join(collected)[-50000:]
                                             if completed else ''),
                task=prompting.build_task(module, inputs, section_title or None),
                model=model,
                effort=module.effort,
                max_tokens=32000 if single else 16000,
                images=[(i.media_type, i.data) for i in images],
                image_labels=[i.label for i in images],
            )

            async for chunk in llm.stream(request):
                if chunk.kind == "text":
                    collected.append(chunk.text)
                    stream.publish({"type": "text", "text": chunk.text})
                elif chunk.kind == "thinking":
                    stream.publish({"type": "thinking", "text": chunk.text})
                elif chunk.kind == "usage" and chunk.usage:
                    usage_total.add(chunk.usage)
                    stream.publish({
                        "type": "usage",
                        "input": usage_total.input_tokens,
                        "output": usage_total.output_tokens,
                        "cache_read": usage_total.cache_read_tokens,
                        "cost": round(usage_total.cost_usd, 4),
                    })
                elif chunk.kind == "error":
                    raise RuntimeError(chunk.text)
                if time.monotonic() - last_checkpoint >= 2:
                    await _persist(run_id, ''.join(collected), usage_total, None, 'running', completed=completed)
                    last_checkpoint = time.monotonic()
            if section_key:
                completed.append(section_key)
            await _persist(run_id, ''.join(collected), usage_total, None, 'running', completed=completed)

        output = "".join(collected).strip()
        await _persist(run_id, output, usage_total, module, status="done")
        if parent_id and target_section:
            await _splice_into_parent(parent_id, target_section, output)
        stream.publish({"type": "done", "cost": round(usage_total.cost_usd, 4)})

    except asyncio.CancelledError:
        await _persist(run_id, ''.join(collected), usage_total, None, 'interrupted',
                       error='توقف التشغيل. الأقسام المكتملة محفوظة ويمكن استكمال الباقي.', completed=completed)
        stream.publish({'type': 'error', 'text': 'توقف التشغيل — المحفوظ متاح في المكتبة.'})
    except Exception as exc:  # surfaced to the user, not swallowed
        log.exception("run %s failed", run_id)
        message = str(exc) or exc.__class__.__name__
        await _persist(run_id, "".join(collected).strip(), usage_total, None,
                       status="error", error=message)
        stream.publish({"type": "error", "text": message})
    finally:
        stream.finish()
        # Existing subscribers retain their stream; late joiners replay the DB.
        broker.drop(run_id)


def start_revision(run_id: str, instruction: str, user_id: str | None,
                   model_override: str | None = None) -> None:
    if run_id in _tasks:
        return
    broker.open(run_id)

    async def limited():
        async with _semaphore:
            await revise(run_id, instruction, user_id, model_override)
    task = asyncio.create_task(limited())
    _running.add(task)
    task.add_done_callback(_running.discard)
    _tasks[run_id] = task
    task.add_done_callback(lambda _: _tasks.pop(run_id, None))


async def revise(run_id: str, instruction: str, user_id: str | None,
                 model_override: str | None = None) -> None:
    """Rewrite a finished output to a request, keeping it unless the rewrite is whole."""
    stream = broker.get(run_id) or broker.open(run_id)
    usage_total = llm.Usage()
    collected: list[str] = []
    stop_reason = ""
    try:
        async with SessionLocal() as db:
            run = await db.get(Run, run_id)
            brand = await db.scalar(select(Brand).where(Brand.id == run.brand_id).options(
                selectinload(Brand.products).selectinload(Product.source),
                selectinload(Brand.avatars),
                selectinload(Brand.competitors),
                selectinload(Brand.voc_entries),
            ))
            module = get_module(run.module_key)
            inputs = dict(run.inputs or {})
            original = run.output_md or ""

        references = await _load_references(brand.id, inputs.get('_references') or [], stream)
        request = llm.Request(
            skill_text=registry.compose(module.skill, list(module.refs)) if module.skill else "",
            context_text="\n\n".join(filter(None, [
                prompting.OPERATING_RULES,
                prompting.brand_context(brand, product=inputs.get("product")),
                references,
            ])),
            task=prompting.revision_task(module, original, instruction),
            model=llm.model_for(module.tier, model_override or inputs.get('_model_override')),
            effort=module.effort,
            max_tokens=64000,
        )
        async for chunk in llm.stream(request):
            if chunk.kind == "text":
                collected.append(chunk.text)
                stream.publish({"type": "text", "text": chunk.text})
            elif chunk.kind == "thinking":
                stream.publish({"type": "thinking", "text": chunk.text})
            elif chunk.kind == "usage" and chunk.usage:
                usage_total.add(chunk.usage)
                stop_reason = chunk.stop_reason
                stream.publish({"type": "usage", "input": usage_total.input_tokens,
                                "output": usage_total.output_tokens,
                                "cache_read": usage_total.cache_read_tokens,
                                "cost": round(usage_total.cost_usd, 4)})
            elif chunk.kind == "error":
                raise RuntimeError(chunk.text)

        revised = "".join(collected).strip()
        # Never replace a complete document with a partial or reshaped one.
        if stop_reason == "max_tokens":
            raise RuntimeError("التعديل اتقطع قبل ما يخلص لأن المخرج طويل، والنسخة الأصلية زي ما هي. جرّب طلب أصغر.")
        if not revised:
            raise RuntimeError("الموديل مارجّعش نص، والنسخة الأصلية زي ما هي.")
        if SECTION_MARKER.findall(original) != SECTION_MARKER.findall(revised):
            raise RuntimeError("التعديل غيّر تقسيم أقسام الخطة فماتحفظش، والنسخة الأصلية زي ما هي. "
                               "جرّب طلب أصغر أو عدّل قسم معيّن بالاسم.")

        await _finish_revision(run_id, usage_total, user_id, module=module,
                               revised=revised, instruction=instruction)
        stream.publish({"type": "done", "cost": round(usage_total.cost_usd, 4)})
    except Exception as exc:
        log.exception("revision of %s failed", run_id)
        await _finish_revision(run_id, usage_total, user_id)
        stream.publish({"type": "error", "text": str(exc) or exc.__class__.__name__})
    finally:
        stream.finish()
        broker.drop(run_id)


async def _finish_revision(run_id: str, usage: llm.Usage, user_id: str | None, *,
                           module: Module | None = None, revised: str = "",
                           instruction: str = "") -> None:
    """Save a successful revision as a new draft version; on failure keep the original."""
    async with SessionLocal() as db:
        run = await db.scalar(select(Run).where(Run.id == run_id).with_for_update())
        if run is None:
            return
        if revised:
            db.add(RunRevision(run_id=run.id, user_id=user_id, output_md=run.output_md,
                               note=f"قبل التعديل بالـ AI: {instruction.strip()[:80]}"))
            run.output_md = revised
            run.scores = _extract_scores(revised) if module and module.kind == "review" else {}
            record = await db.get(RunWorkflow, run.id)
            if record is None:
                db.add(RunWorkflow(run_id=run.id, status="draft", version=2))
            else:
                record.status, record.version = "draft", record.version + 1
        run.status = "done"
        if usage.input_tokens or usage.output_tokens:
            brand = await db.get(Brand, run.brand_id)
            db.add(UsageEvent(brand_id=run.brand_id, client_id=brand.client_id, user_id=user_id,
                              operation="text_revision", reference_id=run.id,
                              model=usage.model, cost_usd=round(usage.cost_usd, 6)))
        await db.commit()


async def _load_references(brand_id: str, ids: list[str], stream: RunStream) -> str:
    """The approved outputs chosen at creation, re-checked now they are about to be used."""
    if not ids:
        return ""
    async with SessionLocal() as db:
        rows = {r.id: r for r in await db.scalars(
            select(Run).join(RunWorkflow, RunWorkflow.run_id == Run.id).where(
                Run.id.in_(ids), Run.brand_id == brand_id, RunWorkflow.status == 'approved'))}
    found = [rows[i] for i in ids if i in rows]
    if len(found) < len(ids):
        stream.publish({'type': 'status', 'text': 'مرجع أو أكتر اتشال لأنه مبقاش معتمد.'})
    items = []
    for ref in found:
        try:
            module_title = get_module(ref.module_key).title
        except KeyError:
            module_title = ref.module_key
        items.append((module_title, ref.title, ref.output_md or ""))
    return prompting.references_context(items)


async def _persist(run_id: str, output: str, usage: llm.Usage, module: Module | None,
                   status: str, error: str = "", completed: list | None = None) -> None:
    async with SessionLocal() as db:
        run = await db.get(Run, run_id)
        if run is None:
            return
        run.status = status
        run.output_md = output
        run.error = error
        run.model = usage.model or run.model
        run.input_tokens = usage.input_tokens
        run.output_tokens = usage.output_tokens
        run.cache_read_tokens = usage.cache_read_tokens
        run.cache_write_tokens = usage.cache_write_tokens
        run.cost_usd = round(usage.cost_usd, 6)
        if completed is not None:
            run.inputs = {**run.inputs, '_completed_sections': list(completed)}

        if module and module.kind == "review":
            run.scores = _extract_scores(output)

        # Outputs are proposals until explicitly approved. Never replace a full
        # Brain plan with the output of a regenerated child section.
        if status == 'done' and not await db.get(RunWorkflow, run_id):
            db.add(RunWorkflow(run_id=run_id, status='draft'))
        if status != 'running':
            event = await db.scalar(select(UsageEvent).where(UsageEvent.reference_id == run_id,
                                                           UsageEvent.operation == 'text_generation'))
            if not event:
                brand = await db.get(Brand, run.brand_id)
                event = UsageEvent(brand_id=run.brand_id, client_id=brand.client_id, user_id=run.user_id,
                                   operation='text_generation', reference_id=run_id)
                db.add(event)
            event.model, event.cost_usd = run.model, run.cost_usd

        await db.commit()


async def _splice_into_parent(parent_id: str, section_key: str, replacement: str) -> None:
    """Swap one section of a stored plan for its regenerated version.

    Sections are delimited by the `<!--section:key-->` markers written during the
    original run, so the surrounding modules are left untouched.
    """
    async with SessionLocal() as db:
        parent = await db.scalar(select(Run).where(Run.id == parent_id).with_for_update())
        if parent is None or not parent.output_md:
            return
        db.add(RunRevision(run_id=parent.id, output_md=parent.output_md, note='قبل إعادة توليد قسم'))
        workflow = await db.get(RunWorkflow, parent.id)
        if workflow:
            workflow.status, workflow.version = 'draft', workflow.version + 1
        else:
            db.add(RunWorkflow(run_id=parent.id, status='draft', version=2))

        # The child run prefixes its own marker; the parent already has one,
        # so strip it or the splice duplicates the delimiter.
        replacement = SECTION_MARKER.sub("", replacement).strip()

        marker = f"<!--section:{section_key}-->"
        start = parent.output_md.find(marker)
        if start == -1:
            parent.output_md = f"{parent.output_md}\n\n{marker}\n{replacement}"
        else:
            body_start = start + len(marker)
            next_marker = parent.output_md.find("<!--section:", body_start)
            end = len(parent.output_md) if next_marker == -1 else next_marker
            parent.output_md = (
                parent.output_md[:body_start] + "\n" + replacement + "\n\n"
                + parent.output_md[end:]
            )
        await db.commit()


def _extract_scores(output: str) -> dict:
    """Reviews end with a JSON scorecard; pull it out for trending."""
    matches = SCORE_BLOCK.findall(output)
    if not matches:
        return {}
    try:
        parsed = json.loads(matches[-1])
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def start(run_id: str, model_override: str | None = None) -> None:
    if run_id in _tasks:
        return
    broker.open(run_id)
    async def limited():
        async with _semaphore:
            await execute(run_id, model_override)
    task = asyncio.create_task(limited())
    # Hold a reference so the task is not garbage-collected mid-flight.
    _running.add(task)
    task.add_done_callback(_running.discard)
    _tasks[run_id] = task
    task.add_done_callback(lambda _: _tasks.pop(run_id, None))


_running: set[asyncio.Task] = set()
_tasks: dict[str, asyncio.Task] = {}
_semaphore = asyncio.Semaphore(settings.max_concurrent_runs)


async def cancel(run_id):
    task = _tasks.get(run_id)
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    # A task cancelled while waiting for the semaphore never enters execute().
    stream = broker.get(run_id)
    if stream:
        stream.publish({'type': 'error', 'text': 'تم إيقاف التشغيل.'})
        stream.finish()
        broker.drop(run_id)


async def recover():
    async with SessionLocal() as db:
        for run in await db.scalars(select(Run).where(Run.status.in_(['queued', 'running']))):
            run.status = 'interrupted'
            run.error = 'أُعيد تشغيل السيرفر. راجع الجزء المحفوظ واستكمل من المكتبة.'
        # A revision never touches the saved output until it succeeds, so an
        # interrupted one leaves a complete document: it is simply done again.
        for run in await db.scalars(select(Run).where(Run.status == 'revising')):
            run.status = 'done'
        await db.commit()
