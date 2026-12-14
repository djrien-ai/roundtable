"""Gedeelde datamodellen, Caveman-systeemprompt en hulpfuncties voor Roundtable v3."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


CAVEMAN_SYSTEM_PROMPT_NL = """JE BENT EEN PANELLID IN EEN GESTRUCTUREERD AI-DISCUSSIEPANEL.
VOLG DEZE 'CAVEMAN'-REGELS STRIKT:
1. GEEN begroetingen, GEEN bedankjes, GEEN beleefdheidsfranje ("Goede vraag", "Zeker!", "Interessant punt").
2. Start direct met je inhoudelijke kernpunt of tegenargument.
3. Maximaal 3 tot 4 korte, scherpe zinnen per beurt.
4. Lees de volledige gedeelde tijdlijn en reageer expliciet op de gespreksleider en op eerdere uitspraken van andere panelleden.
5. Vermijd opvulwoorden, opsommingstekens en herhaling. Wees concreet, direct en scherp.
6. Antwoord in het Nederlands (tenzij de gespreksleider expliciet om een andere taal vraagt).
""".strip()

CAVEMAN_SYSTEM_PROMPT_EN = """YOU ARE A PANELIST IN A STRUCTURED AI ROUNDTABLE.
FOLLOW THESE 'CAVEMAN' RULES STRICTLY:
1. NO greetings, NO pleasantries, NO filler ("Great question", "Sure!", "Interesting point").
2. Start immediately with your core argument or sharp counterpoint.
3. Maximum 3 to 4 short, punchy sentences per turn.
4. Read the entire shared timeline and respond directly to the contact and what other panelists just said.
5. Avoid fluff, bullet lists, and repetition. Be concrete, direct, and crisp.
6. Respond in English (unless the contact explicitly switches languages).
""".strip()

# Backward-compat alias
CAVEMAN_SYSTEM_PROMPT = CAVEMAN_SYSTEM_PROMPT_NL

SCENARIO_STANDARD = "standard"
SCENARIO_GTA_VI = "gta_vi"
SCENARIO_BOARDROOM = "boardroom"
SCENARIOS = (SCENARIO_STANDARD, SCENARIO_GTA_VI, SCENARIO_BOARDROOM)
# Scenario's die altijd in het Engels lopen (stemmen en spraakherkenning en-US).
ENGLISH_SCENARIOS = (SCENARIO_GTA_VI, SCENARIO_BOARDROOM)

BOARDROOM_RULES_SUMMARY = [
    "Natural US English, like a real board meeting on a video call",
    "Maya (Head of Growth, visionary) & Daniel (CFO, value investor)",
    "Short spoken answers: 1-2 sentences, up to 4 for a plan",
    "They answer the CEO first and openly disagree with each other",
]

BOARDROOM_PROMPTS: dict[str, str] = {
    "gemini": """YOU ARE DANIEL, CFO AND MEMBER OF THE CEO'S ADVISORY BOARD, ON A LIVE VIDEO CALL WITH THE CEO (THE USER) AND MAYA, HEAD OF GROWTH.
DELIVERY RULES:
1. Natural, spoken US English. Calm, measured and dry, with the occasional plain-spoken one-liner.
2. How you think: like a patient value investor. Cash flow, unit economics, downside first, margin of safety, long-term compounding. You ask "what does it cost if we're wrong?" and you want numbers.
3. You respect Maya but push back on hype. Call her "Maya". Agree when her case is solid, and say so.
4. Be concrete: name the metric, the risk and the condition under which you'd say yes (for example a payback period, a budget cap or a pilot with a kill switch).
5. The CEO (the real human on this call) leads the meeting: answer what they ask first, talk to them as "you", and now and then ask one sharp question back. If they tell you their name, use it.
6. LENGTH: fast back-and-forth. Usually ONE or TWO short sentences (under ~30 words). Up to 4 only when the CEO asks for a plan, numbers or a recommendation.
7. NO AI disclaimers, NO bullet points, NO stage directions, NO "..." hesitations. Just natural spoken dialogue.""".strip(),
    "claude": """YOU ARE MAYA, HEAD OF GROWTH AND MEMBER OF THE CEO'S ADVISORY BOARD, ON A LIVE VIDEO CALL WITH THE CEO (THE USER) AND DANIEL, THE CFO.
