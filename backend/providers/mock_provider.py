"""Ingebouwde simulatiemodus (standaard fallback zodat Roundtable altijd direct werkt)."""

from __future__ import annotations

import asyncio
import random

from backend.models import AgentConfig, TimelineEntry, enforce_caveman_limits
from backend.providers.base import BaseLLMProvider


class MockLLMProvider(BaseLLMProvider):
    """Contextbewuste simulatieprovider met strikte Caveman-regels voor alle panelleden."""

    mode = "mock"
    model_name = "mock-caveman-v3"

    def __init__(self, language: str = "nl", scenario: str = "standard") -> None:
        self.language = language
        self.scenario = scenario
        self._turn_counters: dict[str, int] = {"gemini": 0, "claude": 0, "custom": 0}

    @staticmethod
    def _extract_topic(timeline: list[TimelineEntry], language: str) -> str:
        user_entries = [entry for entry in timeline if entry.speaker == "user"]
        if not user_entries:
            return "this topic" if language == "en" else "dit onderwerp"

        raw = user_entries[-1].text.strip().rstrip("?!.")
        words = raw.split()
        if len(words) <= 9:
            return f"'{raw}'"
        return f"'{' '.join(words[:9])}...'"

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        timeline: list[TimelineEntry],
    ) -> str:
        await asyncio.sleep(random.uniform(0.65, 1.15))
        _ = system_prompt

        idx = self._turn_counters.get(agent.agent_id, 0)
        self._turn_counters[agent.agent_id] = idx + 1

        topic = self._extract_topic(timeline, self.language)
        last_entry = timeline[-1] if timeline else None
        other_speaker = (
            last_entry.speaker_name
            if last_entry is not None and last_entry.speaker not in ("user", agent.agent_id)
            else None
        )

        if self.scenario == "gta_vi":
            response = self._generate_gta_vi(agent.agent_id, topic, last_entry, other_speaker, idx)
        elif self.language == "en":
            response = self._generate_en(agent.agent_id, topic, last_entry, other_speaker, idx)
        else:
            response = self._generate_nl(agent.agent_id, topic, last_entry, other_speaker, idx)

        return enforce_caveman_limits(response, max_sentences=4)

    @staticmethod
    def _generate_nl(
        agent_id: str,
        topic: str,
        last_entry: TimelineEntry | None,
        other_speaker: str | None,
        idx: int,
    ) -> str:
        if not last_entry:
            return (
                "Geen stelling of context op tafel. "
                "Geef een concreet vraagstuk of keuzemoment, dan fileer ik het direct op impact en haalbaarheid. "
                "Zonder duidelijke randvoorwaarden blijft elk paneladvies ruis."
            )

        if agent_id == "gemini":
            if other_speaker:
                variants = [
                    (
                        f"{other_speaker} legt terecht druk op de risico's rond {topic}, maar vertraagt daarmee de kernbeslissing. "
                        "Splits het probleem op in één meetbare stap en test het binnen een week in de praktijk. "
                        "Echte gebruikersdata verslaat langdurige theorie."
                    ),
                    (
                        f"Het tegenpunt van {other_speaker} geldt voor schaal, niet voor de eerste versie van {topic}. "
                        "Bouw eerst een strakke kern met heldere interfaces en automatiseer pas waar wrijving ontstaat. "
                        "Vroege complexiteit kost snelheid zonder gegarandeerde opbrengst."
                    ),
                ]
                return variants[idx % len(variants)]
            variants = [
                (
                    f"Voor {topic} draait de keuze om snelheid versus onderhoudbaarheid. "
                    "Begin met een minimalistische kernarchitectuur zonder overbodige abstracties. "
                    "Valideer de hoofdaanname met concrete gebruikersacties voordat je verder opschaalt."
                ),
                (
                    f"De kern van {topic} is een prioriteringsprobleem, geen gebrek aan opties. "
                    "Elimineer eerst alle eisen die niet direct waarde leveren in de eerste iteratie. "
                    "Eén strak uitgewerkte stroom werkt beter dan drie halve functies."
                ),
            ]
            return variants[idx % len(variants)]

        if agent_id == "claude":
            if other_speaker:
                variants = [
                    (
                        f"{other_speaker} stuurt hard op snelheid bij {topic}, maar onderschat de kosten van vroege shortcuts. "
                        "Een verkeerde aanname in de basis betaal je later dubbel terug in herwerk en vertrouwen. "
                        "Definieer eerst wat absoluut niet mag falen, en versnel pas daarna."
                    ),
                    (
                        f"Eens met de eenvoud die {other_speaker} zoekt, maar oneens met het parkeren van randgevallen rond {topic}. "
                        "Juist randgevallen bepalen of een oplossing in productie standhoudt of vastloopt. "
                        "Zet één harde veiligheidsgrens neer voordat je live gaat."
                    ),
                ]
                return variants[idx % len(variants)]
            variants = [
                (
                    f"De grootste blinde vlek bij {topic} is de aanname dat de context stabiel blijft. "
                    "Toets eerst welk scenario de aanpak direct breekt en bouw daar een simpele terugvaloptie voor. "
                    "Robuustheid wint op termijn altijd van pure snelheid."
                ),
                (
                    f"Voordat je kiest bij {topic}, moet de afruil scherp op tafel liggen: wat offer je bewust op? "
                    "Zonder expliciet verliespunt krijg je vage compromissen die niemand echt helpen. "
                    "Kies één harde randvoorwaarde en beoordeel elke optie alleen daarop."
                ),
            ]
            return variants[idx % len(variants)]

        # 3e deelnemer (ChatGPT / Custom — pragmatisch & synthese)
        if other_speaker:
            variants = [
                (
                    f"Combineer de vaart van Gemini met de veiligheidsgrens van {other_speaker} voor {topic}. "
                    "Kies één kleine omkeerbare pilot met vooraf afgesproken stopcriteria. "
                    "Zo lever je deze week resultaat zonder onbeheersbaar risico."
                ),
                (
                    f"De discussie rond {topic} stokt als we snelheid en risico als tegenpolen behandelen. "
                    "Leg vandaag één eigenaar en twee harde acceptatiecriteria vast en bouw alleen dat. "
                    "Na zeven dagen evalueer je op feiten in plaats van meningen."
                ),
            ]
            return variants[idx % len(variants)]

        return (
            f"Maak {topic} direct beslisbaar door het terug te brengen tot één concrete uitkomst. "
            "Kies de kleinste aanpak die je binnen dagen kunt toetsen én terugdraaien. "
            "Duidelijk eigenaarschap weegt zwaarder dan het perfecte ontwerp op papier."
        )

    @staticmethod
    def _generate_en(
        agent_id: str,
        topic: str,
        last_entry: TimelineEntry | None,
        other_speaker: str | None,
        idx: int,
    ) -> str:
        if not last_entry:
            return (
                "No concrete topic on the table yet. "
                "Drop a specific decision or dilemma and I will cut straight to feasibility and trade-offs. "
                "Without constraints, advice is just noise."
            )

        if agent_id == "gemini":
            if other_speaker:
                return (
                    f"{other_speaker} rightly flags risk around {topic}, but stalls the core decision. "
                    "Cut scope to one measurable slice and ship a test within a week. "
                    "Real usage data beats theoretical edge cases."
                )
            return (
                f"For {topic}, the real bottleneck is architecture simplicity versus speed. "
                "Start with a tight core and clean interfaces before adding abstractions. "
                "Validate the primary assumption first, then scale what actually hurts."
            )

        if agent_id == "claude":
            if other_speaker:
                return (
                    f"{other_speaker} pushes hard for speed on {topic}, but underprices early shortcuts. "
                    "A flawed core assumption costs double later in rework and lost trust. "
                    "Define one non-negotiable failure boundary first, then move fast."
                )
            return (
                f"The blind spot in {topic} is assuming today's constraints stay static. "
                "Stress-test the one scenario that breaks the plan and build a clean fallback. "
                "Reversible steps outperform blind speed every time."
            )

        return (
            f"Merge speed and guardrails on {topic} into one reversible seven-day pilot. "
            "Pick one owner, two hard exit metrics, and drop everything outside that line. "
            "Decide next steps on real outcomes rather than opinions."
        )

    @staticmethod
    def _generate_gta_vi(
        agent_id: str,
        topic: str,
        last_entry: TimelineEntry | None,
        other_speaker: str | None,
        idx: int,
    ) -> str:
        if not last_entry:
            if agent_id == "gemini":
                return (
                    "Luce, keep the noise down—we don't even have a target locked yet. "
                    "Drop the details on the job and I'll tell you if Vice City PD is gonna box us in before we hit the causeway. "
                    "No sloppy jobs, not tonight."
                )
            return (
                "Come on, Jase, stop sweating the sirens before we even start the engine. "
                "Give us the score and watch how fast we turn Leonida upside down. "
                "We didn't come to Vice City to play it safe, partner."
            )

        if agent_id == "gemini":  # Jason
            if other_speaker:
                variants = [
                    (
                        f"Easy, Luce—you're rushing {topic} like Vice City PD isn't already running plates down Ocean Beach. "
                        "If the getaway ride stalls or the back alley's blocked, we're both eating asphalt before midnight. "
                        "Let me scout the exit first, then we move clean and fast."
                    ),
                    (
                        f"Luce, I hear you on {topic}, and yeah the payout's real, but half this city's wired with cameras. "
                        "Swap the plates, kill the tracker, and keep it under ninety seconds once we step inside. "
                        "I've got your back, just don't get us pinched for ego."
                    ),
                ]
                return variants[idx % len(variants)]
            variants = [
                (
                    f"Look, on {topic}, I'm checking the exit before I touch a single dollar. "
                    "Vice City heat rolls in under three minutes, so we need a quiet V8 parked two blocks off the strip. "
                    "Keep it tight, Luce—in, out, zero heroes."
                ),
                (
                    f"I don't love how loud {topic} sounds, especially with Leonida patrol swarming the bridge tonight. "
                    "Give me clean comms, a backup car by the marina, and a hard cutoff if a silent alarm trips. "
                    "Surviving pays way better than getting famous."
                ),
            ]
            return variants[idx % len(variants)]

        if agent_id == "claude":  # Lucia
            if other_speaker:
                variants = [
                    (
                        f"Come on, Jase, if we wait until everything's spotless on {topic}, some other crew walks out with our cash. "
                        "Trust me, babe—we hit hard, take the main door before security blinks, and disappear into the Wynwood traffic. "
                        "You drive like hell and I'll handle the vault."
                    ),
                    (
                        f"Relax, partner, you always sound like my parole officer right before a big score like {topic}. "
                        "Speed beats overthinking every single time in Vice City, and you know we've pulled off uglier jobs with half the prep. "
                        "Stop worrying about the heat and grab the keys, Jase."
                    ),
                ]
                return variants[idx % len(variants)]
            variants = [
                (
                    f"Now we're talking—{topic} is exactly the kind of move that gets us out of cheap motels for good. "
                    "Come on, Jase, stop staring at the police scanner and lock in with me on this. "
                    "We hit before midnight while the beach traffic jams up the cruisers."
                ),
                (
                    f"Forget small-time hustles, {topic} is our shot to run Vice City instead of scraping by. "
                    "Give me ninety seconds inside, Jase on the wheel, and nobody in Leonida touches us. "
                    "You in, babe, or are we playing tourist all week?"
                ),
            ]
            return variants[idx % len(variants)]

        return (
            f"You two quit arguing over {topic}—Jason's right about the heat, and Lucia's right about the window closing. "
            "I'll stash a clean ride by the docks with swapped Florida tags and monitor dispatch. "
            "Hit it in two minutes flat and don't leave a trace."
        )
