"""Validated boundaries for human input and untrusted model output."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SPECIAL = {"not_sure": "Not sure", "dont_care": "Don't care", "none_fit": "None fit"}
REJECTION_REASONS = {
    'dont_care': "I don't care", 'not_sure': "I'm not sure",
    'not_applicable': "This doesn't apply to me", 'wrong_framing': 'The question is framed wrong',
    'missing_option': 'An option is missing', 'other': 'My own response',
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Document(StrictModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[\w .-]+\.md$")
    content: str = Field(min_length=1, max_length=120_000)

    @field_validator("name")
    @classmethod
    def safe_name(cls, value):
        if value.startswith(".") or ".." in value:
            raise ValueError("Use a simple Markdown filename")
        return value


class SourceDocument(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    content: str = Field(default='', max_length=120_000)
    attachment_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')

    @model_validator(mode='after')
    def validate_source(self):
        from .attachments import validate_filename
        validate_filename(self.name)
        if not self.attachment_id and not self.content:
            raise ValueError('Supply document text or an uploaded file.')
        if self.attachment_id and self.content:
            raise ValueError('Supply either document text or an uploaded file, not both.')
        return self


class NewSession(StrictModel):
    request_id: str | None = Field(default=None, min_length=8, max_length=100)
    title: str = Field(default="Archiving unused cells", min_length=1, max_length=120)
    provider: Literal["demo", "api"] = "demo"
    documents: list[SourceDocument] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def valid_documents(self):
        if len({d.name for d in self.documents}) != len(self.documents):
            raise ValueError("Document names must be unique")
        if sum(len(d.content) for d in self.documents) > 200_000:
            raise ValueError("This prototype accepts up to 200,000 characters per proposal")
        return self


class Option(StrictModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")
    label: str = Field(min_length=1, max_length=150)

    @model_validator(mode="after")
    def short(self):
        if self.id in SPECIAL or len(self.label.split()) > 18:
            raise ValueError("Use a short substantive option with a non-reserved ID")
        return self


class Condition(StrictModel):
    question_id: str
    option_id: str


class Question(StrictModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    topic: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=280)
    why: str = Field(min_length=1, max_length=400)
    kind: Literal["preference", "scope", "fact", "readiness"] = "preference"
    options: list[Option] = Field(min_length=2, max_length=3)
    requires: list[Condition] = Field(default_factory=list, max_length=8)
    sources: list[str] = Field(min_length=1, max_length=12)
    priority: int = Field(default=2, ge=1, le=5)
    proposal_option_id: str | None = Field(default=None, description="Internal only: option matching the source recommendation, or null if unspecified.")
    issue: str | None = Field(default=None, max_length=80, description='Local issue reference for coverage and avoiding repeated questions, not a canonical decision ledger.')
    level: Literal['direction', 'tradeoff', 'detail'] = 'tradeoff'
    impact: str = Field(default='', max_length=300)
    reopens_answer_ids: list[str] = Field(default_factory=list, max_length=12)
    change_reason: str = Field(default='', max_length=400, description='Participant-facing explanation of new evidence that makes a prior answer worth revisiting.')

    @model_validator(mode="after")
    def quality(self):
        if len(self.text.split()) > 45 or len(re.findall(r"[.!?](?:\s|$)", self.text)) > 2:
            raise ValueError("Question must be at most two short sentences and 45 words")
        if len({o.id for o in self.options}) != len(self.options):
            raise ValueError("Option IDs must be unique")
        if any(c.question_id == self.id for c in self.requires):
            raise ValueError("Question cannot depend on itself")
        if self.proposal_option_id is not None and self.proposal_option_id not in {o.id for o in self.options}:
            raise ValueError("proposal_option_id must refer to a substantive option")
        if self.reopens_answer_ids and not self.change_reason:
            raise ValueError('Reopening a prior answer requires an explanation of what changed')
        visible = ' '.join([self.text, self.why, self.change_reason, *(o.label for o in self.options)])
        if re.search(r'\b(one[- ]pager|appendix|attachment labels?|evidence index|review materials?|tests document|the proposal|source snapshots|standing-hook)\b|\b(review|proposal|document) (focus|structure|layout|wording|format)\b|\b\w+\.md\b', visible, re.I):
            raise ValueError("Ask about behavior and user preferences, not source documents, their presentation, or review bookkeeping")
        return self


class Edit(StrictModel):
    document: str
    before: str = Field(min_length=1)
    after: str
    reason: str = Field(min_length=1, max_length=500)
    answer_ids: list[str] = Field(min_length=1)


class Finding(StrictModel):
    text: str = Field(min_length=1, max_length=600)
    sources: list[str] = Field(
        min_length=1, max_length=12,
        description="Exact supplied document filenames, one per array item. Include every document supporting the finding.",
    )
    status: Literal["reported", "assumption", "unresolved", "conflict"]

    @model_validator(mode="before")
    @classmethod
    def read_legacy_source(cls, value):
        # Old saved findings and responses used one string. The observed API
        # response joined multiple valid filenames with semicolons. Uploaded
        # filenames cannot contain semicolons, so this conversion is unambiguous.
        if isinstance(value, dict) and 'source' in value:
            value = dict(value)
            source = value.pop('source')
            if not isinstance(source, str):
                raise ValueError('Legacy source must be a string')
            sources = [part.strip() for part in source.split(';')]
            if 'sources' in value and value['sources'] != sources:
                raise ValueError('source and sources disagree')
            value['sources'] = sources
        return value

    @field_validator('sources')
    @classmethod
    def nonempty_sources(cls, value):
        if any(not source.strip() for source in value):
            raise ValueError('Every source must name a document')
        return value


class Invalidation(StrictModel):
    question_id: str
    reason: str = Field(min_length=1, max_length=300)


class PlannerQuestion(StrictModel):
    id: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')
    text: str = Field(min_length=1, max_length=600)
    why: str = Field(min_length=1, max_length=600)
    owner: str = Field(default='Plan authors', max_length=120)
    sources: list[str] = Field(min_length=1, max_length=12)
    answer_ids: list[str] = Field(default_factory=list, max_length=40)
    blocking: bool = True


class Assessment(StrictModel):
    outcome: Literal['sufficient', 'more_questions', 'planner_input']
    reason: str = Field(min_length=1, max_length=1000)
    participant_summary: str = Field(min_length=1, max_length=600)


class Generation(StrictModel):
    summary: str = Field(min_length=1, max_length=1000)
    questions: list[Question] = Field(default_factory=list, max_length=16)
    edits: list[Edit] = Field(default_factory=list, max_length=24)
    findings: list[Finding] = Field(default_factory=list, max_length=30)
    invalidations: list[Invalidation] = Field(default_factory=list, max_length=128)
    ready_for_review: bool = False
    addenda: list[Document] = Field(default_factory=list, max_length=8)
    planner_questions: list[PlannerQuestion] = Field(default_factory=list, max_length=24)
    assessment: Assessment | None = None


class AnswerInput(StrictModel):
    question_id: str
    question_version: str
    option_id: str
    request_id: str = Field(min_length=8, max_length=100)
    method: Literal["tap", "swipe", "keyboard"] = "tap"
    elapsed_ms: int = Field(default=0, ge=0, le=86_400_000)
    rejection_reason: Literal['dont_care', 'not_sure', 'not_applicable', 'wrong_framing', 'missing_option', 'other'] | None = None
    response_text: str = Field(default='', max_length=2000)

    @model_validator(mode='after')
    def valid_rejection(self):
        self.response_text = self.response_text.strip()
        if (self.rejection_reason or self.response_text) and self.option_id != 'none_fit':
            raise ValueError('Rejection details require None fit')
        if self.response_text and not self.rejection_reason:
            raise ValueError('Choose a reason for the typed response')
        if self.rejection_reason == 'other' and not self.response_text:
            raise ValueError('Type a response or choose a reason')
        return self


class UndoInput(StrictModel):
    request_id: str = Field(min_length=8, max_length=100)


class AcceptInput(StrictModel):
    snapshot_id: str
    reviewer: str = Field(default="Participant", min_length=1, max_length=120)


class PlannerReply(StrictModel):
    request_id: str = Field(min_length=8, max_length=100)
    bundle_version: int = Field(ge=1)
    message: str = Field(default='', max_length=20_000)
    documents: list[Document] = Field(default_factory=list, max_length=12)
    resolves: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode='after')
    def has_content(self):
        if not self.documents and not self.message.strip():
            raise ValueError('Supply follow-on documents or a planner reply')
        if sum(len(d.content) for d in self.documents) > 200_000:
            raise ValueError('Planner reply is too large')
        return self


class FeedbackSubmission(StrictModel):
    package_id: str = Field(min_length=1, max_length=64)
    request_id: str = Field(min_length=8, max_length=100)


class RewindInput(StrictModel):
    request_id: str = Field(min_length=8, max_length=100)
    answer_id: str | None = Field(default=None, max_length=100)


class AnswerNavigationInput(StrictModel):
    request_id: str = Field(min_length=8, max_length=100)
    cursor: str = Field(min_length=1, max_length=100)
    expected_version: int
