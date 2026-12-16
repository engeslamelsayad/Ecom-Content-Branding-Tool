"""Getting creative assets into a form the vision model can actually read.

Three paths:
  - images  -> downscaled and re-encoded, because an oversized upload costs
               tokens without adding detail
  - video   -> sampled to stills with ffmpeg, densely across the first three
               seconds where ads are won or lost, then at wider intervals
  - pages   -> a full-page screenshot plus the extracted copy, so the review
               sees layout and wording together
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import re
import shutil
import socket
import subprocess
import uuid
from urllib.parse import urljoin, urlparse
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image

from .config import settings

log = logging.getLogger(__name__)

# Claude gains nothing from an edge longer than ~1568px, and pays for it.
MAX_EDGE = 1568
HOOK_WINDOW_S = 3.0


@dataclass
class PreparedImage:
    media_type: str
    data: str  # base64
    label: str = ""


def storage_path(*parts: str) -> Path:
    path = settings.storage_dir.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def save_upload(brand_id: str, filename: str, payload: bytes) -> Path:
    suffix = Path(filename).suffix.lower()[:10]
    path = storage_path(brand_id, f"{uuid.uuid4().hex}{suffix}")
    path.write_bytes(payload)
    return path


def prepare_image(source: Path | bytes, label: str = "") -> PreparedImage:
    raw = source.read_bytes() if isinstance(source, Path) else source
    with Image.open(BytesIO(raw)) as img:
        img = img.convert("RGB")
        if max(img.size) > MAX_EDGE:
            ratio = MAX_EDGE / max(img.size)
            img = img.resize((int(img.width * ratio), int(img.height * ratio)), Image.LANCZOS)
        buffer = BytesIO()
        img.save(buffer, format="JPEG", quality=85, optimize=True)

    return PreparedImage(
        media_type="image/jpeg",
        data=base64.standard_b64encode(buffer.getvalue()).decode("ascii"),
        label=label,
    )


# ---------------------------------------------------------------------------
# Video
# ---------------------------------------------------------------------------
def _ffprobe_duration(video: Path) -> float:
    if not shutil.which("ffprobe"):
        return 0.0
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "json", str(video)],
            capture_output=True, text=True, timeout=60, check=True,
        )
        return float(json.loads(out.stdout)["format"]["duration"])
    except (subprocess.SubprocessError, KeyError, ValueError, json.JSONDecodeError) as exc:
        log.warning("ffprobe failed for %s: %s", video.name, exc)
        return 0.0


def sample_timestamps(duration: float, max_frames: int) -> list[float]:
    """Dense through the hook window, then spread across the rest."""
    if duration <= 0:
        return [0.0]

    hook = [t for t in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0) if t < duration]
    remaining = max_frames - len(hook)
    if remaining <= 0 or duration <= HOOK_WINDOW_S:
        return hook[:max_frames] or [0.0]

    # Spread the rest evenly over what is left, ending just before the cut.
    step = (duration - HOOK_WINDOW_S) / (remaining + 1)
    tail = [round(HOOK_WINDOW_S + step * (i + 1), 2) for i in range(remaining)]
    return hook + [t for t in tail if t < duration]


def extract_frames(video: Path, max_frames: int | None = None,
                   timestamps: list[float] | None = None) -> list[tuple[float, Path]]:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not installed — video review is unavailable.")

    if timestamps is None:
        timestamps = sample_timestamps(_ffprobe_duration(video), max_frames or settings.video_max_frames)
    frames: list[tuple[float, Path]] = []
    out_dir = video.parent / f"{video.stem}_frames"
    out_dir.mkdir(parents=True, exist_ok=True)

    for timestamp in timestamps:
        target = out_dir / f"t{timestamp:07.2f}.jpg".replace(".", "_", 1)
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-ss", str(timestamp), "-i", str(video),
             "-frames:v", "1", "-q:v", "3", str(target)],
            capture_output=True, timeout=120,
        )
        if result.returncode == 0 and target.is_file() and target.stat().st_size > 0:
            frames.append((timestamp, target))
        else:
            log.warning("frame extraction failed at %.2fs", timestamp)

    if not frames:
        raise RuntimeError("تعذّر استخراج أي فريم من الفيديو — تأكد إن الملف سليم.")
    return frames


# ---------------------------------------------------------------------------
# Measuring a video: what still frames cannot show
# ---------------------------------------------------------------------------
# A model looking at stills cannot see how fast a video is cut or whether
# anything is being said. ffmpeg can, exactly, so pacing is measured here and
# handed to the model as fact rather than left for it to guess.
SCENE_THRESHOLD = 0.3     # ffmpeg scene score above which a frame starts a new shot
MIN_SHOT_S = 0.25         # cuts closer than this are flashes inside one shot
SILENCE_DB = -35
SILENCE_MIN_S = 0.6
FILL_GAP_S = 1.5          # spacing of filler frames inside long takes


@dataclass
class VideoProfile:
    duration: float
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = False
    cuts: list[float] | None = None              # seconds where a new shot starts
    silences: list[tuple[float, float]] | None = None

    @property
    def shots(self) -> list[tuple[float, float]]:
        bounds = [0.0, *(self.cuts or []), self.duration]
        return [(a, b) for a, b in zip(bounds, bounds[1:]) if b > a]


def _run(args: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def _aspect(width: int, height: int) -> str:
    if not width or not height:
        return "غير معروف"
    ratio = width / height
    for label, value in (("9:16", 9 / 16), ("4:5", 4 / 5), ("1:1", 1.0), ("16:9", 16 / 9)):
        if abs(ratio - value) < 0.03:
            return label
    return f"{width}x{height}"


def probe_video(video: Path) -> VideoProfile:
    """Duration, frame size, audio, every cut and every silent stretch."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("ffmpeg is not installed — video review is unavailable.")
    info = _run(["ffprobe", "-v", "error", "-show_entries",
                 "stream=codec_type,width,height,avg_frame_rate:stream_tags=rotate"
                 ":stream_side_data=rotation:format=duration", "-of", "json", str(video)], 60)
    try:
        meta = json.loads(info.stdout or "{}")
    except json.JSONDecodeError:
        meta = {}
    streams = meta.get("streams") or []
    picture = next((st for st in streams if st.get("codec_type") == "video"), None)
    if picture is None:
        raise RuntimeError("الملف مفيهوش فيديو — تأكد إنك رفعت الملف الصح.")
    try:
        duration = float((meta.get("format") or {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    width, height = int(picture.get("width") or 0), int(picture.get("height") or 0)
    rotation = str((picture.get("tags") or {}).get("rotate") or "")
    rotation = rotation or str(next((d.get("rotation") for d in picture.get("side_data_list") or []
                                     if "rotation" in d), "") or "")
    if rotation.lstrip("-") in ("90", "270"):  # phone footage stored sideways
        width, height = height, width
    num, _, den = str(picture.get("avg_frame_rate") or "0/1").partition("/")
    try:
        fps = round(float(num) / float(den or 1), 2)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    has_audio = any(st.get("codec_type") == "audio" for st in streams)

    scenes = _run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-an", "-vf",
                   f"scale=320:-2,select='gt(scene,{SCENE_THRESHOLD})',showinfo", "-f", "null", "-"])
    cuts: list[float] = []
    for match in re.finditer(r"pts_time:([0-9.]+)", scenes.stderr or ""):
        at = round(float(match.group(1)), 2)
        if MIN_SHOT_S <= at <= duration - MIN_SHOT_S and (not cuts or at - cuts[-1] >= MIN_SHOT_S):
            cuts.append(at)

    silences = _silences(video, duration) if has_audio else []
    return VideoProfile(duration=round(duration, 2), width=width, height=height, fps=fps,
                        has_audio=has_audio, cuts=cuts, silences=silences)


def _silences(path: Path, duration: float) -> list[tuple[float, float]]:
    quiet = _run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-vn", "-af",
                  f"silencedetect=noise={SILENCE_DB}dB:d={SILENCE_MIN_S}", "-f", "null", "-"])
    silences: list[tuple[float, float]] = []
    start = None
    for kind, value in re.findall(r"silence_(start|end): (-?[0-9.]+)", quiet.stderr or ""):
        if kind == "start":
            start = max(0.0, float(value))
        elif start is not None:
            silences.append((round(start, 2), round(min(float(value), duration), 2)))
            start = None
    if start is not None and duration - start >= SILENCE_MIN_S:
        silences.append((round(start, 2), round(duration, 2)))
    return silences


