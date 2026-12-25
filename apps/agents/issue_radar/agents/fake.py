from . import Assignment, IssueRef, RawComplaint


class FakeAgent:
    """Canned results per (app, source). A value that is an Exception is raised, to simulate a failing source."""

    def __init__(self, canned: dict[tuple[str, str], list[RawComplaint] | Exception], assign_error: Exception | None = None):
        self.canned = canned
        self.assign_error = assign_error
        self.calls: list[tuple[str, str]] = []
        self.kinds: dict[str, str] = {}
        self.prompts: list[str] = []  # what `ask` was given, such as a digest
        self.digest_reply = ""

    def collect(self, app_name: str, source: str, kind: str = "agent_builder") -> list[RawComplaint]:
        self.calls.append((app_name, source))
        self.kinds[app_name] = kind
        result = self.canned.get((app_name, source), [])
        if isinstance(result, Exception):
            raise result
        return result

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.digest_reply

    def assign(self, complaint: RawComplaint, issues: list[IssueRef]) -> Assignment:
        if self.assign_error:
            raise self.assign_error
        for issue in issues:
            if issue.title.strip().lower() == complaint.summary.strip().lower():
                return Assignment(issue_id=issue.id, title=issue.title)
        return Assignment(issue_id=None, title=complaint.summary or complaint.text[:60], theme="")

    def assign_many(self, complaints: list[RawComplaint], issues: list[IssueRef]) -> list[Assignment]:
        return [self.assign(complaint, issues) for complaint in complaints]
