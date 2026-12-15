"""
The window's commands: one module per area of what the user can do from the
window (open or save a project, run a batch, manage the Data Pool, route a
drop, author a workflow...). A handler gathers what Qt knows, calls the floors
below, and shows the outcome. No facade -- import the module you need.
"""
