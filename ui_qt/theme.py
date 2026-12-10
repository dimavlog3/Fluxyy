"""Dark palette and stylesheet for the PySide6 interface."""

from pathlib import Path

COLORS = {
    "link": "#86a4ff",
    "icon": "#e3eaf7",
    "accent": "#6c8cff",
    "accent_ink": "#10182d",
    "disabled": "#394258",
    "disabled_text": "#4f6fe0",
    "accent_pressed": "#5874e6",
    "accent_hover": "#7f9bff",
    "monitor": "#10131a",
    "editor_canvas": "#161b25",
    "missing_text": "#ff8591",
    "timeline": "#151922",
    "track_header": "#202735",
    "toggle": "#385477",
    "ruler": "#252c38",
    "track_even": "#1c2330",
    "header_text": "#c5cee0",
    "tick": "#9baac0",
    "tick_minor": "#57647a",
    "track_odd": "#232b39",
    "divider": "#344054",
    "overlap": "#8b493b",
    "video": "#345b95",
    "audio": "#226c59",
    "muted": "#414653",
    "missing": "#8c3441",
    "clip_header": "#151c2a",
    "volume": "#ecdf83",
    "keyframe": "#ffd47a",
    "trim": "#b9c9e1",
    "fade": "#f3c878",
    "fade_border": "#231f25",
    "marker": "#c5a6ff",
    "range": "#7ee3b6",
    "snap": "#71e6c1",
    "playhead": "#ffb751",
    "marquee": "#bad5ff",
    "track_text": "#e4ebf6",
    "flag_on": "#426d97",
    "flag_off": "#2b3649",
    "flag_border": "#54647a",
    "flag_text": "#edf2fc",
    "hint": "#adb9cd",
    "transform": "#a9c5ff",
    "handle": "#eaf1ff",
    "handle_border": "#4566a0",
    "window": "#111317",
    "surface": "#1a1d23",
    "surface_raised": "#252932",
    "hover": "#323847",
    "text": "#e8eaee",
    "muted_text": "#8b919c",
    "border": "#2a2e38",
    "ok": "#5fd08a",
    "warning": "#ff7b7b",
}


