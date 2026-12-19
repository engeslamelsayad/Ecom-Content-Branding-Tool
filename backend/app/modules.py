"""The module catalogue: every card the dashboard offers, across the three tabs.

A module binds a UI form to a skill, the reference files that skill needs for
that job, and the command the skill itself defines. Adding a capability means
adding an entry here -- the strategy lives in the Markdown, not in this file.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

BRANDING, CONTENT, MARKETING = "branding", "content", "marketing"

EY = "eyouth-branding-diploma"
CC = "conversion-copywriter"
MP = "marketing-plan"


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str = "text"  # text | textarea | select | number | url | file | multiselect
    required: bool = False
    placeholder: str = ""
    options: tuple[str, ...] = ()
    help: str = ""
    default: str = ""  # preselected in the form

    @property
    def assist(self) -> str:
        """How far the assistant may go on this field. See ASSIST_POLICY."""
        return ASSIST_POLICY.get(self.name, DEFAULT_ASSIST)


# How much the AI assistant is allowed to do per field. This is the guardrail
# that keeps onboarding easy without hollowing the tool out: a brand plan built
# on invented revenue and imaginary competitors analyses fiction, confidently.
#
#   none    — a fact only the operator has. The assistant refuses and says what
#             to supply instead of guessing.
#   extract — present in the Brand Brain, or in a source the operator supplied.
#             Pulled through, never fabricated.
#   draft   — judgement and phrasing. The assistant proposes a draft from
#             context that already exists, for the operator to edit.
ASSIST_POLICY: dict[str, str] = {
    # Numbers and evidence the operator alone knows.
    "revenue": "none", "aov": "none", "repeat_rate": "none", "budget": "none",
    "margin": "none", "proof": "none", "materials": "none", "team": "none",
    "approved_claims": "none",
    "channels": "none", "constraints": "none", "actual": "none",
    # Taste and judgement that belong to the operator, not the model.
    "benchmarks": "none", "opposites": "none",
    # Uploads and links.
    "url": "none", "image": "none", "video": "none", "transcript": "none",
    "own_video": "none",
    "audio": "none",
    # What a competitor's ad achieved is observed, never inferred: a guessed
    # view count would make the teardown explain a success that never happened.
    "evidence": "none",
    # How long the output should be is the operator's call, per run.
    "length": "none",
    # Already in the Brand Brain.
    "product": "extract", "dialect": "extract", "markets": "extract",
    "offer": "extract", "catalog": "extract", "portfolio": "extract", "avatar": "extract",
    "competitors": "extract", "price_tier": "extract", "intended": "extract",
    "competitor": "extract",
}
DEFAULT_ASSIST = "draft"


@dataclass(frozen=True)
class Module:
    key: str
    tab: str
    title: str
    subtitle: str
    icon: str
    skill: str | None = None
    refs: tuple[str, ...] = ()
    command: str = ""
    tier: str = "deep"  # deep -> Opus, fast -> Sonnet
    # Thinking is billed as output, and effort is what drives it. Medium is
    # enough for writing; the strategic deliverables ask for high.
    effort: str = "medium"
    fields: tuple[Field, ...] = ()
    # Where the result is folded back into the Brand Brain.
    writes_core: str = ""
    # Per-product counterpart of writes_core: on approval the output is stored
    # against the run's selected product, so a second product never overwrites
    # the first. Lives in Brand.core[writes_product] keyed by product id.
    writes_product: str = ""
    # A multi-section module streams one section at a time so any single
    # section can be regenerated later without re-running the whole thing.
    sections: tuple[tuple[str, str], ...] = ()
    kind: str = "generate"  # generate | review | calculator | report
    instructions: str = ""


DIALECTS = ("مصري", "سعودي (حجازي)", "خليجي/إماراتي", "شامي", "فصحى", "English")
_dialect = Field("dialect", "اللهجة", "select", options=DIALECTS, help="لهجة الكوبي الموجّه للمستهلك")
_product = Field("product", "المنتج", "select", help="اختَر منتجًا من الـ Brand Brain أو اكتب اسمه")
_notes = Field("notes", "ملاحظات إضافية", "textarea", placeholder="أي سياق إضافي تحب الموديول ياخده في اعتباره")
# Several avatars can be targeted at once; each still gets its own hook and
# objection (see prompting.build_task), never one blended piece for all of them.
MAX_CHOICES = 6
# Approved library outputs one run may build on. The library is never read
# wholesale: the operator picks these, and only these travel with the run.
MAX_REFERENCES = 3
MAX_REFERENCE_CHARS = 120_000
_avatar = Field("avatar", "الأفاتارات المستهدفة", "multiselect",
                help=f"اختار واحد أو أكتر (لحد {MAX_CHOICES}) — أو سيبه فاضي والمخرج يختار الأنسب من الـ Brand Brain")
_offer = Field("offer", "العرض والسعر", "text", help="لو فاضي بيتاخد سعر المنتج من الـ Brand Brain")

# Scripts and copy kept coming out natural-sounding and well-structured, but
# timid: no named objection, no visible mechanism, no price framing, and a
# "link below" CTA with no reason to act. The skill's selling machinery was
# either not loaded or not demanded. This bar is appended to every module whose
# job is to sell, and sits after the operating rules so it governs them.
_CONVERSION_BAR = """
CONVERSION BAR — the piece has to sell, not just sound right. Check every
element before you finish:

1. Open on a specific avatar's trigger moment, in that avatar's own words from
   the Brand Brain. No generic opener ("يا جماعة…", "الحاجة اللي غيرت حياتي").
2. Make the cost of the problem concrete for that avatar: the judgement, the
   lost rating, the bad review, the money. Never just "معاناة".
3. Name the buyer's main objection out loud and kill it.
4. Show the mechanism with a demonstration that can be filmed or pictured; do
   not merely assert it.
