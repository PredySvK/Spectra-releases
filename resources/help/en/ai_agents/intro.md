# AI agents (MCP)

An AI assistant such as Claude, Cursor or Codex can work with Spectra projects for you: open a project, find measurements, compute results, read their values and export them. You tell it in plain words what you want; it decides which Spectra tools to use and in what order. The Spectra window does not have to be open.

Spectra connects to the assistant through **MCP** (Model Context Protocol), a standard way for AI applications to use the tools of other programs. Setting it up once is enough: [Connecting a client](topic:ai_agents/connect).

| Term | Meaning |
|---|---|
| **Client** | The application you chat in: Claude desktop, Claude Code, Cursor, Codex. |
| **Agent** | The AI working in the client. |
| **Tool** | One action Spectra offers the agent. The agent picks the tools itself. |

## Tools

| Tool | What it does |
|---|---|
| **Open project** | Opens a project or creates a new one; on request also shows it in a Spectra window. |
| **Describe** | Tells what the project holds: measurements, Test setups, metadata, selections, result sets, DSP parameters. |
| **Find measurements** | Searches the Data Pool by metadata. |
| **Save selection** | Saves the measurements found as a [selection](topic:selections/intro). |
| **Compute** | Computes a spectrum, order cuts, a spectrogram or an Overall Level over a selection and saves it as a [result set](topic:results/intro). |
| **Evaluate** | Reads numbers from curves, as the [Evaluation](topic:evaluation/intro) card does: maximum, top N maxima, typed orders, dominant orders. |
| **Export** | Writes curves to CSV, an Evaluation to XLSX, or a graph to PNG. |
| **Report** | Builds a PowerPoint presentation of one run from a Report template, e.g. Order analysis: computes a spectrogram, an Overall Level and the order cuts of the dominant orders, and keeps them as result sets; or Measurement comparison: compares several measurements, one curve per measurement, with an Overview slide and Max tables. |
| **Update Data Pool** | Adds files and folders, re-reads the data folders. |
| **Change DSP parameters** | Changes the computation parameters you use in the Spectra window too. |
| **Delete** | Deletes a selection or a result set; Spectra asks you first. |
| **Save Import template** | Creates a new [Import template](topic:import/template_wizard) for table files. |
| **Job** | Follows or cancels a long computation running in the background. |
| **Save project** | Confirms the project is saved. |

The agent never sees the raw signal, never removes measurements from the Data Pool and never changes the DSP Defaults.