@dataclass
class AudioProfile:
    duration: float
    silences: list[tuple[float, float]]
    loudness: list[float]          # LUFS per second, floored at QUIET_LUFS


QUIET_LUFS = -70.0
JUMP_LU = 6.0                      # a change the ear notices as a lift or a drop
SOUND_ONLY_MIN_S = 1.0             # shorter gaps are breaths between phrases


def probe_audio(path: Path) -> AudioProfile:
    """Duration, silences and loudness of a sound track (an audio file, or a video's)."""
    info = _run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                 "-of", "json", str(path)], 60)
    try:
        meta = json.loads(info.stdout or "{}")
    except json.JSONDecodeError:
        meta = {}
    if not any(st.get("codec_type") == "audio" for st in meta.get("streams") or []):
        raise ValueError("الملف مفيهوش صوت.")
    try:
        duration = float((meta.get("format") or {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    return AudioProfile(duration=round(duration, 2), silences=_silences(path, duration),
                        loudness=loudness_by_second(path, duration))


def loudness_by_second(path: Path, duration: float) -> list[float]:
    """Momentary loudness (EBU R128, 400ms window) averaged over each second."""
    result = _run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-vn",
                   "-af", "ebur128", "-f", "null", "-"])
    buckets: dict[int, list[float]] = {}
    for at, value in re.findall(r"t:\s*([0-9.]+)\s+TARGET:\S+ LUFS\s+M:\s*(-?[0-9.]+)",
                                result.stderr or ""):
        second = int(float(at) - 1e-6)
        if second < max(duration, 0.0):
            buckets.setdefault(second, []).append(max(float(value), QUIET_LUFS))
    return [round(sum(v) / len(v), 1) for _, v in sorted(buckets.items())]


def _minus(span: tuple[float, float], holes: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pieces = [span]
    for a, b in holes:
        pieces = [p for start, end in pieces
                  for p in ((start, min(end, a)), (max(start, b), end)) if p[1] - p[0] > 0]
    return pieces


def describe_audio(audio: AudioProfile, speech: list[tuple[float, float]] | None, title: str) -> str:
    """What code can say about a sound track: loudness over time and where sound
    plays without speech. What the music IS is not measured, and the block says so."""
    lines = [f"### Audio map — {title} (MEASURED BY CODE; nobody listened to it)"]
    if audio.loudness:
        step = 1 if len(audio.loudness) <= 90 else 2
        curve = [(i, max(audio.loudness[i:i + step])) for i in range(0, len(audio.loudness), step)]
        lines.append("- Loudness by second (LUFS; closer to 0 is louder, -70 is silence): "
                     + ", ".join(f"{i}s {v:g}" for i, v in curve))
        jumps = [(i, audio.loudness[i] - audio.loudness[i - 1]) for i in range(1, len(audio.loudness))
                 if abs(audio.loudness[i] - audio.loudness[i - 1]) >= JUMP_LU]
        if jumps:
            lines.append("- Sudden changes: " + ", ".join(
                f"{'+' if d > 0 else ''}{d:.0f} LU at {i}s" for i, d in jumps[:12]))
    if speech is not None:
        spoken = sorted(speech)
        sound = [p for s in _minus((0.0, audio.duration), audio.silences) for p in _minus(s, spoken)
                 if p[1] - p[0] >= SOUND_ONLY_MIN_S]
        if spoken:
            covered = sum(b - a for a, b in spoken) / audio.duration * 100 if audio.duration else 0
            lines.append(f"- Speech starts at {spoken[0][0]:.1f}s and covers {covered:.0f}% of the track.")
        else:
            lines.append("- No speech found anywhere in the track.")
        lines.append("- Sound with no speech over it (music or effects alone): "
                     + (", ".join(f"{a:.1f}-{b:.1f}s" for a, b in sound) if sound else "none"))
    lines.append("- What the music is (genre, song, tempo, mood) is NOT measured: describe it only "
                 "if the operator did. Music under speech cannot be told apart from the voice here.")
    return "\n".join(lines) + "\n"


def teardown_timestamps(profile: VideoProfile, max_frames: int) -> list[float]:
    """Dense through the hook, then one frame per shot, then the closing frame.

    Evenly spaced frames miss short shots and often the end card, which is
    where the offer and CTA usually sit; sampling by shot sees the edit.
    """
    d = profile.duration
    if d <= 0:
        return [0.0]
    hook = [t for t in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0) if t < d]
    closing = round(max(0.0, d - 0.4), 2)
    budget = max_frames - len(hook) - 1
    middles = [round((a + b) / 2, 2) for a, b in profile.shots if (a + b) / 2 > HOOK_WINDOW_S]
    if budget > 0 and len(middles) > budget:
        step = len(middles) / budget
        middles = [middles[int(i * step)] for i in range(budget)]
    elif budget > len(middles) and d > HOOK_WINDOW_S:
        # Few long shots: fill the gaps evenly so a long take is still seen.
        # Never closer than FILL_GAP_S: a short clip needs few frames, not the whole budget.
        spare = min(budget - len(middles), int((d - HOOK_WINDOW_S) / FILL_GAP_S))
        gap = (d - HOOK_WINDOW_S) / (spare + 1)
        middles += [round(HOOK_WINDOW_S + gap * (i + 1), 2) for i in range(spare)]
    chosen: list[float] = []
    for t in sorted({*hook, *(m for m in middles if m < d), closing}):
        if not chosen or t - chosen[-1] >= 0.25:
            chosen.append(t)
    return chosen[:max_frames]


def describe_profile(profile: VideoProfile, title: str) -> str:
    """The measured facts as a block the model is told to trust."""
    shots = profile.shots
    lengths = [b - a for a, b in shots]
    early = [c for c in profile.cuts or [] if c <= HOOK_WINDOW_S]
    lines = [
        f"## {title} — MEASURED BY CODE (facts, not estimates)",
        f"- Duration: {profile.duration:.1f}s · Frame: {profile.width}x{profile.height} "
        f"({_aspect(profile.width, profile.height)}) · {profile.fps:g} fps",
        f"- Shots: {len(shots)} ({len(profile.cuts or [])} cuts) · average shot "
        f"{(sum(lengths) / len(lengths) if lengths else 0):.1f}s · longest {max(lengths, default=0):.1f}s"
        f" · shortest {min(lengths, default=0):.1f}s",
        f"- Cuts in the first 3 seconds: {len(early)} · cuts per 10 seconds: "
        f"{(len(profile.cuts or []) / profile.duration * 10 if profile.duration else 0):.1f}",
        "- Cut times: " + (", ".join(f"{c:.1f}s" for c in profile.cuts) if profile.cuts
                           else "none (a single continuous take)"),
    ]
    if not profile.has_audio:
        lines.append("- Audio: the file has NO audio track (silent video; text and visuals carry it).")
    elif profile.silences:
        quiet = sum(b - a for a, b in profile.silences)
        lines.append(f"- Audio: present. Silent stretches ({quiet:.1f}s in total): "
                     + ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in profile.silences))
    else:
        lines.append("- Audio: present and continuous (no silence longer than "
                     f"{SILENCE_MIN_S}s): voice or music runs throughout.")
    return "\n".join(lines) + "\n"


