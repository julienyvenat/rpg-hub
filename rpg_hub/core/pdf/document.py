"""Common base of the hub's PDF exports (campaign journal): fonts, theme, page frame, text blocks.

Adapted from rpg-characters `core/pdf/document.py` (exports PDF, lot 0): same library (fpdf2, LGPL-3.0), same themes and
fonts, so the journal looks like the sheet. A document is built in memory and returned as bytes: nothing is written on
the server (PDF security rule).
"""
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from fontTools.ttLib import TTFont
from fpdf import FPDF

from .style import TITLE_FONTS, UniverseStyle

FONTS = Path(__file__).parent / 'fonts'
INKS = ('normal', 'light')


@dataclass(frozen=True)
class Theme:
    """Colours of one ink. `page` None leaves the paper white: the light ink paints no dark area (PDF-7)."""
    ink: str
    page: str | None
    surface: str
    text: str
    muted: str
    line: str
    accent: str
    accent_text: str
    title_font: str


def mix(colour, other, share):
    a, b = rgb(colour), rgb(other)
    return '#' + ''.join(f'{round(x + (y - x) * share):02x}' for x, y in zip(a, b))


def rgb(colour):
    return tuple(int(colour[index:index + 2], 16) for index in (1, 3, 5))


def theme(style: UniverseStyle, ink: str) -> Theme:
    if ink == 'normal':  # DA-1 anthracite, as on screen
        return Theme('normal', '#16161a', '#1f1f25', '#ecebf1', '#a3a2ad', '#3a3944', style.accent, style.accent,
                     style.title_font)
    if ink == 'light':  # white paper, dark text; the accent darkens for text so it stays readable
        return Theme('light', None, '#f7f4ec', '#1b1b1f', '#5a5862', '#cfc8b6', style.accent,
                     mix(style.accent, '#000000', 0.45), style.title_font)
    raise ValueError('Unknown ink')


@cache
def _supported():
    """Characters every bundled font draws; anything else prints as « ? » rather than vanishing."""
    maps = [set(TTFont(path).getBestCmap()) for path in sorted(FONTS.glob('*.ttf'))]
    return frozenset(set.intersection(*maps)) | {ord('\n')}


def clean(text):
    supported = _supported()
    return ''.join(char if ord(char) in supported else '?' for char in str(text))


class PdfDocument(FPDF):
    """Page with the charter frame; families `title`, `story` (Spectral) and `ui` (Geist). `stamp`, when set, is
    printed at the top of every page (« MJ seul », PDF-5)."""

    def __init__(self, theme: Theme, *, title: str, lang: str, footer: str = '', stamp: str = '', format=(148, 210)):  # A5, in mm
        super().__init__(orientation='portrait', unit='mm', format=format)
        self.theme, self.footer_text, self.stamp = theme, footer, stamp
        self.add_font('title', '', FONTS / TITLE_FONTS[theme.title_font])
        self.add_font('story', '', FONTS / 'spectral-400.ttf')
        self.add_font('story', 'I', FONTS / 'spectral-400-italic.ttf')
        self.add_font('ui', '', FONTS / 'geist-400.ttf')
        self.add_font('ui', 'B', FONTS / 'geist-600.ttf')
        self.set_margins(14, 16, 14)
        self.set_auto_page_break(True, margin=16)
        self.set_title(clean(title))
        self.set_lang(lang)
        self.set_creator('JDR 4.0 - rpg-hub')
        self.set_line_width(0.3)

    # Colours
    def fill(self, colour):
        self.set_fill_color(*rgb(colour))

    def draw(self, colour):
        self.set_draw_color(*rgb(colour))

    def ink(self, colour):
        self.set_text_color(*rgb(colour))

    def font(self, family, size, style=''):
        self.set_font(family, style, size)

    # Page frame
    def header(self):
        if self.theme.page:
            self.fill(self.theme.page)
            self.rect(0, 0, self.w, self.h, style='F')
        if self.stamp:
            x, y = self.get_x(), self.get_y()
            self.set_xy(self.l_margin, 6)
            self.font('ui', 7, 'B')
            self.ink(self.theme.accent_text)
            self.cell(self.epw, 4, clean(self.stamp).upper(), align='R')
            self.set_xy(x, y)

    def footer(self):
        self.set_y(-11)
        self.font('ui', 7)
        self.ink(self.theme.muted)
        self.cell(self.epw - 12, 5, clean(self.footer_text))
        self.cell(12, 5, str(self.page_no()), align='R')

    # Blocks
    def heading(self, text, *, size=11, space=3, keep=24):
        """Section title in the universe's title font, underlined with the accent; kept with `keep` mm of content."""
        if self.will_page_break(keep):
            self.add_page()
        self.ln(space)
        self.font('title', size)
        self.ink(self.theme.accent_text)
        self.multi_cell(0, size * 0.55, clean(text), align='L', new_x='LMARGIN', new_y='NEXT')
        self.draw(self.theme.accent)
        self.line(self.l_margin, self.get_y(), self.l_margin + self.epw, self.get_y())
        self.ln(1.5)

    def paragraph(self, text, *, story=False, italic=False, size=9.5, colour=None, align='L'):
        self.font('story' if story or italic else 'ui', size + (1 if story or italic else 0), 'I' if italic else '')
        self.ink(colour or self.theme.text)
        self.multi_cell(0, size * 0.5, clean(text), align=align, new_x='LMARGIN', new_y='NEXT')

    def pdf_bytes(self):
        return bytes(self.output())