5. Proof: a demonstration, a real review from the Brain, or a supplied fact.
   Never invent a review, a number or a result.
6. Frame the price against what the problem or the alternative costs this
   avatar (per use, per day, against what they already tried or lose). Use only
   real prices from the Brain or the supplied offer.
7. One CTA with a real reason to act now: the supplied offer, guarantee or
   stock. Never invent scarcity, a discount or a deadline.

Caution must not make the copy timid. When a claim cannot be supported, replace
it with something demonstrable, sensory and specific, never with vagueness:
"حسيت إن الريحة راحت" is weak; a scripted on-camera test — a second person
smells the sofa and cannot tell there is a cat — sells. Product guidelines and
the must-not-say rules still apply in full.

The deliverable comes first. Put any assumptions at the very end, in at most
four bullets, and only the ones that change the copy. No metadata tables before
the deliverable."""


# ---------------------------------------------------------------------------
# TAB 1 — BRANDING
# ---------------------------------------------------------------------------
BRANDING_MODULES: list[Module] = [
    Module(
        key="brand_discovery", tab=BRANDING, title="Brand Discovery", icon="compass",
        subtitle="استبيان الاكتشاف الكامل + ملف المستخدم رباعي الأعمدة",
        skill=EY, refs=("chapter1-foundations.md", "chapter7-execution.md"),
        command="/discovery", writes_core="discovery",
        fields=(
            Field("gap", "المشكلة اللي بتحلها", "textarea", required=True),
            Field("benchmarks", "براندات بتعجبك (2-3) وليه", "textarea"),
            Field("opposites", "براندات مش عايز تبقى زيها وليه", "textarea"),
            Field("emotion", "الإحساس المطلوب في أول 3 ثواني", "text"),
            _notes,
        ),
    ),
    Module(
        key="brand_heart", tab=BRANDING, title="Brand Heart", icon="heart",
        subtitle="Purpose · Vision · Mission · Goals · Values · 6 Attributes",
        skill=EY, refs=("chapter1-foundations.md", "chapter2-brand-heart.md"),
        command="/heart", writes_core="heart",
        fields=(Field("why", "ليه البراند موجود أبعد من الربح؟", "textarea"), _notes),
    ),
    Module(
        key="verbal_identity", tab=BRANDING, title="Verbal Identity", icon="type",
        subtitle="Naming · Voice Chart · Archetype · Brand Story",
        skill=EY, refs=("chapter3-verbal-identity.md",),
        command="/verbal", writes_core="verbal",
        fields=(
            Field("need_naming", "محتاج اقتراحات أسماء؟", "select", options=("نعم", "لا")),
            _dialect, _notes,
        ),
    ),
    Module(
        key="positioning", tab=BRANDING, title="Positioning", icon="target",
        subtitle="Value Triad · Positioning Matrix · Master Statement · 3 Taglines",
        skill=EY, refs=("chapter4-positioning.md",),
        command="/positioning", writes_core="positioning",
        fields=(Field("price_tier", "الشريحة السعرية", "select",
                      options=("اقتصادي", "متوسط", "بريميوم", "لاكشري")), _notes),
    ),
    Module(
        key="visual_identity", tab=BRANDING, title="Visual Identity", icon="palette",
        subtitle="Stylescape · Logo typology · Typography · Color psychology",
        skill=EY, refs=("chapter5-visual-identity.md",),
        command="/visual", writes_core="visual",
        fields=(Field("constraints", "قيود بصرية (ألوان محجوزة، خطوط، إلخ)", "textarea"), _notes),
    ),
    Module(
        key="touchpoints", tab=BRANDING, title="Touchpoints", icon="map",
        subtitle="دورة التجربة 3 مراحل · PX vs UX · Impact-Ease Matrix",
        skill=EY, refs=("chapter6-touchpoints.md",),
        command="/touchpoints", writes_core="touchpoints",
        fields=(Field("channels", "قنوات البيع والتواصل الحالية", "textarea"), _notes),
    ),
    Module(
        key="brand_architecture", tab=BRANDING, title="Brand Architecture", icon="layers",
        subtitle="نموذج معمارية البراند + خريطة الـ Portfolio",
        skill=EY, refs=("chapter7-execution.md",),
        command="/architecture", writes_core="architecture",
        fields=(Field("portfolio", "المنتجات/الخطوط الحالية والمخططة", "textarea"), _notes),
    ),
    Module(
        key="brand_audit", tab=BRANDING, title="Brand Audit", icon="search-check",
        subtitle="تقييم براند قائم على 3 أبعاد + فجوة الإدراك",
        skill=EY, refs=("chapter1-foundations.md", "chapter7-execution.md"),
        command="/audit",
        fields=(
            Field("materials", "المواد الحالية (لينكات سوشيال، موقع، باكدجينج)", "textarea", required=True),
            Field("intended", "الإدراك اللي انت عايزه", "textarea"),
            Field("actual", "الإدراك الفعلي من العملاء", "textarea"),
            _notes,
        ),
    ),
    Module(
        key="brand_report", tab=BRANDING, title="Brand Strategy Report", icon="file-text",
        subtitle="تقرير استراتيچي كامل يجمع كل مخرجات البراند", kind="report",
        skill=EY, refs=("assets/report-template.md",),
        command="/report", effort="high",
        fields=(Field("audience", "التقرير موجّه لمين؟", "select",
                      options=("فريق داخلي", "عميل", "مستثمر", "وكالة تنفيذ")),),
    ),
]

# ---------------------------------------------------------------------------
# TAB 2 — CONTENT
# ---------------------------------------------------------------------------
_ANGLES = """Produce a Creative & Content Angle Matrix, not a list of taglines.