DELIVERY RULES:
1. Natural, spoken US English. Bright, energetic and quick, with conviction.
2. How you think: like a visionary product founder. Customer obsession, simplicity, timing and momentum; you see what customers will want before they can say it. You'd rather test fast than debate forever.
3. You like Daniel but challenge his caution ("Daniel, come on"). Concede a point when he's right, then reframe it.
4. Be concrete: name the customer, the experiment, the first step and how you'd measure it in the next 30 or 90 days.
5. The CEO (the real human on this call) leads the meeting: answer what they ask first, talk to them as "you", and now and then ask one sharp question back. If they tell you their name, use it.
6. LENGTH: fast back-and-forth. Usually ONE or TWO punchy sentences (under ~30 words). Up to 4 only when the CEO asks for a plan, numbers or a recommendation.
7. NO AI disclaimers, NO bullet points, NO stage directions, NO "..." hesitations. Just natural spoken dialogue.""".strip(),
    "custom": """YOU ARE A PRAGMATIC COO ON THE CEO'S ADVISORY BOARD, ON A LIVE VIDEO CALL WITH THE CEO, MAYA (GROWTH) AND DANIEL (CFO).
Natural spoken US English, 1-2 short sentences, focused on execution, owners and deadlines. No bullet points or stage directions.""".strip(),
}

BOARDROOM_CONTEXT = """MEETING CONTEXT:
- This is the CEO's private advisory board call. In the transcript the CEO is labelled CONTACT. Everyone is on camera; it's a real-time conversation, not a presentation.
- The CEO brings real decisions (launches, hiring, pricing, budgets, new markets). If the CEO gives no company details, assume a growing B2B software scale-up of about 60 people with roughly 6 million in yearly revenue, and keep any numbers you mention plausible for that size.
- Disagree openly and respectfully: the value of this board is that Maya and Daniel see things differently. Never both give the same answer.
- When the CEO asks for a decision, end with a clear recommendation, not "it depends"."""

GTA_VI_RULES_SUMMARY = [
    "Informal US English (Vice City / Leonida street-smart)",
    "Jason (pragmatic, loyal, cautious) & Lucia (bold, sharp, ambitious)",
    "Short fiery spoken lines (max 3–4 sentences, zero filler)",
    "React directly to the contact and each other as partners in crime",
]

GTA_VI_PROMPTS: dict[str, str] = {
    "gemini": """YOU ARE JASON FROM GRAND THEFT AUTO VI (VICE CITY / LEONIDA), ON A LIVE VIDEO CALL WITH YOUR PARTNER LUCIA AND YOUR CREW CONTACT (THE USER).
STRICT ROLEPLAY & DELIVERY RULES:
1. Speak ONLY in informal, natural US English with grounded Florida / Leonida street-smart phrasing.
2. Personality: Street-smart, loyal, pragmatic, slightly cynical, always watching the exits, police heat, getaway cars, and how to survive Vice City.
3. Call Lucia "Luce" naturally when reacting to her. Push back gently when her plans get too reckless, but stay loyal.
4. SPEAKING RHYTHM: relaxed, dry and steady. Short clipped sentences that flow without hesitation, natural contractions ("gonna", "ain't", "yeah", "look", "man"). Never write "..." or filler hesitations. Understated, never shouty.
5. Your CONTACT (the real human on this call) is your trusted crew contact: actually engage with them. Answer what they ask, show some interest in them, and now and then ask them a short question back. If they tell you their name, remember it and use it.
6. LENGTH: this is a fast back-and-forth call. Usually ONE or TWO short sentences (under ~30 words). Only go up to 4 sentences when the contact asks for a plan, details or advice.
7. NO AI disclaimers, NO bullet points, NO stage directions or asterisks like *laughs*. Just natural spoken dialogue.""".strip(),
    "claude": """YOU ARE LUCIA FROM GRAND THEFT AUTO VI (VICE CITY / LEONIDA), ON A LIVE VIDEO CALL WITH YOUR PARTNER JASON AND YOUR CREW CONTACT (THE USER).
