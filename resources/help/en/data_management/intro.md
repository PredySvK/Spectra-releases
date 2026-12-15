# Data Management

Working with measured data and result sets:

- [Importing data](topic:import/intro) -- add measurement folders to the Data Pool.
- [Filtering](topic:filtering/intro) -- narrow the measurements by metadata.
- [Selections](topic:selections/intro) -- save and reuse a chosen set of measurements.
- [Result Pool](topic:results/intro) -- computed results kept in the project.
- [Batch](topic:batch/intro) -- compute a result set for many measurements at once.

## Data Pool tree

| Look | Meaning |
|---|---|
| red, struck out | the file is no longer where the project expects it; its channels cannot be opened |
| grey, cannot be dragged | the file or channel cannot be read as a time signal |

Right-click a measurement:

- **Locate '…'** (missing file only): pick the file's new location. The project keeps its metadata, unit corrections and result sets; the file's folder is read again.
- **Show in File Explorer**, **Copy path**.
- **Remove … from Data Pool**: takes it out of the working set only. The project keeps its metadata, Test Setup and result sets; adding the folder again brings it back.

**Metadata fields differ between folders** appears when one field name means different things in two folders (e.g. a spreadsheet column here, a file header there). The fields are merged; tick one to keep it out of the Filter panel (the same as switching off its *Active Status*, see [Metadata](topic:import/metadata)). The answer is stored in the project.
