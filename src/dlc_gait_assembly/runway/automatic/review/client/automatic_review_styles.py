"""Own review stylesheet rules and their original cascade positions."""

from dlc_gait_assembly.shared.client.theme import theme_application_state as theme


def label_editor_stylesheet() -> str:
    return f"""
        QDialog#LabelCorrectionDialog {{
            background: {theme.BACKGROUND};
        }}
        QFrame#LabelEditorSidebar, QFrame#LabelEditorTimelinePanel,
        QFrame#LabelEditorCanvasPanel, QFrame#LabelEditorReviewPanel {{
            background: {theme.SURFACE};
            border: 1px solid {theme.BORDER};
            border-radius: 5px;
        }}
        QLabel#LabelEditorTitle {{
            font-size: 17px;
            font-weight: 650;
            color: {theme.TEXT};
        }}
        QLabel#LabelEditorHeading {{
            font-size: 13px;
            font-weight: 650;
            color: {theme.TEXT};
        }}
        QLabel#LabelEditorInfo {{
            font-size: 13px;
            color: {theme.TEXT};
        }}
        QLabel#LabelEditorFrameInfo {{
            font-size: 13px;
            font-weight: 500;
            color: {theme.TEXT};
        }}
        QLabel#LabelEditorConfidence {{
            color: {theme.STATUS_READY};
            font-size: 15px;
            font-weight: 650;
        }}
        QLabel#LabelEditorError {{
            color: {theme.STATUS_ERROR};
            padding: 4px;
        }}
        QSplitter#LabelEditorSplitter::handle {{
            background: transparent;
        }}
        QSplitter#LabelEditorSplitter::handle:hover {{
            background: {theme.BORDER};
        }}
        QStackedWidget#LabelEditorPreview {{
            background: {theme.CANVAS};
        }}
        QGraphicsView#LabelEditorCanvas {{
            border: 0;
        }}
        QLabel#LabelEditorEmpty {{
            color: {theme.CANVAS_TEXT};
            padding: 16px;
        }}
        QListView#LabelFrameList, QListWidget#LabelMarkerList {{
            background: {theme.SURFACE};
            border: 0;
            padding: 0;
            color: {theme.TEXT};
            outline: 0;
        }}
        QListView#LabelFrameList::item, QListWidget#LabelMarkerList::item {{
            min-height: 17px;
            padding: 2px 6px;
            border-radius: 3px;
        }}
        QListView#LabelFrameList::item:hover, QListWidget#LabelMarkerList::item:hover {{
            background: {theme.PANEL};
        }}
        QListView#LabelFrameList::item:selected, QListWidget#LabelMarkerList::item:selected {{
            background: {theme.SOFT};
            color: {theme.TEXT};
            border-left: 2px solid {theme.TOOL_1};
            padding-left: 5px;
        }}
        QDialog#LabelCorrectionDialog QPushButton {{
            border-radius: 4px;
            padding: 3px 7px;
            min-height: 18px;
        }}
        QPushButton#LabelModeButton {{
            border-color: transparent;
        }}
        QPushButton#LabelModeButton:hover {{
            background: {theme.PANEL};
        }}
        QPushButton#LabelModeButton:checked {{
            background: {theme.SOFT};
            border: 1px solid {theme.BORDER};
            font-weight: 600;
        }}
        QDialog#LabelCorrectionDialog QComboBox, QDialog#LabelCorrectionDialog QSpinBox {{
            min-height: 18px;
            padding: 2px 6px;
        }}
    """


AUTOMATIC_REVIEW_RULES = (
    (
        39,
        """QFrame#PipelineReviewPanel {
    background: {theme.SURFACE};
    border: 1px solid {theme.PRIMARY};
    border-radius: 3px;
}
""",
    ),
    (
        40,
        """QStackedWidget#PipelineReviewPreviewStack,
QListWidget#PipelineReviewVideoList,
QLabel#PipelineStickplotPreview {
    background: {theme.CANVAS};
    border: 1px solid {theme.BORDER};
    color: {theme.CANVAS_TEXT};
    font-size: 13px;
}
""",
    ),
    (
        41,
        """QLabel#PipelineStickplotPreview {
    background: white;
}
""",
    ),
    (
        42,
        """QListWidget#PipelineReviewVideoList::item {
    background: {theme.CANVAS};
    color: {theme.CANVAS_TEXT};
    padding: 4px 6px;
    border-bottom: 1px solid {theme.BORDER};
}
""",
    ),
    (
        43,
        """QListWidget#PipelineReviewVideoList::item:selected {
    background: {theme.SOFT};
    color: {theme.TEXT};
}
""",
    ),
    (
        44,
        """QTabWidget#PipelineComponentTabs::pane {
    background: {theme.CANVAS};
    border: 1px solid {theme.BORDER};
}
""",
    ),
    (
        45,
        """QTabWidget#PipelineComponentTabs QTabBar::tab {
    padding: 4px 8px;
    font-size: 13px;
}
""",
    ),
    (
        46,
        """QLabel#PipelineReviewTitle {
    color: {theme.TEXT};
    font-size: 15px;
    font-weight: 700;
}
""",
    ),
    (
        47,
        """QLabel#PipelineReviewDescription {
    color: {theme.TEXT};
    font-size: 13px;
}
""",
    ),
)
