# Connecting a client

Done once per client. Spectra's server is the file `spectra-mcp.exe` in the folder where Spectra is installed, by default `%LOCALAPPDATA%\Programs\Spectra`. If you chose another folder when installing, use that one below.

## Claude Code, Codex, Cursor

Paste this into the agent's chat and let it do the rest:

> *Register the MCP server named `spectra` for my user, for all projects. Its command is `%LOCALAPPDATA%\Programs\Spectra\spectra-mcp.exe` with no arguments; use the full path.*

Then restart the client.

## Claude desktop

1. In Claude open **Settings › Developer › Edit Config**.
2. Add this to the file it opens, with your Windows user name instead of `YOUR-NAME`. If the file already has `"mcpServers"`, add only the `"spectra"` part inside it.

```json
{
  "mcpServers": {
    "spectra": {
      "command": "C:\\Users\\YOUR-NAME\\AppData\\Local\\Programs\\Spectra\\spectra-mcp.exe"
    }
  }
}
```

3. Save the file and restart Claude.

## Check it

Ask the agent *"Which Spectra tools do you have?"*. It should list the tools from [AI agents (MCP)](topic:ai_agents/intro).

## Permissions

Before an agent uses a tool, the client asks you whether it may. Tools that only read (Describe, Find measurements, Evaluate) are safe to allow always; for the tools that change the project, it is worth letting the client ask.

What the agents did is logged in `%LOCALAPPDATA%\Spectra\logs`, one file per start. The log never holds measured values.
