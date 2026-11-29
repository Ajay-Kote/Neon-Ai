"""Interactive approval shared by the voice console and STT diagnostic."""

from neon.voice.stt.base import CloudConsent

CLOUD_NOTICE = (
    "NEON: Cloud transcription sends microphone audio to Groq over the internet. "
    "Audio leaves this computer, and network access is required. Usage is subject to the Groq organization's "
    "quotas and billing settings. NEON does not store raw audio locally."
)


def request_cloud_consent(consent: CloudConsent, console) -> None:
    consent.revoke()
    console.print(CLOUD_NOTICE)
    try:
        free_plan = console.input(
            "Have you verified in Groq Console that this API key's organization is on the Free plan? [y/N] "
        ).strip().lower() in ("y", "yes")
        if not free_plan:
            console.print("Cloud transcription remains disabled. Confirm the organization's Free plan first.")
            return
        upload = console.input(
            "Allow microphone audio uploads to Groq for this session? [y/N] "
        ).strip().lower() in ("y", "yes")
    except (KeyboardInterrupt, EOFError):
        console.print("\nCloud transcription authorization cancelled.")
        return
    consent.grant(free_plan_confirmed=free_plan, upload_approved=upload)
    console.print(
        "Cloud transcription enabled for this session." if upload else "Cloud transcription remains disabled."
    )
