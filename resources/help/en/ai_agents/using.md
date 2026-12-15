# Using agents

Give the full path of the project and say what you want, for example:

- *"Open C:\Tests\Gearbox.nvhproject and tell me what it holds."*
- *"Find the run-ups of Test setup Gearbox and compute orders 2 and 4."*
- *"Which measurement has the highest 2nd order? List the top 5."*
- *"Export the order cuts as PNG and the maxima to XLSX."*
- *"Make an order analysis report of run 12."*
- *"Add the folder D:\Data\Week 12 to the Data Pool."*

A long computation runs in the background; the agent waits for it. What the agent computed appears in the [Result Pool](topic:results/intro) when you open the project.

## Watch out

- **No undo.** Spectra saves the project after every change the agent makes. Back up the project before larger work.
- **DSP parameters are shared.** When the agent changes them, your Spectra window computes with the new values too. Ask for a change only when you want it; for one computation the agent can use different values without changing yours.
- **Project open in a Spectra window.** The agent can only read it, as last saved, and cannot change it. Close the project in the window to let the agent write.
- **Data goes to the AI provider.** What the agent reads — file names, metadata, evaluated numbers — is sent to the provider of the AI model. Raw signals and whole curves are not; curves stay in files on your disk.