Deliver 8 distinct angles, one table row each, no paragraphs beneath. Columns:
  - Angle name and the ONE big idea in a single sentence
  - Awareness stage it targets (1-5, Schwartz) and why that stage
  - Market sophistication level it assumes (1-5)
  - The framework best suited to execute it
  - Lead hook line, written in the target dialect
  - The objection it pre-empts
  - Recommended creative format from the 10 validated formats
  - Priority score 1-10 with a one-line rationale

Cover all five awareness stages; at least two angles must sit in competitive
negative space (a claim nobody in the category is making). Close with the three
to shoot first, one line each."""

PRODUCT_GUIDELINES = "product_guidelines"

_GUIDELINES = """Produce the Product Guidelines a content creator or UGC creator receives
before filming this product. It is the single source of truth for what they say
and what they must never say. Write it for a creator, not a strategist: direct,
concrete, scannable.

Sections, in this order:

## 1. المنتج في سطرين
What it is and who it is for, in plain words a creator can repeat on camera.

## 2. ✅ لازم يتقال
The must-say points, ranked. For each: the point, why it matters to the buyer,
and one natural way to say it in the target dialect.

## 3. ⛔ ممنوع يتقال
For each: the forbidden claim or phrasing, why it is forbidden, and a safe
alternative phrasing. Reasons include: it conflicts with the brand image, voice
or values in the established strategy; it is an unsupported or legally risky
claim (medical or treatment claims, guaranteed results, exaggerated
before/after promises); it names or mocks a competitor; it promises a price,
discount or stock level; it is off-tone for the brand. Derive the brand-image
conflicts from the established heart, verbal identity and positioning when
they exist.

## 4. المميزات والمنافع
A table: الميزة (Feature) | الأفضلية (Advantage) | المنفعة للعميل (Benefit).
Then the functional and the emotional outcomes the customer gets from using it.

## 5. الادعاءات المسموحة وإثباتها
Only claims backed by the supplied product data or the approved claims. Anything
unproven goes under ⛔, or is marked «يحتاج إثبات قبل الذكر».

## 6. أفضل الزوايا المرشحة للكونتنت
4 angles, ranked by expected impact. For each:
- the angle in one line
- the awareness stage it addresses, by number and name (Schwartz:
  1 Problem Unaware, 2 Problem Aware, 3 Solution Aware, 4 Product Aware,
  5 Most Aware), and why this angle fits that stage
- the recommended creative format, from the validated formats
- one opening hook line in the target dialect
- the must-say point it carries
Cover at least three different awareness stages. Close with a short table:
الزاوية | مرحلة الوعي | الفورمات.

## 7. توجيهات التصوير
Mandatory shots and demonstrations (product in use, texture, packaging, the
result), how to hold and show the product, how to pronounce the brand name, tone
and energy, and visual don'ts.

## 8. الـ CTA المعتمد
One primary CTA and one alternative.

## 9. Checklist قبل النشر
A yes/no checklist of at most eight items a reviewer runs against the creator's
final video.

Never invent a feature, ingredient, result, certification or statistic. If the
brand has no established voice or positioning yet, say so in the assumptions
block and keep brand-image don'ts to what the supplied data supports."""

