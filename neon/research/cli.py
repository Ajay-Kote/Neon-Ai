"""Typed-only research controls; page text never becomes an instruction."""
from neon.tools.execution import ToolExecutionCancelled
from .contracts import ResearchError
from .session import ResearchSession
from .form_practice import FormPracticeError, FormPracticeSession
from .download_practice import DownloadPracticeError, DownloadPracticeSession, OpenPreview

HELP = """Read-only research:
  /web plan https://public-host/path  Preview one anonymous HTTPS GET
  /web confirm READ <challenge>      Execute that exact preview once
  /web sources                       Show current local source evidence
  /web report [keywords]             Extract matching evidence locally
  /web form help                     Synthetic local form practice
  /web download help                 Controlled synthetic download practice
  /web clear                         Reset research and local practice state
No redirects, credentials, live forms, scripts, live downloads, automatic search or model calls.
Web excerpts are untrusted. A source timestamp/hash is not a truth guarantee."""


FORM_HELP = """Local form practice (simulation only, no network):
  /web form inspect                   Inspect the synthetic form and choices
  /web form stage python beginner     Stage exact topic and level choices
  /web form preview                   Review the immutable preview
  /web form apply SUBMIT <challenge>  Simulate one approved acceptance
  /web form status                    Inspect the last attempt
  /web form reconcile                 Look up an uncertain receipt only
  /web form discard                   Discard the pending preview
  /web form reset                     Reset all synthetic data and receipts
No real website, login, sensitive fields, uploads or external writes."""


DOWNLOAD_HELP = """Local synthetic files only (no network):
  /web download list                    Inspect available synthetic assets
  /web download stage notes             Preview exact source and controlled path
  /web download preview                 Review the current save/open preview
  /web download save SAVE <challenge>   Save one approved synthetic text/CSV file
  /web download status                  Inspect last save attempt
  /web download reconcile               Verify uncertain local receipt only
  /web download open notes              Preview separate inert-text opening
  /web download read OPEN <challenge>   Show verified plain text, not execute/open an app
  /web download discard                 Discard pending approval
  /web download reset                   Reset fixture and clean verified files
No arbitrary paths, overwrite, live download, executable content or external apps."""


