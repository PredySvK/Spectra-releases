# Reading and navigating graphs

A graph tab can show several curves together. Use the mouse to inspect a region, then return to the full view when you need the whole measurement again. The graph title also explains when a curve is hidden because it cannot share the graph's axes.

## Move and zoom

- **Pan:** drag with the left mouse button to move the view.
- **Zoom:** turn the mouse wheel over the plot to zoom around the pointer. Hold the right mouse button and move the mouse to scale both the X and Y axes.
- **Show all:** right-click the plot and choose **View All**. You can also move the pointer over the plot and click the **A** autoscale button in its lower-left corner when it appears.

Dragging inside the plot pans the view. To add the same channel to another graph, drag it from the channel list in the Explorer onto the destination graph.

## Compare curves

Double-clicking several selected channels in the Data Pool opens them together in one comparison graph. The comparison graph is of the active analysis tab's kind and holds what opening the channels one by one would give: [Overall Level](topic:overall_level/intro) curves in *Overall Level*, every order listed in the ribbon for each channel in *[Order Tracking](topic:order_tracking/intro)*, [spectra](topic:spectrum/intro) in *Spectrum 1D*, and [time signals](topic:raw_data/intro) in *Project* and the other tabs. *[Spectrogram 2D](topic:spectrogram/intro)* opens the first channel and the System Log names the others; drag more onto the graph to add their spectrograms. [Imported order cuts](topic:import/formats) mixed with other channels open only in *Order Tracking* and are skipped, with a warning, elsewhere. A channel whose file has no [tacho](topic:shared/tracking) is refused with an error in the log while the other channels still open; a new comparison graph nothing could be loaded into closes again. You can also drag a channel from the Explorer onto an existing graph to add it. A graph can contain multiple curves, but it has one X-axis domain. Curves with a different X quantity are shown only when the application has an exact conversion for that curve. For example, an order curve can be shown against frequency when its order is known; a time curve cannot be placed on a frequency axis ([units](topic:units/intro)). The title identifies curves that do not fit the current X axis.

The active graph is the selected workspace tab. Ribbon actions that operate on a graph use that tab, and may require a particular analysis type. Select the graph tab you intend to work with before using those actions.

## Axes and legend

Frequency can be shown on the axis in Hz or RPM, and you can switch between them ([X axis unit](topic:units/intro)).

For controls that affect curve rendering, see [Graph Rendering](topic:settings/graph_defaults). To load saved curves into the active graph, see [Result Pool](topic:results/intro).

For the hover readout and the selected-curve highlight, see [Cursor and Highlight](topic:tools/cursor).

Click a curve's sample in the legend to hide the curve, and click it again to show it. A hidden curve is skipped by the [Cursor Box, Highlight](topic:tools/cursor) and [Track cursor](topic:tools/track_cursor) and stays in Evaluation. The next redraw of the graph — a unit, Format or Trace filter change, or a Refresh — shows it again, and a saved project does not remember it.

To choose which parts name each curve in the legend, right-click the graph and choose **Legend Settings…** ([Legend Settings](topic:graphs/legend_settings)).

## Missing channels and result sets

A channel whose file is missing or cannot be read, and a result set that cannot be read, stay on the graph as a grey legend row ⚠ with the reason. When the file is back (for example after **Locate '…'** in the [Data Pool](topic:data_management/intro)), it is loaded again by itself. Right-click the row › **Remove from graph** to drop it for good. A graph none of whose content could be loaded still opens and says so in its title; saving the project keeps it.

## Refresh

**Refresh** recomputes every channel on the graph in front with the ribbon's current settings. Curves loaded only from a [result set](topic:results/intro) are not recomputed. Format and amplitude changes re-scale the graph at once, without Refresh.

- **Refresh Last N** (arrow beside Refresh): recomputes only the N channels added last; the others stay as they are.
- **Auto Refresh** (checkbox under Refresh, off by default, one switch for all analysis tabs): every change of a compute parameter refreshes the graph in front when it is of that tab's kind. If one refresh takes longer than 3 s, the app asks whether to turn Auto Refresh off.

## Graph tabs

| Action | How |
|---|---|
| Rename | double-click the tab, or right-click › **Rename Tab…**; an empty name restores the automatic label |
| Automatic label back | right-click › **Reset Tab Label** |
| Close several | right-click › **Close Others** / **Close All** |
| Last used tab | **Ctrl+Tab** / **Ctrl+Shift+Tab**; releasing Ctrl confirms, **Esc** returns |
| Find a tab | **▾** at the right end of the tab bar, or **Ctrl+E** |