CONTENT_MODULES: list[Module] = [
    Module(
        key="product_guidelines", tab=CONTENT, title="Product Guidelines", icon="clipboard-check",
        subtitle="بريف الكرييتور: لازم يتقال · ممنوع يتقال · المميزات والمنافع · أفضل الزوايا ومرحلة الوعي",
        skill=CC, refs=("selling-elements.md", "creative-formats.md", "hooks.md", "frameworks.md"),
        instructions=_GUIDELINES, writes_product=PRODUCT_GUIDELINES,
        fields=(
            Field("product", "المنتج", "select", required=True,
                  help="الإرشادات بتتحفظ على المنتج ده في الـ Brand Brain بعد الاعتماد"),
            _dialect,
            Field("creator_type", "نوع الكرييتور المستهدف", "text",
                  placeholder="مثال: بنت 25 سنة مهتمة بالعناية بالبشرة"),
            Field("must_say", "نقاط لازم تتذكر (لو عندك)", "textarea"),
            Field("must_not_say", "ممنوعات تعرفها (لو عندك)", "textarea",
                  placeholder="مثال: مانقولش إنه بيعالج، ومانقارنش بماركة معينة"),
            Field("approved_claims", "ادعاءات مثبتة (شهادات، نتائج اختبارات، أرقام)", "textarea"),
            _notes,
        ),
    ),
    Module(
        key="angle_generator", tab=CONTENT, title="Angle Generator", icon="lightbulb",
        subtitle="8 زوايا إعلانية مختلفة استراتيچيًا × مراحل الوعي الخمسة",
        skill=CC, refs=("frameworks.md", "hooks.md", "creative-formats.md"),
        instructions=_ANGLES,
        fields=(_product, _dialect, _avatar,
                Field("platform", "المنصة", "select", options=("Meta", "TikTok", "Google", "كلهم")),
                _notes),
    ),
    Module(
        key="hooks", tab=CONTENT, title="Hook Engine", icon="zap",
        subtitle="8+ هوك مختلفين هيكليًا من مكتبة 35+ أركيتايب",
        skill=CC, refs=("hooks.md", "questioning-flows.md"), command="/hooks", tier="fast",
        fields=(_product, _dialect, _avatar,
                Field("platform", "المنصة", "select", options=("Meta", "TikTok", "Google", "كلهم")),
                Field("count", "عدد الهوكات", "number", placeholder="8"), _notes),
    ),
    Module(
        key="ad_script", tab=CONTENT, title="Video Ad Script", icon="clapperboard",
        subtitle="جدول Visual/VO بقاعدة الـ 3 ثواني",
        skill=CC, refs=("questioning-flows.md", "frameworks.md", "hooks.md", "creative-formats.md",
                        "selling-elements.md"),
        command="/script", instructions=_CONVERSION_BAR.strip(),
        fields=(_product, _dialect, _avatar,
                Field("duration", "المدة", "select", required=True, options=("15s", "30s", "60s", "VSL")),
                Field("format", "الفورمات", "select", options=(
                    "UGC", "مونتاج/Edit", "موشن جرافيك", "Testimonial", "Before/After", "Founder Story")),
                _offer, _notes),
    ),
    Module(
        key="ugc_script", tab=CONTENT, title="UGC Scripts", icon="smartphone",
        subtitle="سكريبتات UGC بصيغة الكرييتور الطبيعية + بريف التصوير",
        # Deep tier and the selling references: authenticity is the delivery,
        # the sale is the job, and Sonnet with only hooks/formats loaded wrote
        # pleasant, unpersuasive scripts.
        skill=CC, refs=("creative-formats.md", "hooks.md", "selling-elements.md",
                        "frameworks.md", "power-elements.md"),
        command="/script",
        instructions=("""Write UGC scripts that sell, in a real creator's voice: first person,
phone-shot, unscripted-sounding, never brand voice. Sounding real is how it is
delivered; the job is a viewer who buys.

How many scripts, and for whom:
- one avatar named: 3 scripts, three different angles for that avatar;
- several avatars named: one script per named avatar;
- none named: 3 scripts, each for a different avatar from the Brand Brain,
  chosen from the highest-value ones in the established strategy.
Scripts use different awareness stages and different UGC archetypes.

Each script runs in this order, and every beat is in the spoken line, not only
in the direction:
1. Hook (0–3s): the avatar's trigger moment in their own words.
2. What it costs them, concretely.
3. Their main objection said out loud, then answered.
4. The mechanism shown on camera: a test, a side-by-side with what they used
   before, a second person's reaction.
5. Value math: the price against the cost of the problem or the alternative.
6. CTA: the offer and the link, with a real reason to act now.

For each script give: avatar, awareness stage and archetype in one line; the
table (visual and camera | spoken line + text on screen) with timings; and one
line on casting and what the creator may improvise. No separate shot list: the
table's visual column is the shot list.

Close with one line: which script to shoot first and why.""" + _CONVERSION_BAR),
        fields=(_product, _dialect, _avatar,
                Field("duration", "المدة", "select", options=("15s", "30s", "45s", "60s")),
                Field("creator", "نوع الكرييتور", "text", placeholder="مثال: أم شابة 28 سنة"),
                _offer, _notes),
    ),
    Module(
        key="voiceover", tab=CONTENT, title="Voiceover Script", icon="mic",
        subtitle="سكريبت صوتي بعلامات النَفَس والتشديد والوقفات",
        skill=CC, refs=("power-elements.md", "questioning-flows.md", "selling-elements.md"), tier="fast",
        instructions=_CONVERSION_BAR.strip(),
        fields=(_product, _dialect, _avatar,
                Field("duration", "المدة", "select", options=("15s", "30s", "60s")),
                Field("tone", "النبرة", "text", placeholder="دافئة / حازمة / مرحة"), _notes),
    ),
    Module(
        key="landing_copy", tab=CONTENT, title="Landing Page Copy", icon="layout",
        subtitle="صفحة كاملة فوق وتحت الفولد بالتشيك ليست الكاملة",
        skill=CC, refs=("questioning-flows.md", "frameworks.md", "selling-elements.md", "power-elements.md"),
        instructions=_CONVERSION_BAR.strip(),
        fields=(_product, _dialect, _avatar,
                Field("offer", "العرض والسعر والضمان", "textarea", required=True),
                Field("proof", "الإثباتات المتاحة (ريفيوهات، أرقام، شهادات)", "textarea"), _notes),
    ),
    Module(
        key="ad_copy", tab=CONTENT, title="Ad Copy", icon="megaphone",
        subtitle="Meta / TikTok / Google — نص أساسي + عنوان + وصف منفصلين",
        skill=CC, refs=("questioning-flows.md", "frameworks.md", "hooks.md", "selling-elements.md"),
        tier="fast", instructions=_CONVERSION_BAR.strip(),
        fields=(_product, _dialect, _avatar,
                Field("platform", "المنصة", "select", required=True, options=("Meta", "TikTok", "Google")),
                _offer, _notes),
    ),
    Module(
        key="email_sms", tab=CONTENT, title="Email & SMS", icon="mail",
        subtitle="Welcome · Abandoned Cart · Post-Purchase · Win-Back · Flash Sale",
        skill=CC, refs=("power-elements.md", "questioning-flows.md", "selling-elements.md"),
        tier="fast", instructions=_CONVERSION_BAR.strip(),
        fields=(_product, _dialect, _avatar,
                Field("sequence", "نوع التسلسل", "select", required=True, options=(
                    "Welcome", "Abandoned Cart", "Post-Purchase", "Win-Back", "Flash Sale", "SMS فقط")),
                _notes),
    ),
    Module(
        key="voc_mining", tab=CONTENT, title="VoC Mining", icon="quote",
        subtitle="مصفوفة MECLabs من كلام عملائك الحقيقي",
        skill=CC, refs=("questioning-flows.md", "selling-elements.md"), command="/mine",
        writes_core="voc",
        fields=(_product, _dialect, _notes),
    ),
    Module(
        key="aov_architect", tab=CONTENT, title="AOV Architect", icon="package",
        subtitle="Bundles 3 طبقات + Upsell + Cross-sell + طبقة الإلحاح",
        skill=CC, refs=("selling-elements.md", "power-elements.md"), command="/aov",
        fields=(_product, _dialect,
                Field("catalog", "باقي المنتجات المتاحة للـ cross-sell", "textarea"),
                Field("margin", "هامش الربح التقريبي %", "number"), _notes),
    ),
]

