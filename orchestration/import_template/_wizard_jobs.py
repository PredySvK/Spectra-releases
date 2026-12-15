"""
`TemplateWizardJobs`: the import wizard's background work, run through the
wizard's own Job owner (background-work §1.412) -- reading the samples (at opening, when files are added, and again when
the text format changes), the further files of the first sample's kind, and the
preview of every sample -- and the one rule for whether the preview still holds.

Whether and when the preview runs is decided here alone: a click, a sample
added or removed and the guessed roles preview at once, typing (step 1's
answers, step 2's choices, the name, step 3's roles) after a pause that a newer
change starts again. The preview is kept with the question it answers (the
template and the samples' revision); it holds while the wizard asks the same
question. One that
lands after the question changed is kept but is not current, and an older one
never replaces the current one. The preview also splits every channel's texts
into chips on the worker; when the current one lands, its chips go to step 3
(`TemplateWizard.slots`), which guesses the roles from them until the user gave
one, and the guess is previewed at once. Step 3's commands go to the slots
directly; what they change comes back through the slots' listener.

A template opened for editing is read with its own text format and
its answers and choices are the wizard's from the start. The ending (library,
misfit report, project) says which actions the last step offers and why one
cannot be used yet (`resolve_action_problems`); the optional duplicate check
runs on the first sample on a worker, never at scan; its groups hold while
the template and the first sample are the ones they were found for, and the
choice is written into the template (`keep_duplicates`).
"""

from typing import Callable, Dict, Iterable, Optional, Sequence, Tuple

from core.import_template import ImportTemplate
from core.jobs import job_step
from io_modules.import_template import TextFormat, build_text_format, read_more_samples, read_samples
from orchestration.job_owner import DIALOG_CLOSED, JobOwner, JobOwnerLevel, WorkKind
from view_models.import_template import (
    ROLES_CUT, ROLES_REFUSED, ROLES_SELECTED, STALE_PREVIEW, SamplePreview, TemplateWizard, WizardEnding,
    build_duplicate_groups, build_sample_preview,
)

# The wizard's kinds of work. Each replaces its older run on the same wizard:
# only the answer to the question asked now is wanted.
READ_SAMPLES = WorkKind("read_samples", replaces=True)           # at opening and when the text format changed
READ_ADDED_SAMPLES = WorkKind("read_added_samples", replaces=True)   # an Add: the newer read holds every file asked for
PREVIEW_SAMPLES = WorkKind("preview_samples", replaces=True)
CHECK_DUPLICATES = WorkKind("check_duplicates", replaces=True)
# How long typing pauses before its preview starts; a newer change starts the pause again.
PREVIEW_PAUSE_MS = 250

# What `on_change` says changed; the listener reads the rest from `TemplateWizardJobs`.
SAMPLES_OPENED = "opened"        # the samples were read: `wizard` exists
SAMPLES_CHANGED = "samples"      # a sample was added, removed or read again (refusals too)
SAMPLES_CHOICE = "choice"        # an answer or a choice changed the template; its preview is on its way
SAMPLES_PREVIEW = "preview"      # a preview landed
SAMPLES_ROLES = "roles"          # step 3's roles were guessed from the landed chips; their preview is on its way
SAMPLES_SELECTED = "selected"    # step 3 selected another channel: only the drawing changes
SAMPLES_MESSAGE = "message"      # `message` is news for the status line
SAMPLES_DUPLICATES = "duplicates"    # the duplicate check started, landed or failed


def _read_opening(paths: Sequence[str], text_format: TextFormat) -> Tuple[tuple, Tuple[str, ...]]:
    """The samples the wizard opens on, and the further files of the first one's kind in its folder (a worker)."""
    return read_samples(paths, text_format), read_more_samples(paths[0])


