"""
Data floor: what shape the data has.

Plain data classes and constants every other floor shares: the project model
(`project_model`), measurement and channel metadata (`models`, `data_block`),
DSP configurations (`dsp_configs`), units, the workflow graph, the Theme, and
the other records a feature passes between floors. Most components here are
single modules -- import the one you need (`from core.project_model import
NVHProject`); `import_template/` and `theme/` are packages with a facade.

What does not belong here: reading or writing files (io_modules/), any
transformation of the data (signal_processing/, selection/), or anything that
imports a higher floor or Qt.
"""
