"""
Background work with a visible queue: progress, cancel, history.

`qt_job_runner.QtJobRunner` is the Qt side of the one JobRunner port
(orchestration/jobs): every background job goes through it, one step at a
time on a worker thread (`job_step_runner`). `jobs_dock` shows the queue and
its history; `job_status_bar` is the "what is running" strip. No facade --
import the module you need.
"""