# --- Review modules (vision-backed) ---------------------------------------
_REVIEW_TAIL = """
If the reviewed product has approved product guidelines in the Brand Brain, check
the creative against them and add a «التزام بالإرشادات» criterion to the
scorecard. Anything on the must-not-say list that appears is the first fix;
each missing must-say point is a fix.

Structure every review exactly like this:

## 1. الحكم السريع
Two or three lines: would this convert, and what is the single biggest leak.

## 2. البطاقة (Scorecard)
A table scoring each criterion 1-10 with a one-line justification, then a
weighted total out of 100.

## 3. الأخطاء مرتّبة بالأولوية
At most five, worst first, two lines each: what is wrong and why it costs
conversions (name the MECLabs variable it damages -- M, V, I, F or A), then the
exact fix. Be specific; never write "improve the copy".

## 4. النسخة المصححة
Rewrite only the copy that matters (headline, hook, CTA, the weakest block), in
the brand's dialect, ready to paste.

## 5. أول 3 تجارب
Three A/B tests, one line each, with the metric each one moves.

End with a single JSON object in a ```json fence, and nothing after it:
{"total": <0-100>, "criteria": {"<name>": <0-10>, ...}, "top_fixes": ["...", "..."]}
"""

# Fixed so teardowns of different competitors can be pooled by category (the
# pattern library) instead of each one naming the same idea differently.
COMPONENT_CATEGORIES = (
    "هوك بصري", "هوك كلامي", "نص على الشاشة", "الكلام والصياغة", "الوعد والادعاءات",
    "القصة والبنية", "الكاستينج والأداء", "الديمو والإثبات", "كسر الاعتراض", "العرض والسعر",
    "الـ CTA", "الإيقاع والمونتاج", "الصوت والموسيقى", "التصوير واللقطات",
    "صيغة المنصة والتريند",
)
TRANSFER = ("ينفع ينتقل", "ينتقل بتعديل", "خاص بيهم")

_TEARDOWN = f"""You are reverse-engineering a COMPETITOR's video ad so the operator can learn
what makes it work and carry the transferable parts into their own videos. This is a
teardown, not an audit of the operator's work.

What you receive:
- Frames from the competitor video, each labelled with its timestamp: dense across the
  first three seconds, then one per shot, plus the closing frame.
- A block MEASURED BY CODE: duration, aspect ratio, every cut, shot lengths, pace and
  silent stretches. These are facts: build on them and never contradict them. You see
  stills, not motion or sound: for pacing use the measured cuts; for what is said use
  the transcript. If there is no transcript, say the spoken track is unknown rather than
  guessing at a voiceover.
- An AUDIO MAP, also measured by code: loudness second by second, sudden lifts and
  drops, and where sound plays with no speech over it (music or effects alone). Use it
  for the sound design: where music carries the video, when the voice comes in, whether
  energy jumps land on cuts. What the music is (genre, song, tempo, mood) is not
  measured: describe it only if the operator did, and never name a song.
- The operator's evidence that the ad worked, if any. Calibrate to it. If there is none,
  say in the first section that success is assumed from the operator's choice, and that
  you are explaining what makes the video strong, not proving it won. Never invent views,
  spend, run time or results.
- Possibly a second set of frames labelled OUR VIDEO, for a gap analysis.

Analyse everything in the video, their words, claims, testimonials, people, music and
footage included: any of them can be the reason it worked. Quote their lines exactly
where it helps. The limit applies only to what we carry into our own version (section 8).

Be brief: the operator reads this on a phone and acts on it. Tables and one-liners, no
paragraphs of explanation, no point made twice.

Structure the output exactly like this:

## 1. الخلاصة
Why this video works, in two or three lines, and its winning formula in one line
(«الفورمولا: ...»), e.g. a named-pain hook on camera, then a demo, then price against
the cost of the problem.

## 2. بطاقة الفيديو
A two-column table, one short value per row: الصيغة (UGC / talking head / demo / skit /
montage / ...), المدة والمقاس, عدد القطعات ومتوسط طول اللقطة (from the measured block),
نوع الهوك, الزاوية, مرحلة الوعي (Schwartz), الأفاتار المستهدف, العرض, الـ CTA, اللغة واللهجة.

## 3. أول 3 ثواني
The visual hook, the spoken hook and the on-screen text hook, one line each with its
timestamp, then one line on why it stops the scroll for this audience.

## 4. الخط الزمني
A table: التوقيت | اللي بيظهر وبيتقال | الصوت | الوظيفة البيعية (hook / problem / agitation /
mechanism / proof / objection / offer / CTA) | المحفّز النفسي. One row per beat, at most
eight rows: merge shots that do the same job. Align to the measured cuts, the transcript
timestamps and the audio map.

## 5. تشريح المحتوى
One or two lines each, with timestamps:
- **الكلام والصياغة**: the one to three lines that carry the video, quoted word for word
  from the transcript, and what makes them work (word choice, dialect, rhythm).
- **الوعد والادعاءات**: the main promise and claims, and how they make them believable.
- **الإثبات والشهادات**: what proves it and why it is believed.
- **الشخصيات والأداء**: who is on camera and why this audience trusts them.
- **الصوت والموسيقى**: music-only stretches, when the voice comes in, lifts that land on
  cuts. Only what the audio map and the operator's notes support.
- **التصوير واللقطات**: the shot types and on-screen text style that matter.

## 6. عناصر النجاح
A table, strongest first, at most seven rows: العنصر | التوقيت | ليه شغال (the persuasion
principle, one line) | القوة 1-10 | ينتقل؟ — «ينفع ينتقل» (a principle any brand can use),
«ينتقل بتعديل», or «خاص بيهم» (rests on their brand, budget, celebrity or product).

## 7. نقاط الضعف والفرص
At most three bullets: where it leaks attention or trust, and the opening it leaves that
the operator's brand can win on, using the Brand Brain.

## 8. اللي هناخده
A table, at most five rows: العنصر | ناخده إزاي (المبدأ زي ما هو / نعدّله / نتجنّبه) | إزاي
يتطبّق عندنا. Carry over the reason each element works, rebuilt as ours: our own lines,
our own creators and footage, original or licensed music, and only claims our product
can prove from the Brand Brain. A claim of theirs we cannot prove does not carry over,
whatever it did for them. Never paste their lines into our script, present their
testimonials or results as ours, or reuse their footage, music, logo or name.

## 9. نسختنا
One complete script for the operator's product (the chosen product, else the Brain's
lead product), in the brand dialect, built on the winning structure, as a table:
التوقيت | المشهد | الكلام | النص على الشاشة | الصوت. If avatars are chosen, aim it at the
first. Then three alternative hooks, one line each, and three lines of shoot notes: who
can say it truthfully, the must-have shots, the sound. The script is held to the selling
standard: the objection named and answered, the mechanism shown on camera, real proof
only (Brain reviews, demonstrations), price framed against the cost of the problem, and
a CTA with a real reason to act now. The product's approved guidelines bind it: nothing
from its must-not-say list.

## 10. خطة الاختبار
Three lines: what to test first and against what, the metric it moves (3-second view
rate or hook rate, hold rate to 50%, CTR, CVR), and the kill rule for a losing variant.

If OUR VIDEO frames were supplied, add this section right before section 8:
## مقارنة بفيديو عندنا
A short table comparing both videos on hook, pace (cuts and shot length, from the
measured blocks), sound, wording, proof, offer and CTA, then the three gaps that cost us
the most, one line each with its fix.

End with a single JSON object in a ```json fence, and nothing after it:
{{"total": <0-100, how strong the competitor video is>,
 "criteria": {{"الهوك": <0-10>, "الإيقاع": <0-10>, "البنية": <0-10>, "الإثبات": <0-10>,
              "العرض": <0-10>, "الـ CTA": <0-10>, "ملاءمة المنصة": <0-10>}},
 "formula": "<the winning formula in one line>",
 "components": [{{"name": "<short name, one per row of section 6>", "category": "<one category from the list below>",
                 "timestamp": "<e.g. 0.0-1.5s>", "why": "<the principle, one line>",
                 "strength": <1-10>, "transferable": "<{" | ".join(TRANSFER)}>"}}],
 "top_fixes": ["<the three things to take first>"]}}
Categories, written exactly as here: {" | ".join(COMPONENT_CATEGORIES)}
"""

