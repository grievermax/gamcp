"""Administrator-controlled registrations. No request may supply a renderer or URL."""

from collections.abc import Callable
from dataclasses import dataclass

from .protocol import WORKFLOW, Submission, inspect_submission
from .store import Problem


@dataclass(frozen=True)
class Workflow:
    definition: dict
    producer: str
    executor: str
    parse: Callable
    inspect: Callable


DIRECTORY = Workflow(
    WORKFLOW, "producer", "executor", Submission.model_validate, inspect_submission
)


class Registry:
    def __init__(self, workflows=(DIRECTORY,)):
        self.entries = {
            (w.definition["id"], w.definition["version"]): w for w in workflows
        }
        if len(self.entries) != len(workflows):
            raise ValueError("Duplicate workflow registration")

    def resolve(self, payload, producer):
        entry = self.entries.get(
            (payload.get("workflow"), payload.get("workflow_version", "1"))
        )
        if entry is None or entry.producer != producer:
            raise Problem("workflow_unavailable", 403)
        return entry, entry.parse(payload)
