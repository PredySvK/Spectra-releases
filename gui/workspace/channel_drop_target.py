# =====================================================================
# FILE: gui/workspace/channel_drop_target.py
# =====================================================================
"""
Accepts an internal channel drag and forwards its payload upward.

Mixed into GraphDock. One home owns the MIME type name
"application/x-nvh-channels" and the payload shape, so a typo cannot make a
drop silently do nothing in one place only.

A plain mixin (like BandRmsCursorsMixin), placed before QWidget in
GraphDock's bases. GraphDock declares the signals and calls setAcceptDrops(True).
"""

import json

from PySide6.QtCore import Qt


CHANNEL_DRAG_MIME = "application/x-nvh-channels"
# A Selection dragged out of the Explorer's Selections tab: its name, which the
# drop target hands up to be expanded into channels once (#465).
SELECTION_DRAG_MIME = "application/x-nvh-selection"


class ChannelDropTargetMixin:
    # Emits GraphDock.sig_channels_dropped / sig_selection_dropped, which
    # decouple the dock from the routing logic in Workspace.

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(CHANNEL_DRAG_MIME) or mime.hasFormat(SELECTION_DRAG_MIME):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        """Extracts JSON payload and routes it up to the Workspace."""
        if event.mimeData().hasFormat(SELECTION_DRAG_MIME):
            self.sig_selection_dropped.emit(
                bytes(event.mimeData().data(SELECTION_DRAG_MIME)).decode("utf-8"))
            event.acceptProposedAction()
            return
        try:
            raw_descriptors = json.loads(
                bytes(event.mimeData().data(CHANNEL_DRAG_MIME)).decode("utf-8")
            )
            if raw_descriptors:
                self.sig_channels_dropped.emit(raw_descriptors)
                event.acceptProposedAction()
            else:
                event.ignore()
        except Exception:
            event.ignore()
