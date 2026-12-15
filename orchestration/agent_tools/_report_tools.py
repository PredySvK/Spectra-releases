"""
report (mcp-tools §1.389): the Agent builds a Report (`.pptx`) from a Report
template over a saved Measurement selection. The frame every template runs
in -- naming, refusal, DSP choice, the job, take-back, the Slide master and
writing -- is `_report_run.py`; each template supplies only its own part
(`_order_analysis.py`, `_measurement_comparison.py`).
"""

from typing import Any, Dict

from view_models.agent_tools import REPORT_MEASUREMENT_COMPARISON, REPORT_ORDER_ANALYSIS

from ._agent_host import AgentHost
from ._measurement_comparison import MEASUREMENT_COMPARISON
from ._order_analysis import ORDER_ANALYSIS
from ._report_run import ReportTemplate, run_report_template
from ._tool_call import ToolCall

# The `template` argument -> its Report template.
_TEMPLATES: Dict[str, ReportTemplate] = {REPORT_ORDER_ANALYSIS: ORDER_ANALYSIS,
                                          REPORT_MEASUREMENT_COMPARISON: MEASUREMENT_COMPARISON}


def run_report(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """report(project, template, selection, name?, dsp?, folder?, Report parameters); the write rules ran before."""
    run_report_template(call, host, arguments, _TEMPLATES[arguments["template"]])
