"""Dual-theme (dark & light) palette tokens and QSS stylesheet generator."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThemePalette:
    name: str
    canvas: str
    surface: str
    surface_alt: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_text: str
    success: str
    warning: str
    error: str
    row_hover: str


DARK_PALETTE = ThemePalette(
    name="dark",
    canvas="#121417",
    surface="#1B1F24",
    surface_alt="#232830",
    border="#2A3038",
    text="#F1F5F9",
    muted="#94A3B8",
    accent="#3B82F6",
    accent_hover="#2563EB",
    accent_text="#FFFFFF",
    success="#22C55E",
    warning="#F59E0B",
    error="#EF4444",
    row_hover="#262C36",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    canvas="#F8FAFC",
    surface="#FFFFFF",
    surface_alt="#F1F5F9",
    border="#E2E8F0",
    text="#0F172A",
    muted="#64748B",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_text="#FFFFFF",
    success="#16A34A",
    warning="#D97706",
    error="#DC2626",
    row_hover="#EFF6FF",
)


def get_palette(theme_name: str) -> ThemePalette:
    return LIGHT_PALETTE if theme_name == "light" else DARK_PALETTE


def build_stylesheet(theme_name: str) -> str:
    p = get_palette(theme_name)
    return f"""
    QMainWindow, QWidget#RootCanvas {{
        background-color: {p.canvas};
        color: {p.text};
        font-family: "Plus Jakarta Sans", "Segoe UI", "Ubuntu", "Noto Sans", sans-serif;
        font-size: 13px;
    }}

    QFrame#TopBar {{
        background-color: {p.surface};
        border-bottom: 1px solid {p.border};
    }}

    QFrame#Card, QGroupBox {{
        background-color: {p.surface};
        border: 1px solid {p.border};
        border-radius: 8px;
    }}

    QFrame#ToastBanner {{
        background-color: {p.surface_alt};
        border: 1px solid {p.border};
        border-radius: 6px;
    }}

    QLabel {{
        color: {p.text};
        background: transparent;
    }}

    QLabel#BrandTitle {{
        font-size: 15px;
        font-weight: 700;
        color: {p.text};
    }}

    QLabel#SectionTitle {{
        font-size: 16px;
        font-weight: 700;
        color: {p.text};
    }}

    QLabel#MutedText {{
        color: {p.muted};
        font-size: 12px;
    }}

    QLabel#MetricValue, QLabel[mono="true"] {{
        font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
        font-size: 20px;
        font-weight: 700;
        color: {p.text};
    }}

    QPushButton {{
        background-color: {p.surface_alt};
        color: {p.text};
        border: 1px solid {p.border};
        border-radius: 6px;
        padding: 7px 14px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background-color: {p.row_hover};
        border-color: {p.accent};
    }}
    QPushButton:disabled {{
        color: {p.muted};
        opacity: 0.6;
    }}

    QPushButton#PrimaryBtn {{
        background-color: {p.accent};
        color: {p.accent_text};
        border: 1px solid {p.accent};
    }}
    QPushButton#PrimaryBtn:hover {{
        background-color: {p.accent_hover};
        border-color: {p.accent_hover};
    }}

    QPushButton#DangerBtn {{
        background-color: transparent;
        color: {p.error};
        border: 1px solid {p.error};
    }}
    QPushButton#DangerBtn:hover {{
        background-color: {p.error};
        color: #FFFFFF;
    }}

    QPushButton#NavTab {{
        background-color: transparent;
        color: {p.muted};
        border: none;
        border-bottom: 2px solid transparent;
        border-radius: 0px;
        padding: 10px 12px;
        font-weight: 600;
    }}
    QPushButton#NavTab:hover {{
        color: {p.text};
        background-color: transparent;
    }}
    QPushButton#NavTab[active="true"] {{
        color: {p.accent};
        border-bottom: 2px solid {p.accent};
    }}

    QPushButton#SegmentBtn {{
        background-color: {p.surface};
        color: {p.muted};
        border: 1px solid {p.border};
        border-radius: 6px;
        padding: 5px 12px;
        font-size: 12px;
        font-weight: 600;
    }}
    QPushButton#SegmentBtn[active="true"] {{
        background-color: {p.accent};
        color: {p.accent_text};
        border-color: {p.accent};
    }}

    QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
        background-color: {p.surface};
        color: {p.text};
        border: 1px solid {p.border};
        border-radius: 6px;
        padding: 6px 10px;
        selection-background-color: {p.accent};
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
        border-color: {p.accent};
    }}

    QPlainTextEdit#CodeView {{
        font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
        font-size: 12px;
        background-color: {p.surface_alt};
    }}

    QTreeWidget, QTableWidget {{
        background-color: {p.surface};
        alternate-background-color: {p.surface_alt};
        color: {p.text};
        border: 1px solid {p.border};
        border-radius: 8px;
        gridline-color: {p.border};
        outline: 0;
    }}
    QTreeWidget::item, QTableWidget::item {{
        padding: 6px 8px;
        border-bottom: 1px solid {p.border};
    }}
    QTreeWidget::item:hover, QTableWidget::item:hover {{
        background-color: {p.row_hover};
    }}
    QTreeWidget::item:selected, QTableWidget::item:selected {{
        background-color: {p.row_hover};
        color: {p.text};
    }}
    QHeaderView::section {{
        background-color: {p.surface_alt};
        color: {p.muted};
        padding: 8px 10px;
        border: none;
        border-right: 1px solid {p.border};
        border-bottom: 1px solid {p.border};
        font-size: 12px;
        font-weight: 700;
        text-align: left;
    }}
    QHeaderView::section:hover {{
        color: {p.text};
        background-color: {p.row_hover};
    }}

    QTabWidget::pane {{
        border: 1px solid {p.border};
        border-radius: 8px;
        background-color: {p.surface};
        padding: 8px;
    }}
    QTabBar::tab {{
        background-color: {p.surface_alt};
        color: {p.muted};
        border: 1px solid {p.border};
        padding: 7px 14px;
        margin-right: 4px;
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
        font-weight: 600;
        min-width: 72px;
    }}
    QTabBar::tab:selected {{
        background-color: {p.surface};
        color: {p.accent};
    }}

    QCheckBox {{
        color: {p.text};
        spacing: 8px;
    }}

    QProgressBar {{
        border: 1px solid {p.border};
        border-radius: 4px;
        background-color: {p.surface_alt};
        text-align: center;
        height: 8px;
    }}
    QProgressBar::chunk {{
        background-color: {p.accent};
        border-radius: 3px;
    }}

    QScrollArea {{
        border: none;
        background: transparent;
    }}
    """
