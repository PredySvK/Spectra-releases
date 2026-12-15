"""
`ProjectJobOwner`: the Job owner of the project as opened, one per New or Open.
"""

from orchestration.job_owner._job_owner import JobOwner, JobOwnerLevel

PROJECT_REPLACED = "project replaced"


class ProjectJobOwner:
    """
    The owner of the open project's work, for components that outlive one
    project. Each run takes `current` when it starts, so its results land
    only while that project, as opened, is still the open one.

    `replace()` is the project swap's: every New or Open is a new owner, the
    same file opened again too (AS06), and the outgoing one ends with all its
    work.
    """

    def __init__(self, application: JobOwner):
        self._application = application
        self._current = application.open(JobOwnerLevel.PROJECT, "project")

    @property
    def application(self) -> JobOwner:
        """The application's owner, for work that outlives every project (a written file)."""
        return self._application

    @property
    def current(self) -> JobOwner:
        """The owner of the project open now."""
        return self._current

    def replace(self) -> JobOwner:
        """Ends the outgoing project's owner and returns the incoming project's."""
        self._current.end(PROJECT_REPLACED)
        self._current = self._application.open(JobOwnerLevel.PROJECT, "project")
        return self._current
