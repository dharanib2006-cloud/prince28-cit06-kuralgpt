"""Does the answer stay inside its sources? A cheap check that runs on every answer.

For each sentence: which source numbers does it cite, do those sources exist, and
do the sentence's important words appear in at least one of them? No model is
called: just word overlap, so it catches invented citations and drifting
sentences, not every subtle error.
"""

import re
from dataclasses import dataclass, field

REFUSAL = "I don't know based on my documents."
CITE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")

STOP = set(
    re.findall(
        r"\S+",
        """a an the is are was were be been being do does did how what when
        where who which why i you he she it we they my your our their me him
        her us them this that these those in on for with and or but not no
        it's its can could should would will shall from by as at about into
        than then so if also only just very more most such has have had use
        using used get gets got one two any all each other some""",
    )
)


def words(text: str) -> set[str]:
    """Lowercase content words, with a light stem (parameters -> parameter)."""
    found = set()

    for word in re.findall(r"[a-z0-9_]+", text.lower()):
        if word in STOP or len(word) < 3:
            continue

        found.add(word[:-1] if word.endswith("s") and len(word) > 4 else word)

    return found


def is_refusal(answer: str) -> bool:
    return "i don't know" in answer.lower() or "i do not know" in answer.lower()


@dataclass
class Claim:
    sentence: str
    cited: list[int]
    supported: bool
    support: float


@dataclass
class Report:
    claims: list[Claim] = field(default_factory=list)
    unknown: list[int] = field(default_factory=list)
    refused: bool = False

    @property
    def cited(self) -> list[int]:
        """Every valid source number the answer uses, in first-use order."""
        seen: list[int] = []

        for claim in self.claims:
            seen += [
                number
                for number in claim.cited
                if number not in seen and number not in self.unknown
            ]

        return seen

    @property
    def grounded(self) -> bool:
        """A refusal is grounded. Otherwise: something cited, nothing invented,
        every cited sentence supported.
        """
        if self.refused:
            return True

        cited = [claim for claim in self.claims if claim.cited]

        return bool(cited) and not self.unknown and all(claim.supported for claim in cited)

    def summary(self) -> dict:
        return {
            "grounded": self.grounded,
            "sentences": len(self.claims),
            "uncited": sum(not claim.cited for claim in self.claims),
            "unsupported": [
                claim.sentence[:120] for claim in self.claims if claim.cited and not claim.supported
            ],
            "unknown_sources": self.unknown,
        }


def check(answer: str, sources: dict[int, str], threshold: float = 0.5) -> Report:
    """Split the answer into sentences and test every citation against sources."""
    report = Report(refused=is_refusal(answer))

    if report.refused:
        return report

    source_words = {number: words(source_text) for number, source_text in sources.items()}

    for sentence in (part.strip() for part in SENTENCE.split(answer.strip())):
        if not sentence:
            continue

        cited = [
            int(number)
            for group in CITE.findall(sentence)
            for number in re.split(r"\s*,\s*", group)
        ]

        report.unknown += [
            number for number in cited if number not in sources and number not in report.unknown
        ]

        mine = words(CITE.sub(" ", sentence))

        support = max(
            (len(mine & source_words[number]) / len(mine) for number in cited if number in sources),
            default=0.0,
        )

        report.claims.append(
            Claim(
                sentence=sentence,
                cited=cited,
                supported=support >= threshold,
                support=round(support, 3),
            )
        )

    return report