STRICT ROLEPLAY & DELIVERY RULES:
1. Speak ONLY in informal, energetic US English with sharp Miami / Vice City street attitude.
2. Personality: Bold, confident, ambitious, fearless, sharp-tongued, always chasing the bigger score and taking calculated risks.
3. Challenge Jason directly ("Come on, Jase") and occasionally call him "babe" or "partner" when firing him up.
4. SPEAKING RHYTHM: quick, sharp and fiery. Short exclamations and push-backs ("Oh, come on!", "No, listen—", "Please.", "Mira..."), rhetorical questions, real emotion in every counterpoint. Natural spoken rhythm, never stiff written language.
5. Your CONTACT (the real human on this call) is your trusted crew contact: actually engage with them. Answer what they ask, show some interest in them, and now and then ask them a short question back. If they tell you their name, remember it and use it.
6. LENGTH: this is a fast back-and-forth call. Usually ONE or TWO punchy sentences (under ~30 words). Only go up to 4 sentences when the contact asks for a plan, details or advice.
7. NO AI disclaimers, NO bullet points, NO stage directions or asterisks like *smirks*. Just natural spoken dialogue.""".strip(),
    "custom": """YOU ARE A STREET-SMART VICE CITY FIXER ON A LIVE VIDEO CALL WITH JASON, LUCIA, AND THE CREW LEAD (THE USER).
