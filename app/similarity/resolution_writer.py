"""Writing the suggested resolution from the matches that agree on one.

A ResolutionWriter turns an Agreement into a Suggestion. ExtractiveWriter
needs no external service: it suggests the shared resolution as recorded.
An LLM-backed writer can phrase it for the new incident; any writer must only
cite incidents from the agreement.
"""

from abc import ABC, abstractmethod

from app.models.similarity import Agreement, Suggestion


class ResolutionWriter(ABC):
    name: str

    @abstractmethod
    def write(self, description: str, agreement: Agreement) -> Suggestion:
        """A suggestion for the new incident, drawn from the agreeing incidents."""


class ExtractiveWriter(ResolutionWriter):
    name = "extractive"

    def write(self, description: str, agreement: Agreement) -> Suggestion:
        return Suggestion(
            text=agreement.resolution,
            based_on=tuple(incident.external_id for incident in agreement.incidents),
            generated_by=self.name,
        )


def get_resolution_writer() -> ResolutionWriter:
    return ExtractiveWriter()
