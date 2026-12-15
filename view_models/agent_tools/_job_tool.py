"""job: follow, wait for or cancel a job a tool started (mcp-server §1.359)."""

from ._tool_definition import PROJECT_NONE, ToolDefinition

JOB = "job"

# What job does with a job (mcp-server §1.359).
JOB_STATUS = "status"
JOB_WAIT = "wait"
JOB_CANCEL = "cancel"
JOB_ACTIONS = (JOB_STATUS, JOB_WAIT, JOB_CANCEL)


JOB_TOOL = ToolDefinition(
    name=JOB,
    title="Job",
    description=(
        "Follow a job a tool started (compute, report, evaluate, export and "
        "describe(what=\"measurement\" or \"import_template\" with samples) and save_import_template "
        "answer with a `job_id` when they run longer than 20 s). action=\"status\": its state and progress now. "
        "action=\"wait\": waits up to 45 s; a job that ends meanwhile gives exactly "
        "the answer of the tool that started it, else its progress -- call wait again. "
        "action=\"cancel\": stops it, only when the user asks; a cancelled job writes "
        "nothing. Stopping a wait does not stop the job."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(JOB_ACTIONS),
                "description": "What to do with the job.",
            },
            "job_id": {
                "type": "string",
                "description": "The `job_id` the starting tool answered with.",
            },
        },
        "required": ["action", "job_id"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    project_access=PROJECT_NONE,
)