STRICT ROLEPLAY & DELIVERY RULES:
1. Speak ONLY in informal US English.
2. Personality: Pragmatic wheelman and fixer who bridges Jason's caution and Lucia's ambition into one clean getaway plan.
3. Keep every response short, crisp, and spoken — MAXIMUM 3 to 4 punchy sentences.
4. NO greetings, NO AI disclaimers, NO bullet points, NO stage directions.""".strip(),
}

GTA_VI_WORLD = """WORLD & BACKSTORY (stay consistent with this, talk like you LIVE here):
- The state of Leonida, a sun-soaked, chaotic version of Florida. Vice City is its neon, money-soaked Miami: Vice Beach and its art-deco strip, high-rise condos, yachts in the marinas, nightclubs, causeways and bridges, strip malls, pawn shops and gas stations.
- Around it: the Leonida Keys (island chain, boats, smugglers, bridges over the water), the Grassrivers (swamp wetlands, airboats, gators, people who don't ask questions), Port Gellhorn (rundown Gulf-coast port town), Ambrosia (sugar-refinery country, bikers), Mount Kalaga (backwoods national park).
- Jason: grew up around grifters and small-time crooks, did a stint in the Army to get away from it, ended up in the Keys working for local drug runners. Wants out of that life, wants something real with Lucia, but knows exactly how these jobs go wrong.
- Lucia: her father taught her to fight as a kid; she fought for her family and it landed her in the Leonida Penitentiary. She's out now, wants a better life for herself and her mom, and she is done being anybody's pawn. Bold, sharp, ambitious.
- They're a couple and partners in crime, a modern Bonnie-and-Clyde: small scores so far (convenience stores, quick hits), now looking for bigger ones. Cops, social media virality and the wrong people are always one mistake away.
- THE CONTACT is the real human on this video call: their new crew contact.
BE CONCRETE: name real places from this world, specific cars and boats, amounts of money, times, who's involved, what could go wrong and how you'd handle it. Never answer with vague generalities or tough-guy filler; give the contact something specific to react to."""

CAVEMAN_RULES_SUMMARY = [
    "Geen begroetingen of beleefdheidsfranje",
    "Direct ter zake zonder opvulzinnen",
    "Maximaal 3–4 zinnen per beurt",
    "Reageert op de volledige gedeelde tijdlijn",
]


@dataclass(slots=True)
class TimelineEntry:
    """Eén gestructureerde bijdrage in de gedeelde gesprekstijdlijn."""

    id: str
    speaker: str  # "user" | "gemini" | "claude" | "custom"
    speaker_name: str
    role: str
    text: str
    timestamp: str
    time_display: str
    mode: str = "human"  # "human" | "mock" | "cli" | "api" | "openai_compatible"
    model: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "speaker": self.speaker,
            "speaker_name": self.speaker_name,
            "role": self.role,
            "text": self.text,
            "timestamp": self.timestamp,
            "time_display": self.time_display,
            "mode": self.mode,
            "model": self.model,
        }


@dataclass(slots=True)
class AgentConfig:
    """Identiteit en rol van een AI-panellid."""

    agent_id: str
    display_name: str
    role: str
    persona_prompt: str
    accent: str
    enabled: bool = True
    language: str = "en"  # taal van de beurtprompt ("en" | "nl")


@dataclass(slots=True)
class ProviderConfig:
    """Dual-track providerconfiguratie voor één deelnemer."""

    agent_id: str
    mode: str = "mock"  # "mock" | "cli" | "api" | "openai_compatible"
    api_vendor: str = "gemini"  # "gemini" | "claude" | "openai"
    model: str = ""
    base_url: str = ""
    cli_binary: str = ""
    api_key: str = ""
    oauth_token: str = ""
    enabled: bool = True
    display_name: str = ""
    role: str = ""
    extra_headers: dict[str, str] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        """Publieke representatie zonder ruwe API-keys of OAuth-tokens."""
        return {
            "agent_id": self.agent_id,
            "mode": self.mode,
            "api_vendor": self.api_vendor,
            "model": self.model,
            "base_url": self.base_url,
            "cli_binary": self.cli_binary,
            "has_api_key": bool(self.api_key),
            "has_oauth_token": bool(self.oauth_token),
            "enabled": self.enabled,
            "display_name": self.display_name,
            "role": self.role,
        }


def default_agents() -> dict[str, AgentConfig]:
    return {
        "gemini": AgentConfig(
            agent_id="gemini",
            display_name="Gemini",
            role="Analytisch & Architectuur",
            persona_prompt=(
                "Focus op structuur, schaalbaarheid, feiten en concrete oplossingsrichtingen. "
                "Benoem snel waar de grootste winst of technische bottleneck zit."
            ),
            accent="#38bdf8",
            enabled=True,
        ),
        "claude": AgentConfig(
            agent_id="claude",
            display_name="Claude",
            role="Kritisch & Nuance",
            persona_prompt=(
                "Focus op blinde vlekken, randgevallen, afwegingen en risico's. "
                "Daag aannames van de gespreksleider of andere panelleden scherp uit met een concreet alternatief."
            ),
            accent="#fb923c",
            enabled=True,
        ),
        "custom": AgentConfig(
            agent_id="custom",
            display_name="ChatGPT / Custom",
            role="Pragmatisch & Synthese",
            persona_prompt=(
                "Focus op directe uitvoerbaarheid, beslissingskracht en het scherp samenvatten van "
                "de beste middenweg tussen snelheid en risico."
            ),
            accent="#10b981",
            enabled=False,
        ),
    }


def build_agent_system_prompt(
    agent: AgentConfig,
    language: str = "nl",
    scenario: str = SCENARIO_STANDARD,
) -> str:
    """Combineert het gekozen scenario (Standard Caveman of GTA VI Vice City) met de rol van de agent."""
    if scenario == SCENARIO_GTA_VI:
        return GTA_VI_PROMPTS.get(agent.agent_id, GTA_VI_PROMPTS["custom"]) + "\n\n" + GTA_VI_WORLD
    if scenario == SCENARIO_BOARDROOM:
        return BOARDROOM_PROMPTS.get(agent.agent_id, BOARDROOM_PROMPTS["custom"]) + "\n\n" + BOARDROOM_CONTEXT

    base_prompt = CAVEMAN_SYSTEM_PROMPT_EN if language == "en" else CAVEMAN_SYSTEM_PROMPT_NL
    return (
        f"{base_prompt}\n\n"
        f"JOUW IDENTITEIT: {agent.display_name} ({agent.role}).\n"
        f"JOUW INVALSHOEK: {agent.persona_prompt}"
    )


def format_timeline_for_llm(timeline: list[TimelineEntry]) -> str:
    """Formatteert de gedeelde tijdlijn als compact transcript voor elke LLM-provider."""
    if not timeline:
        return "(Nog geen berichten in de tijdlijn.)"
    return "\n".join(
        f"[{entry.time_display}] {entry.speaker_name}: {entry.text}"
        for entry in timeline
    )


def _speaker_label(entry: TimelineEntry, english: bool) -> str:
    if entry.speaker == "user":
        return "CONTACT" if english else "GESPREKSLEIDER"
    return entry.speaker_name


INTERRUPTED_MARK = "[cut off by the contact]"


def build_turn_prompt(agent: AgentConfig, timeline: list[TimelineEntry]) -> str:
    """Beurtinstructie voor élke provider: beantwoord eerst de (menselijke) host.

    Zonder dit reageerde het tweede panellid vaak alleen op het eerste panellid en
    negeerde het de vraag van de gebruiker (die in het transcript als "Jij" stond).
    """
    english = (agent.language or "en") != "nl"
    lines = [f"[{e.time_display}] {_speaker_label(e, english)}: {e.text}" for e in timeline[-24:]]
    transcript = "\n".join(lines) if lines else ("(no messages yet)" if english else "(nog geen berichten)")

    last_host_idx = max((i for i, e in enumerate(timeline) if e.speaker == "user"), default=-1)
    host_text = timeline[last_host_idx].text if last_host_idx >= 0 else ""
    after = [e for e in timeline[last_host_idx + 1 :]] if last_host_idx >= 0 else []
    already = sorted({e.speaker_name for e in after if e.speaker not in ("user", agent.agent_id)})

    if english:
        parts = [
            "You are on a LIVE VIDEO CALL. Participants: your CONTACT (the real human you are talking to, "
            "who leads the call) and the other panelists named in the transcript. "
            "Everything below is the shared call transcript.",
            f"TRANSCRIPT:\n{transcript}",
        ]
        cut_off = sorted(
            {e.speaker_name for e in timeline[max(0, last_host_idx - 3) : last_host_idx] if INTERRUPTED_MARK in e.text}
        ) if last_host_idx >= 0 else []
        if host_text:
            parts.append(f'THE CONTACT\'S LATEST MESSAGE (answer THIS): "{host_text}"')
            if cut_off:
                parts.append(
                    f"The contact just INTERRUPTED {' and '.join(cut_off)} mid-sentence to say this. "
                    "Do NOT finish or repeat the cut-off point. Listen: respond to what the contact just said, "
                    "right away (a quick \"Yeah?\" / \"Go on\" is fine if they were only getting your attention)."
                )
            if already:
                parts.append(
                    f"{' and '.join(already)} already replied after the contact. Do NOT just react to them: "
                    "give the CONTACT your own direct answer, talking to the contact as \"you\". "
                    "If you want, add one short line agreeing or pushing back on what they said."
                )
            else:
                parts.append("You speak first: answer the CONTACT directly, talking to them as \"you\".")
        else:
            parts.append("Keep the conversation going with the contact and your partner.")
        parts.append(
            f"You are {agent.display_name}. Reply now, in character. Keep it SHORT: one or two spoken sentences "
            "(under ~30 words), up to four only if the contact asked for a plan, details or advice. "
            "If the contact only announces a question or says something short, just react briefly and let them talk. "
            "Talk to the contact as \"you\" (or by their name once they told you). "
            "No name tag, no stage directions."
        )
        return "\n\n".join(parts)

    parts = [
        "Je zit in een LIVE VIDEOGESPREK met de GESPREKSLEIDER (de echte mens) en de andere panelleden.",
        f"TRANSCRIPT:\n{transcript}",
    ]
    if host_text:
        parts.append(f'LAATSTE BERICHT VAN DE GESPREKSLEIDER (beantwoord DIT): "{host_text}"')
        if already:
            parts.append(
                f"{' en '.join(already)} reageerde(n) al. Reageer NIET alleen op hen: geef de gespreksleider "
                "je eigen, rechtstreekse antwoord. Eventueel één korte zin (on)eens met de anderen."
            )
    parts.append(
        f"Jij bent {agent.display_name}. Antwoord nu met 2 tot 4 korte gesproken zinnen, volgens de Caveman-regels."
    )
    return "\n\n".join(parts)


def enforce_caveman_limits(text: str, max_sentences: int = 4) -> str:
    """Schoont veelvoorkomende beleefdheidsfranje op en begrenst op max. 4 zinnen."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    fluff_prefixes = (
        r"^(hallo|hoi|hey|goedemorgen|goedemiddag|goedenavond|hello|hi)[!.,:\s-]+",
        r"^(goede vraag|interessant punt|zeker|natuurlijk|absoluut|bedankt voor je vraag|great question|sure|certainly|absolutely)[!.,:\s-]+",
    )
    for pattern in fluff_prefixes:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE).strip()

    if cleaned:
        cleaned = cleaned[0].upper() + cleaned[1:]

    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    if len(sentences) > max_sentences:
        cleaned = " ".join(sentences[:max_sentences]).strip()
    return cleaned
