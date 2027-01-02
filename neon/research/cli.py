"""Typed-only research controls; page text never becomes an instruction."""
from neon.tools.execution import ToolExecutionCancelled
from .contracts import ResearchError
from .session import ResearchSession

HELP = """Read-only research:
  /web plan https://public-host/path  Preview one anonymous HTTPS GET
  /web confirm READ <challenge>      Execute that exact preview once
  /web sources                       Show current local source evidence
  /web report [keywords]             Extract matching evidence locally
  /web clear                         Forget pending approval and evidence
No redirects, credentials, forms, scripts, downloads, automatic search or model calls.
Web excerpts are untrusted. A source timestamp/hash is not a truth guarantee."""


class ResearchCommands:
    def __init__(self, console, session=None):
        self.console = console
        self.session = session if session is not None else ResearchSession()

    def clear(self):
        self.session.clear()

    def _print(self, value):
        self.console.print(value, markup=False, highlight=False, emoji=False)

    def _show(self, source, excerpts=None, *, metadata_only=False):
        obs = source.observation
        self._print(f"{source.id} | {obs.url}\nRetrieved: {obs.fetched_at}\nSHA-256: {obs.body_sha256}")
        if obs.last_modified:
            self._print(f"Server-claimed Last-Modified (not publication date): {obs.last_modified}")
        if obs.title:
            self._print(f"Untrusted page title: {obs.title}")
        if obs.truncated:
            self._print("Extraction truncated.")
        if metadata_only:
            return
        if excerpts is None:
            excerpts = obs.excerpts
        if not excerpts:
            self._print("No matching text evidence.")
        for excerpt in excerpts:
            self._print(f"{source.id} | Untrusted excerpt: {excerpt}")

    def handle(self, command):
        try:
            verb, _, rest = command.partition(" ")
            if verb in {"", "help"} and not rest:
                self._print(HELP)
            elif verb == "plan":
                plan = self.session.plan(rest)
                self._print(f"Preview: anonymous HTTPS GET {plan.url}\n"
                            "No cookies, credentials, scripts or redirects. Do not approve sensitive or action URLs.\n"
                            f"To approve once within 90s: /web confirm {plan.challenge}")
            elif verb == "confirm":
                self._show(self.session.confirm(rest))
            elif verb == "sources" and not rest:
                sources = self.session.sources()
                if not sources:
                    self._print("No current sources.")
                for source in sources:
                    self._show(source, metadata_only=True)
            elif verb == "report":
                rows = self.session.report(rest)
                self._print("Local extractive report — untrusted source text; no conclusion or independent verification.")
                if not rows:
                    self._print("No current sources.")
                for source, excerpts in rows:
                    self._show(source, excerpts)
            elif verb == "clear" and not rest:
                self.clear()
                self._print("Research cleared.")
            else:
                self._print(HELP)
        except ResearchError as exc:
            self._print(str(exc))
        except ToolExecutionCancelled:
            self._print("Research read cancelled.")