class TemplateWizardJobs:
    """
    "Read and preview the wizard's samples, and tell me what still holds."

    `on_change(kind)` runs on the thread that called the method that started
    the work -- the GUI thread in the application -- with one of the
    `SAMPLES_*` kinds. Nothing here waits: every read is a job of the
    wizard's own Job owner, opened below `owner`, and a newer job of a kind
    replaces the older one. Two wizards are two owners and never cancel each
    other; `cancel()` ends this one's, and nothing of its work lands after.
    """

    def __init__(self, owner: JobOwner, on_change: Callable[[str], None], ending: Optional[WizardEnding] = None):
        self._jobs = owner.open(JobOwnerLevel.TAB, "Import wizard")
        self.on_change = on_change
        self.ending = ending if ending is not None else WizardEnding()
        self.wizard: Optional[TemplateWizard] = None
        self.message = ""
        self._preview: Optional[Tuple[tuple, SamplePreview]] = None
        self._duplicates: Tuple[Optional[tuple], tuple] = (None, ())     # (the question it answers, the groups)
        self._duplicate_note = ""
        self._adding: Tuple[str, ...] = ()       # the files an Add asked for that have not landed yet

    # ---- the samples --------------------------------------------------------------

    def open(self, paths: Sequence[str], template: Optional[ImportTemplate] = None) -> None:
        """
        Reads the samples (each with the first one's suffix) and the first one's folder on a worker; then previews.
        With a `template` the samples are read with its text format and the wizard shows its choices.
        """
        paths = tuple(paths)
        if not paths:
            self._take(TemplateWizard((), (), template))
            self.on_change(SAMPLES_OPENED)
            return
        taken, refused = TemplateWizard(()).resolve_added(paths)

        def opened(landed) -> None:
            reads, more = landed
            self._take(TemplateWizard(reads, more, template))
            self.wizard.refuse(self.wizard.refusals + refused)
            self.on_change(SAMPLES_OPENED)
            self.run_preview()

        self._jobs.run(
            READ_SAMPLES, "Read the import wizard's samples",
            [job_step("Read samples", _read_opening, taken,
                      build_text_format(template) if template is not None else TextFormat())],
            lane="interactive", quiet=True,
            on_step=lambda landed, _index: opened(landed),
            on_error=lambda message, _index: self._say(f"The samples cannot be read: {message}"))

    def add_samples(self, paths: Iterable[str]) -> None:
        """
        Reads further samples on a worker; a file of another suffix is refused with the reason at once.
        An Add while an earlier one is still being read reads the earlier files too, so the newer
        job holds every file asked for and replacing the older one loses none.
        """
        if self.wizard is None:
            return
        accepted, refused = self.wizard.resolve_added(self._adding + tuple(paths))
        self.wizard.refuse(refused)
        self.on_change(SAMPLES_CHANGED)
        self._adding = accepted
        if not accepted:
            return
        text_format = build_text_format(self.wizard.template)

        def landed(reads) -> None:
            if self.wizard is None:
                return
            read = {read.path for read in reads}
            self._adding = tuple(path for path in self._adding if path not in read)
            self.wizard.add_samples(reads)
            self.on_change(SAMPLES_CHANGED)
            self.run_preview()

        self._jobs.run(
            READ_ADDED_SAMPLES, "Read further samples",
            [job_step("Read samples", read_samples, accepted, text_format)],
            lane="interactive", quiet=True,
            on_step=lambda reads, _index: landed(reads),
            on_error=lambda message, _index: self._fail_adding(message))

    def _fail_adding(self, message: str) -> None:
        self._adding = ()
        self._say(f"The samples cannot be read: {message}")

    def remove_sample(self, path: str) -> None:
        if self.wizard is None:
            return
        problem = self.wizard.remove_sample(path)
        if problem:
            self._say(problem)
            return
        self.wizard.refuse(())
        self.on_change(SAMPLES_CHANGED)
        self.run_preview()

    # ---- choices ----------------------------------------------------------------------

    def answer(self, **fields) -> None:
        """Answers step 1's questions (SampleAnswers fields); previewed after a pause."""
        if self.wizard is not None:
            self.wizard.answer(**fields)
            self._typed()

    def choose_table(self, **fields) -> None:
        """Step 2's choices (TableChoices fields); previewed after a pause."""
        if self.wizard is not None:
            self.wizard.choose_table(**fields)
            self._typed()

    def choose_heading_row(self, path: str, sheet: str, row: int) -> None:
        self._choose(lambda wizard: wizard.choose_heading_row(path, sheet, row))

    def choose_data_row(self, path: str, sheet: str, row: int) -> None:
        self._choose(lambda wizard: wizard.choose_data_row(path, sheet, row))

    def find_heading_by_number(self, by_number: bool) -> None:
        self._choose(lambda wizard: wizard.find_heading_by_number(by_number))

    def name_template(self, name: str, file_pattern: str) -> None:
        if self.wizard is not None:
            self.wizard.name_template(name, file_pattern)
            self._typed()

    def _choose(self, choice: Callable[[TemplateWizard], str]) -> None:
        if self.wizard is None:
            return
        refusal = choice(self.wizard)
        if refusal:
            self._say(refusal)
            return
        self.on_change(SAMPLES_CHOICE)
        self.run_preview()

    # ---- the preview ----------------------------------------------------------------------

    def run_preview(self) -> None:
        """Previews the template on every sample now; reads the samples again first when their text format changed."""
        self._run_preview(0)

    def _typed(self) -> None:
        """A typed change: told now, previewed after the pause."""
        self.on_change(SAMPLES_CHOICE)
        self._run_preview(PREVIEW_PAUSE_MS)

    def _run_preview(self, delay_ms: int) -> None:
        if self.wizard is None:
            return
        text_format = self.wizard.resolve_text_format_to_read()
        if text_format is not None:
            revision = self.wizard.revision

            def reread(reads) -> None:
                if self.wizard is None or self.wizard.revision != revision:
                    return      # the samples changed meanwhile; their own preview follows
                self.wizard.replace_samples(reads, text_format)
                self.on_change(SAMPLES_CHANGED)
                self.run_preview()

            self._jobs.run(
                READ_SAMPLES, "Read the import wizard's samples again",
                [job_step("Read samples", read_samples, self.wizard.sample_paths, text_format)],
                lane="interactive", quiet=True, delay_ms=delay_ms,
                on_step=lambda reads, _index: reread(reads),
                on_error=lambda message, _index: self._say(f"The samples cannot be read: {message}"))
            return
        asked = self._question()
        self._jobs.run(
            PREVIEW_SAMPLES, "Import wizard preview",
            [job_step("Preview", build_sample_preview, self.wizard.samples, asked[0])],
            lane="interactive", quiet=True, delay_ms=delay_ms,
            on_step=lambda preview, _index: self._land_preview(asked, preview),
            on_error=lambda message, _index: self._say(f"The preview failed: {message}"))

    @property
    def preview(self) -> Optional[SamplePreview]:
        """The newest preview that landed, current or not."""
        return self._preview[1] if self._preview is not None else None

    def is_preview_current(self) -> bool:
        return self.wizard is not None and self._preview is not None and self._preview[0] == self._question()

    def resolve_step_problem(self, step: int, builtin_names: Optional[Iterable[str]] = None) -> str:
        """Why Next (Save on the last step) is off on `step`; a stale preview counts as none."""
        if self.wizard is None:
            return "The samples are still being read."
        current = self.preview if self.is_preview_current() else None
        return self.wizard.resolve_step_problem(step, current, builtin_names)

    @property
    def template(self) -> Optional[ImportTemplate]:
        return self.wizard.template if self.wizard is not None else None

    def resolve_action_problems(self) -> Dict[str, str]:
        """Each action the ending offers -> why it cannot be used now (blank: it can); a stale preview blocks all."""
        actions = self.ending.resolve_actions()
        if self.wizard is None:
            return {action: "The samples are still being read." for action in actions}
        if not self.is_preview_current():
            return {action: STALE_PREVIEW for action in actions}
        return {action: self.ending.resolve_problem(action, self.wizard, self._preview[1]) for action in actions}

    # ---- duplicates -----------------------------------------------------------------------------

    def run_duplicate_check(self) -> None:
        """Looks for duplicate curves in the first sample, on a worker (never at scan)."""
        if self.wizard is None or not self.wizard.samples:
            return
        asked = self._duplicate_question()
        self._duplicate_note = "Checking…"
        self.on_change(SAMPLES_DUPLICATES)

        def landed(groups) -> None:
            self._duplicates = (asked, groups)
            self._duplicate_note = ""
            self.on_change(SAMPLES_DUPLICATES)

        def failed(message) -> None:
            self._duplicate_note = f"The check failed: {message}"
            self.on_change(SAMPLES_DUPLICATES)

        self._jobs.run(
            CHECK_DUPLICATES, "Check the first sample for duplicate curves",
            [job_step("Check", build_duplicate_groups, self.wizard.samples[0], self.wizard.template)],
            lane="interactive", quiet=True,
            on_step=lambda groups, _index: landed(groups),
            on_error=lambda message, _index: failed(message))

    @property
    def duplicate_groups(self) -> tuple:
        """The duplicate groups found for the template and the first sample as they stand; none once either changed."""
        asked, groups = self._duplicates
        return groups if self.wizard is not None and asked == self._duplicate_question() else ()

    @property
    def duplicate_note(self) -> str:
        """What the duplicate check says now, for the line under its table."""
        asked, groups = self._duplicates
        if self._duplicate_note or asked is None:
            return self._duplicate_note
        if not self.duplicate_groups:
            if groups:
                return "The template or the first sample changed: check for duplicates again."
            warning = self.wizard.resolve_fixed_amplitude_warning(self.preview if self.is_preview_current() else None)
            return (f"No duplicate curves in the sample, but {warning}: copies are compared as read."
                    if warning else "No duplicate curves in the sample.")
        return f"{len(groups)} duplicated curve(s) found."

    def keep_duplicates(self, picks: Dict[int, int]) -> None:
        """Writes the duplicate choice (group number -> copy number kept) into the template, if the groups still hold."""
        groups = self.duplicate_groups
        if self.wizard is None or not groups:
            return
        self.wizard.keep_duplicates(groups, picks=picks)
        self._duplicates = (None, ())
        self._duplicate_note = "Saved in the template as the sheets and columns it reads."
        self.on_change(SAMPLES_CHOICE)
        self.on_change(SAMPLES_DUPLICATES)
        self.run_preview()

    # ---- the end ------------------------------------------------------------------------------

    def cancel(self) -> None:
        """Ends the wizard's Job owner: every job of it stops and nothing of it lands."""
        self._jobs.end(DIALOG_CLOSED)
        self._adding = ()

    # ---- inside -------------------------------------------------------------------------------

    def _question(self) -> tuple:
        return (self.wizard.template, self.wizard.revision)

    def _duplicate_question(self) -> tuple:
        """What the duplicate check answers: the template on the first sample (None without one)."""
        first = self.wizard.samples[0].path if self.wizard.samples else None
        return (self.wizard.template, first)

    def _land_preview(self, asked: tuple, preview: SamplePreview) -> None:
        if self.is_preview_current() and asked != self._question():
            return          # an older question's preview, landing after the current one
        self._preview = (asked, preview)
        guessed = self.is_preview_current() and self.wizard.slots.show_chips(preview.chips)
        self.on_change(SAMPLES_PREVIEW)
        if guessed:
            self.on_change(SAMPLES_ROLES)
            self.run_preview()

    def _take(self, wizard: TemplateWizard) -> None:
        self.wizard = wizard
        wizard.slots.listen(self._on_slots)

    def _on_slots(self, kind: str, why: str) -> None:
        """What step 3 changed: the roles (previewed after a pause), the chips' cuts (split again now), the drawing."""
        if kind == ROLES_REFUSED:
            self._say(why)
        elif kind == ROLES_SELECTED:
            self.on_change(SAMPLES_SELECTED)
        elif kind == ROLES_CUT:
            self.on_change(SAMPLES_CHOICE)
            self.run_preview()
        else:
            self._typed()

    def _say(self, message: str) -> None:
        self.message = message
        self.on_change(SAMPLES_MESSAGE)
