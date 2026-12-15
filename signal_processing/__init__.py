"""
Domain floor (computation): how an answer is computed from the data.

`dsp/` holds the analysis recipes (spectrum, spectrogram, order cut, levels)
built from the steps in `dsp/steps/`; `result_blocks` is the one synchronous
path from a loaded time block to a result block; `workflow` is the
block-workflow engine and `workflow_readiness` says whether a chain can run;
`evaluation/` pulls Single values out of curves. Only `evaluation/` has a
facade -- otherwise import the module you need.

What does not belong here: reading files (io_modules/), choosing which curves
or measurements are relevant (selection/), app_context, main, or Qt.
"""