class ResearchCommands:
    def __init__(self, console, session=None, form_practice=None, download_practice=None):
        self.console = console
        self.session = session if session is not None else ResearchSession()
        self.form = form_practice if form_practice is not None else FormPracticeSession()
        self.download = download_practice if download_practice is not None else DownloadPracticeSession()

    def clear(self):
        self.session.clear()
        self.form.clear()
        if not self.download.clear():
            self._print("Some altered or unverified local practice files were preserved; inspect the previewed folder.")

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

    def _form_snapshot(self, snapshot):
        self._print(f"Local synthetic form only | {snapshot.form_id}\n"
                    f"Page: {snapshot.page}\nOrigin: {snapshot.origin}\n"
                    f"Destination: {snapshot.destination}\nMethod: {snapshot.method}\n"
                    f"Encoding: {snapshot.encoding}\nRevision: {snapshot.revision}\n"
                    f"Document SHA-256: {snapshot.document_sha256}")
        for name, choices in snapshot.fields:
            self._print(f"{name}: {', '.join(choices)}")

    def _form_preview(self, preview):
        self._form_snapshot(preview.snapshot)
        for name, value in preview.values:
            self._print(f"Selected {name}: {value}")
        self._print(f"Encoded body: {preview.encoded_body}\n"
                    f"Preview SHA-256: {preview.digest}\n"
                    "No network or real submission. Approval expires 90s after staging.\n"
                    f"To simulate once: /web form apply {preview.confirmation}")

    def _form_attempt(self, attempt):
        if attempt is None:
            self._print("No form practice attempt.")
        elif attempt.state == "accepted":
            self._print(f"Simulated local acceptance confirmed. Receipt: {attempt.receipt.operation_id}\n"
                        f"Destination: {attempt.receipt.destination}\n"
                        f"Preview SHA-256: {attempt.receipt.digest}")
        elif attempt.state == "uncertain":
            self._print("Local acceptance uncertain. Use /web form reconcile; no repeat submission.")
        else:
            self._print("Local form attempt cancelled before dispatch.")

    def _handle_form(self, command):
        verb, _, rest = command.partition(" ")
        if verb in {"", "help"} and not rest:
            self._print(FORM_HELP)
        elif verb == "inspect" and not rest:
            self._form_snapshot(self.form.inspect())
        elif verb == "stage":
            parts = rest.split(" ")
            if len(parts) != 2:
                raise FormPracticeError("values")
            self._form_preview(self.form.stage(*parts))
        elif verb == "preview" and not rest:
            preview = self.form.preview()
            if preview is None:
                raise FormPracticeError("missing")
            self._form_preview(preview)
        elif verb == "apply":
            self._form_attempt(self.form.apply(rest))
        elif verb == "status" and not rest:
            self._print("A preview is pending." if self.form.preview() is not None else "No pending preview.")
            self._form_attempt(self.form.status())
        elif verb == "reconcile" and not rest:
            self._form_attempt(self.form.reconcile())
        elif verb == "discard" and not rest:
            self.form.discard()
            self._print("Pending form preview discarded. Receipts and attempts retained.")
        elif verb == "reset" and not rest:
            self.form.clear()
            self._print("Synthetic form practice reset; creates a new local fixture scope.")
        else:
            self._print(FORM_HELP)

    def _download_asset(self, asset):
        self._print(f"{asset.key} | Synthetic source: {asset.url}\n"
                    f"File: {asset.filename} | {asset.mime} | {asset.length} bytes\n"
                    f"Content SHA-256: {asset.digest}")

    def _download_preview(self, preview):
        if isinstance(preview, OpenPreview):
            receipt = preview.receipt
            self._download_asset(receipt.asset)
            self._print(f"Verified local file to display: {receipt.destination.path}\n"
                        "Plain-text display only. No external application or execution.\n"
                        f"To approve once: /web download read {preview.confirmation}")
        else:
            self._download_asset(preview.asset)
            self._print(f"Destination: {preview.destination.path}\n"
                        "Synthetic local save only. Never overwrite existing files.\n"
                        f"To approve once: /web download save {preview.confirmation}")
        self._print("Approval expires 90 seconds after staging.")

    def _download_attempt(self, attempt):
        if attempt is None:
            self._print("No synthetic download attempt.")
        elif attempt.state == "saved":
            self._print(f"Synthetic file saved and verified: {attempt.receipt.destination.path}\n"
                        f"SHA-256: {attempt.receipt.asset.digest}\n"
                        f"To preview opening: /web download open {attempt.receipt.asset.key}")
        elif attempt.state == "uncertain":
            self._print("Local save outcome uncertain. Use /web download reconcile; no repeat save.")
        else:
            self._print("Synthetic download rejected before publication.")

    def _handle_download(self, command):
        verb, _, rest = command.partition(" ")
        if verb in {"", "help"} and not rest:
            self._print(DOWNLOAD_HELP)
        elif verb == "list" and not rest:
            for asset in self.download.assets():
                self._download_asset(asset)
        elif verb == "stage":
            self._download_preview(self.download.stage(rest))
        elif verb == "preview" and not rest:
            preview = self.download.preview()
            if preview is None:
                raise DownloadPracticeError("missing")
            self._download_preview(preview)
        elif verb == "save":
            self._download_attempt(self.download.apply(rest))
        elif verb == "status" and not rest:
            self._print("A download/open preview is pending." if self.download.preview() else "No pending download/open preview.")
            self._download_attempt(self.download.status())
        elif verb == "reconcile" and not rest:
            self._download_attempt(self.download.reconcile())
        elif verb == "open":
            self._download_preview(self.download.plan_open(rest))
        elif verb == "read":
            content = self.download.open(rest)
            self._print("Untrusted synthetic local file content (inert text):")
            self._print(content)
        elif verb == "discard" and not rest:
            self.download.discard()
            self._print("Download/open preview discarded. Saved files and receipts retained.")
        elif verb == "reset" and not rest:
            if self.download.clear():
                self._print("Synthetic download fixture reset; verified files cleaned.")
            else:
                self._print("Fixture reset; altered or unverified files were preserved. Inspect the previewed folder.")
        else:
            self._print(DOWNLOAD_HELP)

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
            elif verb == "form":
                self._handle_form(rest)
            elif verb == "download":
                self._handle_download(rest)
            elif verb == "clear" and not rest:
                self.clear()
                self._print("Research and local practice cleared.")
            else:
                self._print(HELP)
        except (ResearchError, FormPracticeError, DownloadPracticeError) as exc:
            self._print(str(exc))
        except ToolExecutionCancelled:
            self._print("Research read cancelled.")