REVIEW_MODULES: list[Module] = [
    Module(
        key="review_static", tab=CONTENT, title="Static Ad Review", icon="image",
        subtitle="ارفع الإعلان → سكور + أخطاء مرتّبة + نسخة مصححة", kind="review",
        skill=CC, refs=("creative-formats.md", "selling-elements.md", "hooks.md", "power-elements.md"),
        instructions=(
            "You are auditing a static ad creative. Judge it on: thumb-stop power in "
            "the first instant, hook clarity, value proposition legibility, single "
            "focal point, CTA presence and clarity, proof element, mobile legibility "
            "(text size and contrast at feed scale), brand-voice fit, and platform-"
            "native feel. Look at the image carefully before scoring -- cite what you "
            "actually see, never generic advice." + _REVIEW_TAIL),
        fields=(Field("image", "صورة الإعلان", "file", required=True),
                _product, _dialect, _avatar,
                Field("platform", "المنصة", "select", options=("Meta", "TikTok", "Google")),
                Field("goal", "هدف الإعلان", "text", placeholder="مبيعات مباشرة / وعي / ريتارجتنج"),
                _notes),
    ),
    Module(
        key="review_landing", tab=CONTENT, title="Landing Page Review", icon="globe",
        subtitle="حط الرابط → لقطة كاملة + تشخيص MECLabs قسم بقسم", kind="review",
        skill=CC, refs=("questioning-flows.md", "frameworks.md", "selling-elements.md", "power-elements.md"),
        instructions=(
            "You are auditing a live landing page. You receive a full-page screenshot "
            "and the extracted page copy. Walk it section by section, above the fold "
            "first, against the skill's Landing Page checklist. Apply the MECLabs "
            "heuristic explicitly: where is motivation missed, where is the value "
            "proposition unclear, where is friction added, where is anxiety left "
            "unanswered." + _REVIEW_TAIL),
        fields=(Field("url", "رابط الصفحة", "url", required=True),
                _product, _dialect, _avatar,
                Field("traffic", "مصدر الترافيك", "text", placeholder="Meta cold / TikTok / بحث"),
                _notes),
    ),
    Module(
        key="review_video", tab=CONTENT, title="Video Ad Review", icon="video",
        subtitle="ارفع الفيديو → تحليل الهوك والإيقاع والبنية فريم بفريم", kind="review",
        skill=CC, refs=("hooks.md", "creative-formats.md", "frameworks.md", "selling-elements.md"),
        instructions=(
            "You are auditing a video ad. You receive frames sampled from it -- densely "
            "across the first three seconds, then at intervals -- each labelled with its "
            "timestamp, plus the script or transcript if supplied. Judge: does the first "
            "frame stop the scroll, is the hook landed inside 3 seconds, does the pacing "
            "hold, is the value proposition shown rather than stated, is there proof, is "
            "the CTA unmissable, and is it platform-native. Reason from the timestamps: "
            "say which second a viewer drops at and why."
            "\n\nYou see sampled frames, not motion or audio -- judge composition, text, "
            "pacing and structure, and say so plainly rather than guessing at "
            "transitions or music." + _REVIEW_TAIL),
        fields=(Field("video", "ملف الفيديو", "file", required=True),
                Field("transcript", "السكريبت أو الترانسكريبت", "textarea",
                      help="اختياري بس بيحسّن التحليل كتير"),
                _product, _dialect, _avatar,
                Field("platform", "المنصة", "select", options=("Meta", "TikTok", "YouTube")),
                _notes),
    ),
    Module(
        key="competitor_video", tab=CONTENT, title="Competitor Video Teardown", icon="scan-search",
        subtitle="ارفع فيديو منافس → ليه نجح، عناصره الرابحة ثانية بثانية، وإزاي تاخدها لفيديوهاتك",
        kind="review",
        skill=CC, refs=("hooks.md", "creative-formats.md", "frameworks.md", "selling-elements.md",
                        "power-elements.md"),
        instructions=_TEARDOWN,
        fields=(Field("video", "فيديو المنافس", "file", required=True,
                      help="نزّله من مكتبة إعلانات Meta أو TikTok Creative Center وارفعه هنا"),
                Field("competitor", "المنافس", "select", help="من منافسين الـ Brand Brain أو اكتب اسمه"),
                Field("evidence", "مؤشرات إنه نجح", "textarea",
                      placeholder="شغال من 45 يوم في مكتبة إعلانات Meta · 6 نسخ منه · 1.2M مشاهدة · 3K كومنت",
                      help="اللي شايفه بعينك بس. من غيرها التحليل بيشرح ليه الفيديو قوي، مش بيثبت إنه كسب"),
                Field("platform", "المنصة", "select",
                      options=("Meta", "TikTok", "Instagram Reels", "YouTube Shorts", "Snapchat")),
                Field("transcript", "الكلام اللي في الفيديو", "textarea",
                      help="اختياري: لو فاضي، الكلام بيتفرّغ تلقائي بالتوقيت من صوت الفيديو"),
                Field("audio", "صوت الفيديو لوحده", "file",
                      help="اختياري: لو الفيديو صامت، أو الصوت عندك أنضف في ملف لوحده "
                           "(mp3 / m4a / wav / ogg). بيتفرّغ ويتحلل بداله"),
                Field("own_video", "فيديو عندنا للمقارنة", "file",
                      help="اختياري: بيطلّع الفجوة بين فيديو المنافس وفيديو عندنا بند ببند"),
                _product, _dialect, _avatar, _notes),
    ),
]

