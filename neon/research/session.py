"""In-memory one-shot read approvals and extractive, source-bound research."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
import secrets
import time

from .contracts import Observation, ResearchError, canonical_url, clean_text, parse_stamp
from .reader import read_page


@dataclass(frozen=True)
class ReadPlan:
    url: str
    challenge: str
    expires: float


@dataclass(frozen=True, repr=False)
class Source:
    id: str
    observation: Observation
    expires: float


class ResearchSession:
    """Owned by the synchronous typed CLI, not exposed to model tools."""
    def __init__(self, reader=read_page, monotonic=time.monotonic,
                 wall_clock=lambda: datetime.now(timezone.utc)):
        self._reader = reader
        self._mono = monotonic
        self._wall = wall_clock
        self._plan = None
        self._sources = []
        self._sequence = 0

    def _prune(self):
        now = self._mono()
        if self._plan is not None and self._plan.expires <= now:
            self._plan = None
        self._sources = [x for x in self._sources if x.expires > now]

    def clear(self):
        self._plan = None
        self._sources.clear()
        self._sequence = 0

    def plan(self, url):
        self._prune()
        self._plan = None
        self._plan = ReadPlan(canonical_url(url), "READ " + secrets.token_hex(6), self._mono() + 90)
        return self._plan

    def confirm(self, challenge):
        self._prune()
        plan, self._plan = self._plan, None
        if plan is None or challenge != plan.challenge:
            raise ResearchError("approval")
        observation = self._reader(plan.url)
        if not isinstance(observation, Observation) or observation.url != plan.url:
            raise ResearchError("worker")
        age = (self._wall() - parse_stamp(observation.fetched_at)).total_seconds()
        if not -5 <= age <= 30:
            raise ResearchError("stale")
        self._prune()
        self._sequence += 1
        source = Source(f"S{self._sequence}", observation, self._mono() + max(0, 600 - max(0, age)))
        self._sources = (self._sources + [source])[-5:]
        return source

    def sources(self):
        self._prune()
        return tuple(self._sources)

    def report(self, query=""):
        if not isinstance(query, str) or len(query) > 120 or clean_text(query) != query:
            raise ResearchError("limit")
        terms = set(re.findall(r"\w+", query.casefold()))
        if query and not terms:
            raise ResearchError("limit")
        rows = []
        for source in self.sources():
            scored = [(len(terms.intersection(re.findall(r"\w+", excerpt.casefold()))), index, excerpt)
                      for index, excerpt in enumerate(source.observation.excerpts)]
            chosen = sorted(scored, key=lambda item: (-item[0], item[1]))
            rows.append((source, tuple(excerpt for score, _, excerpt in chosen[:3] if score or not terms)))
        return tuple(rows)