def extract_audio(video: Path) -> Path | None:
    """Mono 16kHz speech-grade MP3 for transcription; None if there is no audio."""
    target = video.parent / f"{video.stem}_speech.mp3"
    result = _run(["ffmpeg", "-nostdin", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
                   "-b:a", "64k", str(target)])
    return target if result.returncode == 0 and target.is_file() and target.stat().st_size else None


def frames_to_images(frames: list[tuple[float, Path]], source: str = "") -> list[PreparedImage]:
    who = f"{source} " if source else ""
    return [
        prepare_image(path, label=f"[{who}FRAME @ {ts:.1f}s]")
        for ts, path in frames
    ]


# ---------------------------------------------------------------------------
# Landing pages
# ---------------------------------------------------------------------------
@dataclass
class PageCapture:
    screenshot: Path
    text: str
    title: str
    final_url: str


async def capture_page(url: str, brand_id: str, viewport_width: int = 430) -> PageCapture:
    """Full-page screenshot plus readable copy, at phone width.

    Phone width is deliberate: it is where the traffic is and where landing
    pages break.
    """
    from bs4 import BeautifulSoup
    from playwright.async_api import async_playwright
    from .public_fetch import install_public_routes
    url = await asyncio.to_thread(assert_public_url, url)

    shot = storage_path(brand_id, f"lp_{uuid.uuid4().hex}.jpg")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = await browser.new_page(
                viewport={"width": viewport_width, "height": 932},
                device_scale_factor=2,
                service_workers='block',
                user_agent=(
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
                ),
            )
            await install_public_routes(page)
            await page.goto(url, wait_until="networkidle", timeout=60_000)
            # Let lazy sections render before the capture.
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(2)
            await page.evaluate("window.scrollTo(0, 0)")
            await asyncio.sleep(1)

            await page.screenshot(path=str(shot), full_page=True, type="jpeg", quality=80)
            html = await page.content()
            title = await page.title()
            final_url = page.url
        finally:
            await browser.close()

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())

    return PageCapture(screenshot=shot, text=text[:40_000], title=title, final_url=final_url)


