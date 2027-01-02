"""Optional, on-device OCR result contract; no model/provider integration."""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from neon.vision.grounding import MAX_LABEL, Rect, ScopedReader, contains, safe_label
from neon.vision.observation import ObservationSession

MAX_LINES = 80
MIN_CONFIDENCE = 0.65


class OCRLine(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    text: str = Field(min_length=1, max_length=MAX_LABEL, repr=False)
    bounds: Rect
    confidence: float = Field(ge=MIN_CONFIDENCE, le=1.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_line(self):
        if not contains(self.bounds, self.bounds) or self.text != safe_label(self.text):
            raise ValueError("Invalid OCR line.")
        return self


class OCRResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    lines: tuple[OCRLine, ...] = Field(max_length=MAX_LINES, repr=False)
    limited: bool


class LocalOCRService(ScopedReader):
    def read(self, session: ObservationSession, *, approved: bool = False) -> OCRResult:
        return self._request(session, approved, "ocr_worker", OCRResult, "lines")
