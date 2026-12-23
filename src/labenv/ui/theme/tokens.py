"""Design tokens for Light and Dark themes (high-DPI friendly, zero Emoji)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThemeTokens:
    name: str
    is_dark: bool
    bg_canvas: str
    bg_sidebar: str
    bg_surface: str
    bg_elevated: str
    bg_input: str
    bg_terminal: str
    border_subtle: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    text_terminal: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str


LIGHT_TOKENS = ThemeTokens(
    name="light",
    is_dark=False,
    bg_canvas="#F8FAFC",
    bg_sidebar="#F1F5F9",
    bg_surface="#FFFFFF",
    bg_elevated="#F8FAFC",
    bg_input="#FFFFFF",
    bg_terminal="#0F172A",
    border_subtle="#E2E8F0",
    border_strong="#CBD5E1",
    text_primary="#0F172A",
    text_secondary="#334155",
    text_muted="#64748B",
    text_terminal="#E2E8F0",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_soft="#EFF6FF",
    accent_text="#FFFFFF",
    success="#059669",
    success_soft="#ECFDF5",
    warning="#D97706",
    warning_soft="#FFFBEB",
    danger="#DC2626",
    danger_soft="#FEF2F2",
)

DARK_TOKENS = ThemeTokens(
    name="dark",
    is_dark=True,
    bg_canvas="#0B1120",
    bg_sidebar="#111827",
    bg_surface="#1E293B",
    bg_elevated="#263348",
    bg_input="#0F172A",
    bg_terminal="#020617",
    border_subtle="#334155",
    border_strong="#475569",
    text_primary="#F8FAFC",
    text_secondary="#CBD5E1",
    text_muted="#94A3B8",
    text_terminal="#E2E8F0",
    accent="#3B82F6",
    accent_hover="#60A5FA",
    accent_soft="#1E3A5F",
    accent_text="#FFFFFF",
    success="#10B981",
    success_soft="#064E3B",
    warning="#F59E0B",
    warning_soft="#451A03",
    danger="#EF4444",
    danger_soft="#450A0A",
)