# ---------------------------------------------------------------------------
# Outbound URL safety
# ---------------------------------------------------------------------------
# The server fetches URLs that users type. Without a guard that is an SSRF hole:
# a link to 169.254.169.254 or to a sibling service on the private network would
# be fetched with the server's own network access and the contents handed back.
class UnsafeURL(ValueError):
    pass


def assert_public_url(url: str) -> str:
    """Allow only http(s) URLs that resolve to public addresses."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURL("الرابط لازم يبدأ بـ http:// أو https://")
    if not parsed.hostname:
        raise UnsafeURL("الرابط مش مكتمل")

    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror as exc:
        raise UnsafeURL(f"مش قادر أوصل للدومين ده: {parsed.hostname}") from exc

    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise UnsafeURL("الرابط ده بيشاور على شبكة داخلية — مسموح بالمواقع العامة بس")

    return parsed.geturl()


# Paths worth reading on an e-commerce site, best first. A homepage alone rarely
# carries prices, the story, or a single real review.
_PAGE_HINTS = (
    ("product", 10), ("products", 10), ("shop", 9), ("collection", 8), ("collections", 8),
    ("store", 7), ("about", 7), ("our-story", 7), ("story", 6), ("review", 9),
    ("reviews", 9), ("testimonial", 9), ("faq", 5), ("منتج", 10), ("منتجات", 10),
    ("متجر", 8), ("من-نحن", 7), ("عن", 5), ("اراء", 9), ("تقييم", 9),
)


def _score_link(href: str) -> int:
    path = urlparse(href).path.lower()
    if not path or path == "/":
        return 0
    depth_penalty = path.count("/")
    return max((weight for token, weight in _PAGE_HINTS if token in path), default=0) - depth_penalty


async def crawl_site(url: str, max_pages: int = 5) -> tuple[str, str]:
    """Read a handful of a site's most informative pages.

    Returns (title, combined text). Same origin only, capped, and every page is
    labelled so the extractor knows what it is looking at.
    """
    from bs4 import BeautifulSoup
    from playwright.async_api import async_playwright
    from .public_fetch import install_public_routes

    start = assert_public_url(url)
    origin = urlparse(start).netloc

    def readable(html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        return "\n".join(l.strip() for l in soup.get_text("\n").splitlines() if l.strip())

    chunks: list[str] = []
    site_title = ""

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = await browser.new_page(service_workers='block')
            await install_public_routes(page)

            async def visit(target: str) -> str:
                await asyncio.to_thread(assert_public_url, target)
                await page.goto(target, wait_until="domcontentloaded", timeout=45_000)
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(1.2)
                # A redirect could have landed somewhere private; re-check.
                assert_public_url(page.url)
                return await page.content()

            html = await visit(start)
            site_title = await page.title()
            chunks.append(f"### PAGE: {site_title or start} ({start})\n{readable(html)[:18000]}")

            soup = BeautifulSoup(html, "html.parser")
            candidates: dict[str, int] = {}
            for anchor in soup.find_all("a", href=True):
                link = urljoin(start, anchor["href"].split("#")[0])
                if urlparse(link).netloc != origin or link.rstrip("/") == start.rstrip("/"):
                    continue
                score = _score_link(link)
                if score > 0:
                    candidates[link] = max(candidates.get(link, 0), score)

            for link, _ in sorted(candidates.items(), key=lambda kv: -kv[1])[: max_pages - 1]:
                try:
                    inner = await visit(link)
                    title = await page.title()
                    chunks.append(f"### PAGE: {title or link} ({link})\n{readable(inner)[:12000]}")
                except Exception as exc:
                    log.warning("skipped %s: %s", link, exc)
        finally:
            await browser.close()

    return site_title, "\n\n".join(chunks)[:90_000]


async def fetch_page_text(url: str) -> tuple[str, str]:
    """Readable page copy, without the screenshot cost.

    Used by the brand bootstrap, which reads a site's words rather than looking
    at it. Returns (title, text).
    """
    from bs4 import BeautifulSoup
    from playwright.async_api import async_playwright
    from .public_fetch import install_public_routes

    url = assert_public_url(url)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = await browser.new_page(service_workers='block')
            await install_public_routes(page)
            await page.goto(url, wait_until="networkidle", timeout=60_000)
            assert_public_url(page.url)
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1.5)
            html, title = await page.content(), await page.title()
        finally:
            await browser.close()

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        tag.decompose()
    text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    return title, text[:60_000]


def slice_tall_screenshot(path: Path, max_slices: int = 4) -> list[PreparedImage]:
    """A full-page shot is far too tall to read in one piece; cut it into panels."""
    with Image.open(path) as img:
        img = img.convert("RGB")
        width, height = img.size
        if height <= width * 2:
            return [prepare_image(path, label="[LANDING PAGE — full]")]

        slices = min(max_slices, max(2, round(height / (width * 2))))
        step = height // slices
        out: list[PreparedImage] = []
        for i in range(slices):
            top = i * step
            bottom = height if i == slices - 1 else (i + 1) * step
            panel = img.crop((0, top, width, bottom))
            buffer = BytesIO()
            if panel.height > MAX_EDGE:
                ratio = MAX_EDGE / panel.height
                panel = panel.resize((int(panel.width * ratio), MAX_EDGE), Image.LANCZOS)
            panel.save(buffer, format="JPEG", quality=82, optimize=True)
            out.append(PreparedImage(
                media_type="image/jpeg",
                data=base64.standard_b64encode(buffer.getvalue()).decode("ascii"),
                label=f"[LANDING PAGE — panel {i + 1} of {slices}, top to bottom]",
            ))
        return out