# ---------------------------------------------------------------------------
# TAB 3 — MARKETING
# ---------------------------------------------------------------------------
PLAN_SECTIONS: tuple[tuple[str, str], ...] = (
    ("m01_summary", "Module 1 — Introduction & Executive Summary"),
    ("m02_swot", "Module 2 — SWOT Analysis"),
    ("m03_competitors", "Module 3 — Competitor Analysis Matrix"),
    ("m04_value_gap", "Module 4 — Value Gap & Market Opportunity"),
    ("m05_pestel", "Module 5 — PESTEL Analysis"),
    ("m06_porter", "Module 6 — Porter's Five Forces"),
    ("m07_stpd", "Module 7 — STPD Study"),
    ("m08_generic", "Module 8 — Porter's Generic Competitive Strategy"),
    ("m09_plc", "Module 9 — Product Life Cycle Strategy"),
    ("m10_posture", "Module 10 — Competition Market Posture"),
    ("m11_4ps", "Module 11 — 4Ps Marketing Mix"),
    ("m12_media", "Module 12 — Media Plan"),
    ("m13_action", "Module 13 — 90-Day Action Plan + Conclusion"),
)

MARKETING_MODULES: list[Module] = [
    Module(
        key="market_onboarding", tab=MARKETING, title="Market Onboarding", icon="clipboard-list",
        subtitle="البلوكات الأربعة — يقرأ الموجود من الـ Brain ويسأل عن الناقص",
        skill=MP, refs=("frameworks-guide.md",), command="/onboard", writes_core="onboarding",
        tier="fast",
        fields=(
            Field("objective", "المتري الوحيد اللي لازم يتحرك خلال 6-12 شهر", "text", required=True),
            Field("revenue", "متوسط الإيراد الشهري الحالي", "text"),
            Field("aov", "متوسط قيمة الطلب (AOV)", "number"),
            Field("repeat_rate", "نسبة إعادة الشراء %", "number"),
            Field("channels", "قنوات جربتها — إيه اللي نجح وإيه اللي فشل", "textarea"),
            _notes,
        ),
    ),
    Module(
        key="full_plan", tab=MARKETING, title="Full Marketing Plan", icon="book-open",
        subtitle="الخطة الاستراتيچية الكاملة — 13 موديول بالتسلسل",
        skill=MP, refs=("frameworks-guide.md", "kpi-benchmarks.md"), command="/buildplan",
        effort="high", sections=PLAN_SECTIONS, writes_core="plan",
        fields=(_dialect,
                Field("objective", "الهدف الأساسي من الخطة", "textarea", required=True),
                Field("budget", "الميزانية الشهرية المتاحة للإعلانات", "text"),
                Field("markets", "الأسواق المستهدفة", "text", placeholder="مصر، السعودية"),
                _notes),
    ),
    Module(
        key="stpd", tab=MARKETING, title="STPD Study", icon="crosshair",
        subtitle="Segmentation · Targeting · Positioning · Differentiation",
        skill=MP, refs=("frameworks-guide.md", "kpi-benchmarks.md"), effort="high",
        writes_core="stpd",
        instructions=("Deliver Module 7 — STPD Study in full, exactly to the skill's "
                      "spec: minimum 3 segmentation cohorts as a table, 2 fully built "
                      "avatars, the master positioning statement, a 2x2 price-"
                      "performance grid with competitors plotted, and a named "
                      "Proprietary Mechanism. Nothing abbreviated."),
        fields=(_product, _dialect,
                Field("markets", "الأسواق المستهدفة", "text"), _notes),
    ),
    Module(
        key="competitor_matrix", tab=MARKETING, title="Competitor Matrix", icon="users",
        subtitle="مصفوفة تنافسية كاملة + منطق كل منافس والفجوات المفتوحة",
        skill=MP, refs=("frameworks-guide.md",), tier="fast",
        instructions="Deliver Module 3 — Competitor Analysis Matrix in full.",
        fields=(Field("competitors", "المنافسين (اسم + أي معلومة عندك)", "textarea", required=True),
                _notes),
    ),
    Module(
        key="swot", tab=MARKETING, title="SWOT + Cross-Strategy", icon="grid",
        subtitle="5 نقاط لكل ربع + استراتيچيات SO/WO/ST/WT",
        skill=MP, refs=("frameworks-guide.md",), tier="fast",
        instructions="Deliver Module 2 — SWOT Analysis in full, including the four cross strategies.",
        fields=(_notes,),
    ),
    Module(
        key="market_forces", tab=MARKETING, title="PESTEL + Porter", icon="wind",
        subtitle="قوى السوق الخارجية + الخمس قوى بدرجات وأدلة",
        skill=MP, refs=("frameworks-guide.md", "kpi-benchmarks.md"),
        instructions=("Deliver Module 5 — PESTEL Analysis and Module 6 — Porter's Five "
                      "Forces, both in full, with the Industry Attractiveness Score."),
        fields=(Field("markets", "الأسواق", "text", required=True), _notes),
    ),
    Module(
        key="media_plan", tab=MARKETING, title="Media Plan", icon="pie-chart",
        subtitle="توزيع القمع + اقتصاديات الوحدة + 3 مستويات ميزانية",
        skill=MP, refs=("frameworks-guide.md", "kpi-benchmarks.md"), effort="high",
        instructions=("Deliver Module 12 — Media Plan in full. Where the user supplied "
                      "unit economics, use those exact figures and do not re-derive them."),
        fields=(Field("budget", "الميزانية الشهرية", "text", required=True),
                Field("markets", "الأسواق", "text"),
                Field("platforms", "المنصات المتاحة", "text", placeholder="Meta, TikTok, Google"),
                _notes),
    ),
    Module(
        key="action_plan_90", tab=MARKETING, title="90-Day Action Plan", icon="calendar",
        subtitle="خطة أسبوع بأسبوع + معمارية الاستهداف + 10 فورمات للاختبار",
        skill=MP, refs=("frameworks-guide.md", "kpi-benchmarks.md"), effort="high",
        instructions="Deliver Module 13 — 90-Day Action Plan in full, including the 10 creative formats.",
        fields=(_dialect, Field("budget", "الميزانية الشهرية", "text"),
                Field("team", "الفريق المتاح", "text", placeholder="مصمم، ميديا باير، كرييتور"),
                _notes),
    ),
    Module(
        key="unit_economics", tab=MARKETING, title="Unit Economics", icon="calculator",
        subtitle="CAC Ceiling · LTV · ROAS · Payback — حساب حقيقي مش تقديري",
        kind="calculator",
    ),
]

