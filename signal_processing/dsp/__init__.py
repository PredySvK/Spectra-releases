"""
DSP recipes: one module per analysis (`spectrum`, `spectrogram`, `order_cut`,
`levels`), the tracking front half they share (`tracking`, `tracked_matrix`,
`preconditions`), and the signal preparation they use (`windows`, `dc_offset`).

The recipes are composed from the steps in `steps/`. No facade -- import the
recipe module you need.
"""
