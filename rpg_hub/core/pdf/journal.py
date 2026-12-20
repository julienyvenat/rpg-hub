"""Campaign journal as a small illustrated book (CDC Exports PDF, lot 2: PDF-2, PDF-5, PDF-6, PDF-7, PDF-10).

A5 pages: a cover, the introduction, one chapter per played session (linking text, summary, illustrations), then the
NPCs met and the places. The book only prints what it is given: choosing the content of a version (players or GM) is
done before, in `core/journal_exports.py`. The GM version carries « MJ seul » / « GM only » on every page.
"""
import io
from dataclasses import dataclass, field
from datetime import datetime

from .document import PdfDocument, clean, theme
from .style import universe_style

TEXT = {
    'fr': {'journal': 'Journal de campagne', 'players': 'Version joueurs', 'gm': 'Version complète',
           'stamp': 'MJ seul', 'intro': 'Prologue', 'chapter': 'Chapitre {n}', 'npcs': 'Personnages rencontrés',
           'places': 'Lieux', 'empty': 'Le premier chapitre reste à écrire.', 'footer': '{name} - journal de campagne'},
    'en': {'journal': 'Campaign journal', 'players': 'Players version', 'gm': 'Full version',
           'stamp': 'GM only', 'intro': 'Prologue', 'chapter': 'Chapter {n}', 'npcs': 'Characters met',
           'places': 'Places', 'empty': 'The first chapter is yet to be written.', 'footer': '{name} - campaign journal'},
}
MONTHS = {'fr': ('janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre',
                 'novembre', 'décembre'),
          'en': ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
                 'November', 'December')}


@dataclass(frozen=True)
class Picture:
    """An illustration already converted to JPEG, with its pixel size (for the page layout)."""
    data: bytes
    width: int
    height: int


@dataclass
class Chapter:
    title: str
    date: datetime
    text: str | None = None
    bridge: str | None = None
    pictures: list[Picture] = field(default_factory=list)


@dataclass
class Book:
    campaign: str
    version: str  # players | gm
    lang: str  # fr | en
    universe_ref: str | None = None
    intro: str | None = None
    chapters: list[Chapter] = field(default_factory=list)
    npcs: list[tuple[str, str]] = field(default_factory=list)
    places: list[tuple[str, str]] = field(default_factory=list)
    cover: Picture | None = None


def long_date(value, lang):
    month = MONTHS[lang][value.month - 1]
    return f'{value.day} {month} {value.year}' if lang == 'fr' else f'{month} {value.day}, {value.year}'


def _picture(pdf, picture, *, max_h):
    width = pdf.epw
    height = width * picture.height / picture.width
    if height > max_h:
        height, width = max_h, max_h * picture.width / picture.height
    if pdf.will_page_break(height + 3):
        pdf.add_page()
    pdf.image(io.BytesIO(picture.data), x=pdf.l_margin + (pdf.epw - width) / 2, y=pdf.get_y(), w=width, h=height)
    pdf.set_y(pdf.get_y() + height + 3)


def _entries(pdf, title, rows):
    if not rows:
        return
    pdf.heading(title, size=13, space=6)
    for name, text in rows:
        if pdf.will_page_break(14):
            pdf.add_page()
        pdf.font('ui', 9.5, 'B')
        pdf.ink(pdf.theme.accent_text)
        pdf.multi_cell(0, 5, clean(name), new_x='LMARGIN', new_y='NEXT')
        if text:
            pdf.paragraph(text, story=True, size=9)
        pdf.ln(2)


def render(book: Book, ink: str = 'normal') -> bytes:
    words = TEXT[book.lang]
    gm = book.version == 'gm'
    pdf = PdfDocument(theme(universe_style(book.universe_ref), ink), title=f"{book.campaign} - {words['journal']}",
                      lang=book.lang, footer=words['footer'].format(name=book.campaign),
                      stamp=words['stamp'] if gm else '')
    # Cover
    pdf.add_page()
    pdf.ln(18)
    pdf.font('ui', 8, 'B')
    pdf.ink(pdf.theme.muted)
    pdf.cell(0, 5, clean(words['journal']).upper(), align='C', new_x='LMARGIN', new_y='NEXT')
    pdf.ln(3)
    pdf.font('title', 22)
    pdf.ink(pdf.theme.accent_text)
    pdf.multi_cell(0, 11, clean(book.campaign), align='C', new_x='LMARGIN', new_y='NEXT')
    pdf.ln(2)
    pdf.font('story', 11, 'I')
    pdf.ink(pdf.theme.text)
    pdf.cell(0, 6, clean(words['gm' if gm else 'players']), align='C', new_x='LMARGIN', new_y='NEXT')
    if book.chapters:
        first, last = book.chapters[0].date, book.chapters[-1].date
        span = long_date(first, book.lang) + ('' if first.date() == last.date() else ' - ' + long_date(last, book.lang))
        pdf.font('ui', 8)
        pdf.ink(pdf.theme.muted)
        pdf.cell(0, 5, clean(span), align='C', new_x='LMARGIN', new_y='NEXT')
    pdf.ln(8)
    if book.cover is not None:
        _picture(pdf, book.cover, max_h=pdf.h - pdf.get_y() - 24)
    # Prologue
    if book.intro:
        pdf.add_page()
        pdf.heading(words['intro'], size=14, space=10)
        pdf.paragraph(book.intro, italic=True, size=10)
    if not book.chapters:
        pdf.add_page()
        pdf.paragraph(words['empty'], story=True)
    for number, chapter in enumerate(book.chapters, start=1):
        pdf.add_page()
        pdf.font('ui', 7.5, 'B')
        pdf.ink(pdf.theme.muted)
        pdf.cell(0, 5, clean(words['chapter'].format(n=number)).upper(), new_x='LMARGIN', new_y='NEXT')
        pdf.heading(chapter.title, size=14, space=1)
        pdf.font('ui', 7.5)
        pdf.ink(pdf.theme.muted)
        pdf.cell(0, 4, clean(long_date(chapter.date, book.lang)), new_x='LMARGIN', new_y='NEXT')
        pdf.ln(3)
        if chapter.bridge:
            pdf.paragraph(chapter.bridge, italic=True, size=9.5, colour=pdf.theme.accent_text)
            pdf.ln(2)
        if chapter.text:
            pdf.paragraph(chapter.text, story=True, size=10)
            pdf.ln(3)
        for picture in chapter.pictures:
            _picture(pdf, picture, max_h=110)
    if book.npcs or book.places:
        pdf.add_page()
        _entries(pdf, words['npcs'], book.npcs)
        _entries(pdf, words['places'], book.places)
    return pdf.pdf_bytes()