def make_qss(c):
    checkmark = Path(__file__).with_name("checkmark.png").as_posix()
    return f"""
    * {{
        font-family: "Segoe UI";
        font-size: 10.5pt;
        color: {c['text']};
    }}
    QMainWindow, QWidget#page {{
        background: {c['window']};
    }}
    QLabel#pageTitle {{
        font-size: 22pt;
        font-weight: 600;
    }}
    QFrame#navigationCard {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 12px;
    }}
    QFrame#navigationCard:focus, QPushButton#backButton:focus {{
        border-color: {c['accent']};
    }}
    QLabel#cardTitle {{
        font-size: 12pt;
        font-weight: 600;
    }}
    QLabel#cardKey {{
        background: {c['surface_raised']};
        color: {c['hint']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        font-size: 9pt;
    }}
    QPushButton {{
        background: {c['surface_raised']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        padding: 7px 14px;
    }}
    QPushButton[accent="true"] {{
        background: {c['accent']};
        color: {c['accent_ink']};
        border: none;
        font-weight: 600;
    }}
    QPushButton:disabled, QPushButton[accent="true"]:disabled {{
        background: {c['surface']};
        color: {c['muted_text']};
    }}
    QPushButton#gifMenuButton {{
        background: transparent;
        border-color: transparent;
        color: {c['hint']};
        padding: 4px 8px;
    }}
    QPushButton#gifMenuButton:hover, QPushButton#gifMenuButton:focus {{
        background: {c['surface']};
        border-color: {c['border']};
        color: {c['text']};
    }}
    QPushButton#gifMenuButton:focus {{
        border-color: {c['accent']};
    }}
    QLineEdit, QComboBox {{
        background: {c['surface_raised']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        padding: 6px 10px;
    }}
    QLineEdit:focus, QComboBox:focus {{
        border-color: {c['accent']};
    }}
    QComboBox {{
        padding-right: 28px;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 26px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        image: none;
    }}
    QComboBox QAbstractItemView {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        selection-background-color: {c['accent']};
        selection-color: {c['accent_ink']};
    }}
    QProgressBar {{
        background: {c['surface_raised']};
        border: none;
        border-radius: 4px;
        height: 8px;
    }}
    QProgressBar::chunk {{
        background: {c['accent']};
        border-radius: 4px;
    }}
    QLabel#imageDropTitle {{
        font-size: 13pt;
        font-weight: 600;
    }}
    QLabel#imageSecondary {{
        color: {c['hint']};
    }}
    QLabel#imageFieldLabel {{
        min-width: 88px;
    }}
    QListWidget#imageFiles {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        outline: none;
    }}
    QListWidget#imageFiles::item:selected {{
        background: {c['surface_raised']};
    }}
    QTableWidget, QPlainTextEdit#downloadInput {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        gridline-color: {c['border']};
        selection-background-color: {c['toggle']};
        selection-color: {c['text']};
    }}
    QHeaderView::section {{
        background: {c['surface_raised']};
        color: {c['text']};
        border: 1px solid {c['border']};
        padding: 5px 8px;
    }}
    QLabel#tagArtwork {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        color: {c['hint']};
    }}
    QPushButton#tagTool {{
        padding: 6px 9px;
    }}
    QScrollArea {{
        border: none;
        background: {c['window']};
    }}
    QScrollArea#imageEditorScroll, QWidget#imageEditorControls, QFrame#imageEditorPanel {{
        background: {c['surface']};
        border-radius: 8px;
    }}
    QLabel#imageEditorSection {{
        color: {c['hint']};
        font-weight: 600;
        padding-top: 4px;
    }}
    QPushButton#imageEditorTool {{
        min-width: 28px;
        min-height: 28px;
        padding: 1px;
        font-size: 12pt;
        font-weight: 600;
    }}
    QPushButton#imageEditorTool:hover {{
        background: {c['hover']};
    }}
    QPushButton#imageEditorTool:checked, QPushButton#imageEditorTool:checked:hover {{
        background: {c['accent']};
        color: {c['accent_ink']};
        border-color: {c['accent']};
    }}
    QLabel#gifPreview {{
        background: {c['editor_canvas']};
        border: 1px solid {c['border']};
        border-radius: 8px;
    }}
    QLabel#gifPreviewName, QLabel#gifEstimate {{
        color: {c['hint']};
    }}
    QPushButton#gifCropButton, QPushButton#gifFolderButton {{
        padding: 5px 9px;
    }}
    QPushButton#gifCropButton:checked {{
        background: {c['accent']};
        color: {c['accent_ink']};
        border-color: {c['accent']};
    }}
    QListWidget#imageEditorHistory {{
        background: {c['window']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        padding: 3px;
        outline: none;
    }}
    QListWidget#imageEditorHistory::item {{
        padding: 3px 6px;
        border-radius: 4px;
    }}
    QListWidget#imageEditorHistory::item:hover {{
        background: {c['surface_raised']};
    }}
    QListWidget#imageEditorHistory::item:selected {{
        background: {c['toggle']};
        color: {c['text']};
    }}
    QPushButton#imageRemove {{
        padding: 0;
        font-size: 13pt;
    }}
    QPushButton#imageFormat {{
        padding: 6px 8px;
    }}
    QPushButton#imageFormat:checked {{
        color: {c['accent_ink']};
        background: {c['accent']};
        border-color: {c['accent']};
        font-weight: 600;
    }}
    QPushButton#imageFormat:checked:disabled {{
        background: {c['surface_raised']};
        color: {c['muted_text']};
        border-color: {c['border']};
    }}
    QLabel#imageFieldLabel, QCheckBox {{
        color: {c['text']};
    }}
    QCheckBox::indicator {{
        width: 14px;
        height: 14px;
        background: {c['surface_raised']};
        border: 1px solid {c['flag_border']};
        border-radius: 3px;
    }}
    QCheckBox::indicator:checked {{
        background: {c['accent']};
        border-color: {c['accent']};
        image: url("{checkmark}");
    }}
    QCheckBox::indicator:hover, QCheckBox::indicator:focus {{
        border-color: {c['accent_hover']};
    }}
    QCheckBox::indicator:disabled {{
        border-color: {c['border']};
    }}
    QCheckBox::indicator:checked:disabled {{
        background: {c['flag_border']};
    }}
    QSlider::groove:horizontal {{
        height: 5px;
        background: {c['surface_raised']};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {c['accent']};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        width: 14px;
        margin: -5px 0;
        border-radius: 7px;
        background: {c['accent']};
    }}
    QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{
        background: {c['accent_hover']};
    }}
    QScrollBar:vertical {{
        background: {c['surface']};
        width: 10px;
    }}
    QScrollBar::handle:vertical {{
        background: {c['flag_border']};
        margin: 2px;
        min-height: 24px;
        border-radius: 3px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {c['tick']};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
    }}
    QToolTip {{
        color: {c['text']};
        background: {c['surface_raised']};
        border: 1px solid {c['flag_border']};
        padding: 4px;
    }}
    QMenu {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        padding: 4px;
    }}
    QMenu::item {{
        padding: 5px 18px 5px 10px;
    }}
    QMenu::item:selected {{
        background: {c['hover']};
    }}
    QMenu::item:disabled {{
        color: {c['muted_text']};
    }}
    QTreeWidget {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        selection-background-color: {c['toggle']};
        selection-color: {c['text']};
    }}
    QMenuBar, QToolBar {{
        background: {c['surface']};
        border: none;
        spacing: 5px;
    }}
    QMenuBar::item:selected, QToolBar QToolButton:hover {{
        background: {c['hover']};
    }}
    QToolBar QToolButton {{
        padding: 5px 8px;
        border-radius: 5px;
    }}
    QToolBar QToolButton:checked {{
        background: {c['toggle']};
    }}
    QAbstractScrollArea#editorCanvas {{
        background: {c['editor_canvas']};
        border: 1px solid {c['border']};
        border-radius: 8px;
    }}
    QAbstractScrollArea#editorCanvas QScrollBar:vertical {{
        background: {c['editor_canvas']};
    }}
    QAbstractScrollArea#editorCanvas QScrollBar:horizontal {{
        background: {c['editor_canvas']};
    }}
    QAbstractScrollArea#editorCanvas::corner {{
        background: {c['editor_canvas']};
    }}
    QScrollBar:horizontal {{
        background: {c['surface']};
        height: 10px;
    }}
    QScrollBar::handle:horizontal {{
        background: {c['flag_border']};
        margin: 2px;
        min-width: 24px;
        border-radius: 3px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {c['tick']};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0;
    }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: none;
    }}
    QPushButton::menu-indicator {{
        image: none;
        width: 0;
    }}
    QSpinBox, QDoubleSpinBox, QFontComboBox {{
        background: {c['surface_raised']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        padding: 5px 8px;
    }}
    QSpinBox:focus, QDoubleSpinBox:focus, QFontComboBox:focus {{
        border-color: {c['accent']};
    }}
    QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
        width: 0;
        border: none;
    }}
    QFontComboBox {{
        padding-right: 28px;
    }}
    QFontComboBox::drop-down {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 26px;
        border: none;
        background: transparent;
    }}
    QFontComboBox::down-arrow {{
        image: none;
    }}
    QFontComboBox QAbstractItemView {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        selection-background-color: {c['accent']};
        selection-color: {c['accent_ink']};
    }}
    QDialog, QMessageBox, QInputDialog {{
        background: {c['window']};
    }}
    QPlainTextEdit, QTextEdit {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        selection-background-color: {c['toggle']};
    }}
    QDialog QPushButton:checked {{
        background: {c['accent']};
        color: {c['accent_ink']};
        border-color: {c['accent']};
    }}
    QTabWidget#compressionTabs::pane {{
        border: 0;
        top: 5px;
    }}
    QTabWidget#compressionTabs QTabBar::tab {{
        background: {c['surface_raised']};
        padding: 7px 22px;
        margin-right: 5px;
        border-radius: 7px;
    }}
    QTabWidget#compressionTabs QTabBar::tab:selected {{
        background: {c['accent']};
        color: {c['accent_ink']};
    }}
    """
