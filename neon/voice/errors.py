"""Display-safe errors for local microphone operations."""


class AudioError(RuntimeError):
    """A microphone operation failed."""


class RecordingCancelled(AudioError):
    """A recording was cancelled and discarded."""


def backend_error(exc: Exception, guidance: str) -> AudioError:
    detail = str(exc).lower()
    if isinstance(exc, PermissionError) or any(
        phrase in detail for phrase in ("access denied", "access is denied", "permission denied", "0x80070005")
    ):
        return AudioError("Microphone access denied. Enable microphone access for desktop apps in Windows Settings.")
    if any(phrase in detail for phrase in ("device unavailable", "invalid device", "disconnected", "device invalidated")):
        return AudioError("Microphone unavailable or disconnected. Reconnect it and check /voice devices.")
    return AudioError(guidance)