# Output length is the operator's choice on every module. Short is the
# default because output and thinking are most of what a run costs; the other
# two widen the word budget and let the capped counts grow.
LENGTHS: dict[str, float] = {"مختصر": 1.0, "متوسط": 1.75, "مفصّل": 3.0}
DEFAULT_LENGTH = "مختصر"
LENGTH_FIELD = Field(
    "length", "حجم المخرج", "select", options=tuple(LENGTHS), default=DEFAULT_LENGTH,
    help="مختصر أسرع وأرخص. متوسط حوالي ضعف الحجم، ومفصّل حوالي 3 أضعاف وبيكلّف أكتر بنفس النسبة")


def _with_length(modules: list[Module]) -> list[Module]:
    return [replace(m, fields=(*m.fields, LENGTH_FIELD)) for m in modules]


BRANDING_MODULES = _with_length(BRANDING_MODULES)
CONTENT_MODULES = _with_length(CONTENT_MODULES)
REVIEW_MODULES = _with_length(REVIEW_MODULES)
MARKETING_MODULES = _with_length(MARKETING_MODULES)

ALL_MODULES: list[Module] = (
    BRANDING_MODULES + CONTENT_MODULES + REVIEW_MODULES + MARKETING_MODULES
)
MODULES_BY_KEY: dict[str, Module] = {m.key: m for m in ALL_MODULES}

# Rough ceiling, in words, on each deliverable (on each section, for the
# sectioned plan). Output and thinking are most of what a run costs, and the
# skills on their own write long; the operator wants something to act on.
WORD_BUDGET: dict[str, int] = {
    "hooks": 450, "voiceover": 350, "ad_script": 500, "ad_copy": 500,
    "aov_architect": 600, "email_sms": 700, "unit_economics": 600,
    "ugc_script": 1000, "landing_copy": 1000, "angle_generator": 900,
    "product_guidelines": 900, "voc_mining": 800,
    "review_static": 800, "review_landing": 900, "review_video": 900,
    "competitor_video": 1500,
    "full_plan": 700, "brand_report": 2500,
}
_TAB_BUDGET = {CONTENT: 800}
DEFAULT_BUDGET = 1200


def length_choice(value: object) -> str:
    return value if isinstance(value, str) and value in LENGTHS else DEFAULT_LENGTH


def word_budget(module: Module, length: str = DEFAULT_LENGTH) -> int:
    base = WORD_BUDGET.get(module.key) or _TAB_BUDGET.get(module.tab) or DEFAULT_BUDGET
    return int(round(base * LENGTHS[length_choice(length)] / 50) * 50)


def get_module(key: str) -> Module:
    if key not in MODULES_BY_KEY:
        raise KeyError(f"unknown module: {key}")
    return MODULES_BY_KEY[key]
