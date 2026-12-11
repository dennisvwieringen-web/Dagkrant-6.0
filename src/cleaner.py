"""
cleaner.py - HTML-opschoonmodule voor nieuwsbrieven.

Verwijdert technische rommel (MSO-conditionals, scripts, tracking pixels),
footer-vervuiling (unsubscribe-secties, adresblokken), navigatie-rommel,
placeholder-tekst, en normaliseert de HTML voor schone PDF-rendering.
"""

import logging
import re
from difflib import SequenceMatcher

from bs4 import BeautifulSoup, Comment

logger = logging.getLogger(__name__)

# --- KILL-LISTS ---

# Patronen voor footer-detectie (case-insensitive)
_FOOTER_MARKERS = [
    r"uitschrijven",
    r"afmelden",
    r"unsubscribe",
    r"opt[\s-]?out",
    r"manage\s+(your\s+)?preferences",
    r"email\s+preferences",
    r"e-?mailvoorkeuren",
    r"wijzig\s+je\s+",
    r"update\s+(your\s+)?preferences",
    r"sent\s+(by|to)\s+",
    r"verzonden\s+(door|naar)",
    r"you\s+received\s+this",
    r"je\s+ontvangt\s+dit",
    r"mailing\s+address",
    r"no\s+longer\s+wish\s+to\s+receive",
    r"this\s+email\s+was\s+sent\s+to",
    r"add\s+us\s+to\s+your\s+address\s+book",
    r"forward\s+this\s+email",
    r"powered\s+by\s+(mailchimp|substack|convertkit|beehiiv|revue)",
    r"©\s*\d{4}",
    r"all\s+rights\s+reserved",
    r"alle\s+rechten\s+voorbehouden",
    r"privacy\s+policy",
    r"privacybeleid",
    r"terms\s+of\s+(service|use)",
    # Fysieke adressen
    r"suite\s+\d+",
    r"\d+\s+\w+\s+(drive|dr|street|st|avenue|ave|boulevard|blvd|road|rd)\b",
    # Generieke "powered by" en "sent by"
    r"powered\s+by\b",
    r"sent\s+by\b",
    # Spam-diensten
    r"\bicegram\b",
]

_FOOTER_PATTERN = re.compile("|".join(_FOOTER_MARKERS), re.IGNORECASE)

# Keyword kill-list: verwijder elementen die deze tekst bevatten
_KILLLIST_EXACT = [
    # Browser-view / app prompts
    r"bekijk\s+(in|deze\s+e-?mail\s+in)\s+(je\s+|uw\s+)?browser",
    r"view\s+(in|this\s+email\s+in)\s+(your\s+)?browser",
    r"lees\s+in\s+de\s+app",
    r"read\s+in\s+(the\s+)?app",
    r"open\s+in\s+(the\s+)?app",
    r"bekijk\s+de\s+webversie",
    r"view\s+online",
    # Social / share prompts
    r"^share$",
    r"^restack$",
    r"^liken$",
    r"^like$",
    # Subscription / action buttons
    r"^start\s+writing$",
    r"^subscribe$",
    r"^abonneren$",
    r"^download\s+de\s+app$",
    r"^download\s+the\s+app$",
    r"^get\s+the\s+app$",
    # Readwise / app-specific
    r"klik\s+hier\s+om\s+over\s+te\s+schakelen",
    r"switch\s+to\s+the\s+.*?web\s*app",
    r"update\(?s?\)?\s+in\s+deze\s+e-?mail",
    # Placeholder / spam content
    r"welkom\s+bij\s+onze\s+website",
    r"onze\s+diensten:\s+webontwikkeling",
    r"webontwikkeling",
    r"web\s*design",
    r"zoekmachine\s*optimalisatie",
    r"seo\s+diensten",
    # Extra banned phrases
    r"bekijk\s+deze\s+e-?mail\s+in\s+uw\s+browser",
    r"bekijk\s+deze\s+email\s+in\s+uw\s+browser",
    r"can.?t\s+see\s+this\s+email",
    r"trouble\s+viewing",
    r"email\s+not\s+displaying",
    r"view\s+this\s+email",
    r"images\s+not\s+showing",
    r"afbeeldingen\s+worden\s+niet\s+getoond",
    r"click\s+here\s+to\s+view",
    r"klik\s+hier\s+om\s+te\s+bekijken",
    # Website-template patronen (gegenereerde placeholder-pagina's)
    r"welkom\s+op\s+onze\s+website",
    r"neem\s+contact\s+met\s+ons\s+op\s+via\s+ons\s+e-?mailadres",
    r"onze\s+missie.*wij\s+streven",
    r"voorbeeldbedrijf\.\s*alle\s+rechten",
    # --- TASK 4: Aanvullende boilerplate & UI kill-list ---
    # Readwise' knoppenrij (Favorite / Discard / Tag or Share) wordt gericht op
    # class verwijderd in clean_html(): een tekstpatroon raakte het hele
    # (korte) citaatblok eromheen.
    r"favorite\s*/\s*discard\s*/\s*tag\s+or\s+share",
    r"prefer\s+a\s+new\s+look\s+for\s+this\s+email",
    r"upgrade\s+to\s+the\s+new\s+experience",
    r"liever\s+een\s+nieuwe\s+uitstraling",
    r"op\s+(de|die)\s+blog\s+of\s+reader\s+lezen",
    r"lees\s+verder",
    r"read\s+full\s+story",
    r"^reactie$",
    r"deze\s+e-?mail\s+doorgestuurd\??\s+abonneer",
    r"forwarded\s+this\s+email\??\s+subscribe",
    r"change\s+your\s+email\s+preferences\s*\|?\s*unsubscribe",
    r"voor\s+alle\s+plus-abonnees",
    r"^webversie$",
    r"^advertentie\s*2?$",
    r"listen\s+now",
    r"preview\s+0:00",
    r"upgrade\s+to\s+paid",
    r"claim\s+my\s+free\s+post",
    r"nrc>",
    # Afbeeldingscaptions met website/reactie-links (Cal Newport-stijl)
    r"om\s+de\s+website\s+te\s+(lezen|bezoeken)",
    r"om\s+een\s+reactie\s+achter\s+te\s+laten",
    r"lees\s+online\b",
    # Podcast / audio player prompts
    r"luister\s+op\s+(youtube|spotify|apple\s+podcasts?)",
    r"listen\s+on\s+(youtube|spotify|apple\s+podcasts?)",
    r"bekijk\s+op\s+(youtube|spotify)",
    r"watch\s+on\s+(youtube|spotify)",
    r"available\s+on\s+(spotify|apple\s+podcasts?|youtube)",
    # Podcast scrubber / tijdstempel (0:00 1:08:27 — audiospeler-indicator)
    r"^0:00\s+\d+:\d{2}:\d{2}",
    # --- Weekkrant 2 okt 2026: mailvoet/webknoppen die op papier niets doen ---
    # AI Report (beehiiv)
    r"^online\s+lezen$",
    r"^read\s+online$",
    r"jouw\s+bedrijf\s+in\s+ai\s+report",
    r"bereik\s+ruim\s+[\d.]+\s+nieuwsbriefabonnees",
    r"zit\s+je\s+ergens\s+mee\s+of\s+wil\s+je\s+meer\s+weten",
    # Cal Newport (ConvertKit)
    r"to\s+read\s+or\s+comment\s+on\s+the\s+site",
    r"if\s+someone\s+forwarded\s+this\s+email\s+to\s+you",
    r"to\s+learn\s+more\s+about\s+my\s+work",
    # Google Workspace Updates
    r"we.?ve\s+recently\s+changed\s+how\s+we\s+send\s+these\s+emails",
    # WilfredRubens.com: vaste verwijzing onder elk AI-artikel
    r"^mijn\s+bronnen\s+over\s+\(generatieve\)",
    r"^deze\s+pagina\s+bevat\s+al\s+mijn\s+bijdragen",
    # Substack-posts via RSS: knoppen onder (voorvertoningen van) posts
    r"^read\s+more$",
    r"^subscribe\s+now$",
    r"^share\s+this\s+post$",
    r"^leave\s+a\s+comment$",
    # Lenny's podcastposts: vaste productie-/sponsorregel
    r"production\s+and\s+marketing\s+by",
    r"for\s+inquiries\s+about\s+sponsoring",
    # Weekkrant 41 (okt 2026): resten die in de print bleven staan
    r"^dit\s+artikel\s+liken$",                                    # Ernst-Jan Pfauth like-knop
    r"vond\s+je\s+(het|dit)\s+een\s+waardevolle\s+editie",          # Pfauth slotoproep
    r"^kopieer\s+de\s+prompt\s+en\s+pas\s+(het|hem|deze)\s+aan\.?$",  # AI Report knop
    r"^klik\s+hier\s+om\s+naar\s+zoom\s+te\s+gaan\.?$",             # AI Report livestream-link
    # Weekkrant 48 (nov 2026)
    r"^vond\s+je\s+dit\s+een\s+goed\s+artikel\?\s+laat\s+het\s+.{1,60}\s+weten:?$",  # Lettership
    r"^deze\s+brief\s+liken$",
]

# Substack-extra's die op papier niets doen. Knoppen ("Subscribe now",
# "Abonneer nu", "Krijg 25% korting", "Share") en oproepen onder de post
# ("Vind je deze nieuwsbrief waardevol? Deel hem…") hebben vaste classes —
# daarop filteren werkt in elke taal, een tekstpatroon niet.
_SUBSTACK_EXTRA_SELECTOR = (
    ".button-wrapper, .subscription-widget-wrap, .subscription-widget-wrap-editor, "
    ".subscription-widget, .show-subscribe, .cta-caption, button, "
    # Webpagina-chroom bij opgehaalde Substack-posts (Lenny, week 42): de zijbalk
    # met 'Recent Episodes' gaf 7 pagina's met elk één podcastplaatje.
    "[aria-label='Sidebar content'], [aria-label='Recent episodes'], "
    "[aria-label^='Post preview for'], [aria-label='Paywall'], "
    "[aria-label='Listen on'], [aria-label='Appears in episode'], "
    # Week 48: oproep onder de post ("You're currently a free subscriber… upgrade",
    # "X is free today… pledging a future subscription"), de betaalmuur met
    # vinkjeslijst ("Subscriber-only posts and full archive", Lenny's "Product
    # Pass") en de Instagram-embedbalk ("651 likes / View on Instagram").
    ".post-cta, .cta-box, .paywall, .subscription-benefits, "
    ".instagram-top-bar, .instagram-likes, .instagram-bottom-bar, .instagram-footer, "
    # Lettership-likeknop ("Deze brief liken") met duimpje
    "a[href*='/liked/'], img[src*='like-thumb']"
)

# Substack-betaalmuur in de mail: de post is maar een voorvertoning.
_PAYWALL_SELECTOR = ".paywall, [aria-label='Paywall'], .paywall-cta"

# Kop van een linklijst naar eerdere posts (Ian Leslie: "Catch-up service:").
_CATCHUP_HEADING_RE = re.compile(
    r"^\s*(catch[\s-]?up\s+service|inhaaldienst|in\s+case\s+you\s+missed\s+it|icymi"
    r"|recent\s+posts|previously\s+on\s+the\s+\w+)\s*:?\s*$",
    re.IGNORECASE,
)

# Wervingsalinea's voor een betaald abonnement (Ian Leslie, Molly G).
_PAID_PROMO_RE = re.compile(
    r"for\s+paid\s+subscribers\s+only"
    r"|exclusive(ly)?\s+for\s+paid\s+subscribers"
    r"|relies\s+entirely\s+on\s+paid\s+subscriptions"
    r"|rattle\s+bag\s+of\s+goodies"
    r"|discount\s+on\s+(paid\s+)?annual\s+subscriptions"
    r"|subscribe\s+to\s+[\w' ]{1,40}\s+to\s+(get|receive)\s+new\s+posts"
    r"|get\s+\d+%\s+off\s+for\s+\d+\s+year"
    r"|finding\s+this\s+newsletter\s+valuable,?\s+share\s+it"
    # Paywall van een RSS-voorvertoning (Lenny, week 42)
    r"|this\s+post\s+is\s+for\s+paid\s+subscribers"
    r"|already\s+a\s+paid\s+subscriber\??\s*(sign\s+in)?"
    r"|keep\s+reading\s+with\s+a\s+\d+-day\s+free\s+trial"
    # Week 48: zelfde oproepen als losse tekst (zonder Substack-classes)
    r"|you.re\s+(currently\s+)?a\s+free\s+subscriber\s+to"
    r"|by\s+pledging\s+a\s+future\s+subscription"
    r"|^\s*pledge\s+your\s+support\s*$"
    r"|subscriber-only\s+posts\s+and\s+full\s+archive"
    # Week 50: The New Yorker-feed en POM-sponsorregel
    r"|to\s+support\s+journalism\s+like\s+this,?\s+consider\s+subscribing"
    r"|special\s+discount\s+for\s+our\s+community"
    r"|preferred\s+source\s+in\s+google"
    r"|^\s*continue\s+reading(\s+for\s+free)?\s*[.…→»]?\s*$"
    r"|(deze|this)\s+(aflevering|episode|nieuwsbrief|newsletter)\s+(wordt|is)\s+(mede\s+)?"
    r"(mogelijk\s+gemaakt|gesponsord|sponsored|brought\s+to\s+you|made\s+possible)\s+(door|by)"
    r"|(follow|subscribe)\b.{0,40}\bin\s+your\s+favou?rite\s+podcast\s+app"
    r"|want\s+more\s+(from|of)\s+[^?]{1,60}\?\s*subscribe"
    r"|neem\s+(eens\s+)?een\s+kijkje\s+in\s+onze\s+telegram",
    re.IGNORECASE,
)

# Teaser die naar de volledige tekst op de eigen site verwijst (New Yorker-feed).
_TEASER_END_RE = re.compile(
    r"continue\s+reading\s+for\s+free|keep\s+reading\s+with\s+a\s+\d+-day\s+free\s+trial",
    re.IGNORECASE,
)
_MAX_PROMO_CHARS = 1200

# Kop waarna de rest van de container alleen nog links naar oudere edities
# bevat ("Previous Posts:" van Google Workspace). Kop + volgende siblings weg.
_SECTION_KILL_PATTERN = re.compile(
    r"^(previous\s+posts|recent\s+posts|eerdere\s+berichten|more\s+from\s+the\s+blog)\s*:?$",
    re.IGNORECASE,
)

_KILLLIST_PATTERN = re.compile("|".join(_KILLLIST_EXACT), re.IGNORECASE)

# Button-teksten die verwijderd moeten worden
_BUTTON_KILL_TEXTS = {
    "download", "subscribe", "abonneren", "start writing",
    "get the app", "download the app", "download de app",
    "lees in de app", "read in the app", "open in app",
    "share", "restack", "like", "liken",
    "google play", "app store",
}


# Boilerplate-intro's van bekende nieuwsbrieven
_BOILERPLATE_INTROS = [
    re.compile(r"de\s+ai[-\s]wereld\s+ontwikkelt\s+zich\s+razendsnel", re.IGNORECASE),
    re.compile(r"tag,?\s+favorite,?\s+share,?\s+track\s+your\s+progress", re.IGNORECASE),
]


def clean_html(html_content: str) -> str:
    """
    Schoon HTML op voor PDF-rendering.

    Verwijdert:
    - MSO/Outlook conditionals
    - HTML-comments
    - <script> en <noscript> tags
    - Tracking pixels (1x1 afbeeldingen)
    - Kill-list elementen (browser-view, social, buttons, placeholders)
    - Footer/unsubscribe secties
    - Gebruikershandtekening en disclaimers
    - NRC drop-cap spans en promo-footer
    - Lege containers

    Args:
        html_content: Ruwe HTML van een nieuwsbrief.

    Returns:
        Opgeschoonde HTML.
    """
    if not html_content:
        return html_content

    # Stap 0: Verwijder hardnekkige spooktekst op string-niveau (vóór parsing)
    html_content = _remove_ghost_text_raw(html_content)

    # Stap 0b: Verwijder markdown code-block artefacten van AI-vertaling
    html_content = _remove_ai_artifacts_raw(html_content)

    # Stap 1: Verwijder MSO conditionals vóór BeautifulSoup parsing
    html_content = _remove_mso_conditionals(html_content)

    soup = BeautifulSoup(html_content, "html.parser")

    # Stap 2: Verwijder forwarding-headers en disclaimers
    _remove_forwarding_headers(soup)

    # Stap 2b: Verwijder gebruikershandtekening en institutionele disclaimers
    _remove_user_signature(soup)

    # Stap 3: Verwijder HTML-comments
    _remove_comments(soup)

    # Stap 4: Verwijder script tags + niet-renderbare media
    # iframe/audio/video/embed/object renderen niet in een print-PDF en
    # bevatten typisch podcast-players, social-embeds en reclame-widgets.
    #
    # <style>/<link> verwijderen we ook: nieuwsbrieven stylen hun inhoud vrijwel
    # volledig inline (voor e-mailclient-compatibiliteit), terwijl hun <style>-
    # blokken globale resets bevatten — o.a. `body { background: ... }` — die
    # anders over het HELE PDF-document lekken, inclusief de voorpagina
    # (geobserveerd: roze cover). Tekst verdwijnt hierdoor niet: visible-text
    # telling negeert <style> toch al.
    _remove_tags(soup, ["script", "noscript", "iframe", "audio", "video", "embed", "object", "style", "link"])

    # Stap 4b: Verwijder loshangende "html" artefacten
    _remove_html_artifact(soup)

    # Stap 5: Verwijder tracking pixels
    _remove_tracking_pixels(soup)

    # Stap 5b: Readwise-knoppenrij ("Favorite / Discard / Tag or Share →")
    for row in soup.select("table.highlight-action-row"):
        row.decompose()

    # Stap 5b: NRC-specifiek: verwijder drop-cap spans/tables en promo-footer
    _flatten_nrc_drop_caps(soup)
    _remove_nrc_promo_footer(soup)

    # Stap 6: Verwijder kill-list elementen (header-rommel, placeholders, buttons)
    _remove_killlisted_elements(soup)

    # Stap 6a: Verwijder "Previous Posts:"-achtige linklijsten
    _remove_killed_sections(soup)
    _remove_substack_extras(soup)

    # Stap 6b: Verwijder bekende boilerplate-intro's
    _remove_boilerplate_intros(soup)

    # Stap 7: Verwijder ADVERTENTIE-blokken
    _remove_advertisements(soup)
    _remove_promo_boxes(soup)

    # Stap 8: Verwijder footer-secties
    _remove_footers(soup)
    _remove_trailing_footer_text(soup)

    # Stap 8b: Linklijsten en tijdstempels van podcastposts, lege platformlabels
    _remove_link_sections(soup)

    # Stap 9: Verwijder lege containers
    _remove_empty_containers(soup)

    # Stap 10: Kopjes waar na alle opschoning niets meer achter staat
    _remove_trailing_headings(soup)

    return str(soup)


def minimal_clean(html_content: str) -> str:
    """
    Lichte opschoning als vangnet voor wanneer clean_html() te agressief is.

    Doet ALLEEN de veilige, niet-inhoudelijke verwijderingen:
    - AI-code-fences en MSO-conditionals (string-niveau)
    - <script>/<noscript>/<style>/<link> en niet-renderbare media
    - HTML-comments, geneste <html>-artefacten en tracking pixels

    Slaat de agressieve passes (kill-list, footers, advertenties, boilerplate,
    lege containers) BEWUST over — dat zijn de passes die soms een heel artikel
    wegvagen. Wordt gebruikt door main.py wanneer clean_html() de zichtbare tekst
    onder de drempel brengt terwijl het origineel wél inhoud had.
    """
    if not html_content:
        return html_content

    html_content = _remove_ai_artifacts_raw(html_content)
    html_content = _remove_mso_conditionals(html_content)

    soup = BeautifulSoup(html_content, "html.parser")
    _remove_comments(soup)
    _remove_tags(soup, ["script", "noscript", "iframe", "audio", "video",
                        "embed", "object", "style", "link"])
    _remove_html_artifact(soup)
    _remove_tracking_pixels(soup)

    return str(soup)


def deduplicate_title(html_content: str, subject: str) -> str:
    """
    Verwijder dubbele titels: als het subject van de e-mail sterk overeenkomt
    met de eerste h1/h2 in de body, verberg dan die h1/h2.

    Args:
        html_content: De opgeschoonde HTML-content.
        subject: Het e-mail onderwerp (dat wij als header boven het artikel tonen).

    Returns:
        HTML met de dubbele titel verborgen.
    """
    if not html_content or not subject:
        return html_content

    soup = BeautifulSoup(html_content, "html.parser")

    # Zoek de eerste h1 of h2 in de content
    for tag_name in ["h1", "h2"]:
        heading = soup.find(tag_name)
        if heading and heading.parent is not None:
            heading_text = heading.get_text(strip=True)
            if not heading_text:
                continue

            # Bereken overeenkomst
            similarity = SequenceMatcher(
                None,
                subject.lower().strip(),
                heading_text.lower().strip(),
            ).ratio()

            if similarity > 0.6:
                # Verberg de heading (display:none) i.p.v. verwijderen
                # zodat de structuur intact blijft
                heading["style"] = heading.get("style", "") + "; display: none !important;"
                logger.info(f"    Dubbele titel verborgen: '{heading_text[:50]}' ({similarity:.0%} match)")
                return str(soup)

    return html_content


# --- PRIVATE FUNCTIES ---

def strip_ai_artifacts(html: str) -> str:
    """Publieke wrapper voor _remove_ai_artifacts_raw (voor gebruik na vertaling)."""
    return _remove_ai_artifacts_raw(html)


def _remove_ai_artifacts_raw(html: str) -> str:
    """
    Verwijder markdown code-block artefacten die de AI-vertaler soms achterlaat.
    Bijv. loshangende "```html", "```", of de string "html" alleen op een regel.
    Handles ook geneste/dubbele code fences zoals "```html ```html" die ontstaan
    als de AI-vertaler code fences toevoegt aan al bestaande fenced content.
    """
    # Stap 1: Verwijder geneste/dubbele code fences (bijv. "```html ```html")
    html = re.sub(r"(`{3,}html\s*){2,}", "", html, flags=re.IGNORECASE)
    # Stap 2: Verwijder enkelvoudige ```html en ``` code fence markers
    html = re.sub(r"```+html\s*", "", html, flags=re.IGNORECASE)
    html = re.sub(r"```+\s*", "", html)
    # Stap 3: Verwijder een loshangende "html" tag die als tekst-node staat
    html = re.sub(r"^\s*html\s*$", "", html, flags=re.MULTILINE | re.IGNORECASE)
    return html


def _remove_ghost_text_raw(html: str) -> str:
    """
    Verwijder hardnekkige placeholder/spooktekst op string-niveau.
    Dit vangt gevallen die BeautifulSoup mist (bijv. tekst verborgen in
    diep geneste tabellen, inline styles, of ongewone encodering).
    Detecteert ook generieke website-templates (bijv. "Welkom op onze website!")
    die per ongeluk worden opgehaald in plaats van de nieuwsbrief-content.
    """
    _GHOST_REGEXES = [
        # Verwijder volledige HTML-elementen die de spooktekst bevatten
        re.compile(
            r"<[^>]*>[^<]*welkom\s+(bij|op)\s+onze\s+website[^<]*</[^>]+>",
            re.IGNORECASE | re.DOTALL,
        ),
        re.compile(
            r"<[^>]*>[^<]*onze\s+diensten\s*:?\s*webontwikkeling[^<]*</[^>]+>",
            re.IGNORECASE | re.DOTALL,
        ),
        re.compile(
            r"<[^>]*>[^<]*zoekmachine\s*optimalisatie[^<]*</[^>]+>",
            re.IGNORECASE | re.DOTALL,
        ),
        # Plain-text fallback: verwijder de zinnen zelf
        re.compile(r"welkom\s+(bij|op)\s+onze\s+website!?", re.IGNORECASE),
        re.compile(r"onze\s+diensten\s*:?\s*webontwikkeling", re.IGNORECASE),
        re.compile(r"neem\s+contact\s+met\s+ons\s+op", re.IGNORECASE),
        re.compile(r"©\s*\d{4}\s*\w+\s*\.\s*alle\s+rechten\s+voorbehouden", re.IGNORECASE),
    ]
    for pattern in _GHOST_REGEXES:
        html = pattern.sub("", html)
    return html


def is_website_template(html: str) -> bool:
    """
    Detecteer of de HTML-content een generieke website-template is
    (bijv. een webpagina die per ongeluk is opgehaald in plaats van een nieuwsbrief).

    Returns:
        True als de content op een generieke website-template lijkt.
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(separator=" ", strip=True).lower()

    # Combinatie van typische website-navigatie + placeholder-content
    _TEMPLATE_SIGNALS = [
        r"welkom\s+(bij|op)\s+onze\s+website",
        r"home\s*\|\s*over\s+ons\s*\|\s*diensten",
        r"neem\s+contact\s+met\s+ons\s+op.*e-?mailadres",
        r"onze\s+missie.*wij\s+streven",
        r"voorbeeldbedrijf\.\s*alle\s+rechten\s+voorbehouden",
    ]
    matches = sum(
        1 for p in _TEMPLATE_SIGNALS
        if re.search(p, text, re.IGNORECASE | re.DOTALL)
    )
    return matches >= 2


def _remove_mso_conditionals(html: str) -> str:
    """
    Verwijder Microsoft Office/Outlook conditionals.
    Behoudt content in <!--[if !mso]><!--> blokken (niet-Outlook).
    Verwijdert <!--[if gte mso X]> blokken volledig.
    """
    # Stap 1: Bewaar niet-mso content, strip alleen de wrapper-comments
    html = re.sub(r"<!--\[if\s+!mso\]><!-->", "", html, flags=re.IGNORECASE)
    html = re.sub(r"<!--<!\[endif\]-->", "", html, flags=re.IGNORECASE)

    # Stap 2: Verwijder MSO-only blokken volledig
    html = re.sub(
        r"<!--\[if[^\]!]*\]>.*?<!\[endif\]-->",
        "",
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )

    # Stap 3: Ruim loshangende resten op
    html = re.sub(r"<!--\[if[^\]]*\]>", "", html, flags=re.IGNORECASE)
    html = re.sub(r"<!\[endif\]-->", "", html, flags=re.IGNORECASE)
    html = re.sub(r"<!\[endif\]>", "", html, flags=re.IGNORECASE)
    html = re.sub(r"\[if\s+[!\w\s]+\]>", "", html, flags=re.IGNORECASE)

    return html


def _remove_comments(soup: BeautifulSoup) -> None:
    """Verwijder alle HTML-comments."""
    for comment in list(soup.find_all(string=lambda text: isinstance(text, Comment))):
        comment.extract()


def _remove_tags(soup: BeautifulSoup, tag_names: list[str]) -> None:
    """Verwijder specifieke HTML-tags inclusief hun content."""
    for tag_name in tag_names:
        for tag in list(soup.find_all(tag_name)):
            if tag.parent is not None:
                tag.decompose()


def _remove_html_artifact(soup: BeautifulSoup) -> None:
    """
    Verwijder loshangende 'html' tekst-artefacten.
    Dit ontstaat wanneer geneste <html> tags in e-mail content door
    BeautifulSoup worden omgezet naar kale tekst.
    """
    from bs4 import NavigableString

    # Verwijder geneste <html> tags (binnen de body)
    body = soup.find("body")
    if body:
        for nested_html in list(body.find_all("html")):
            if nested_html.parent is not None:
                nested_html.unwrap()  # Bewaar content, verwijder de tag

    # Verwijder kale NavigableString nodes die alleen "html" bevatten
    for text_node in list(soup.find_all(string=True)):
        if isinstance(text_node, NavigableString):
            stripped = text_node.strip().lower()
            if stripped == "html":
                logger.info("    HTML-artefact verwijderd: loshangende 'html' tekst")
                text_node.extract()


def _remove_tracking_pixels(soup: BeautifulSoup) -> None:
    """Verwijder tracking pixels (1x1 of zeer kleine onzichtbare afbeeldingen)."""
    for img in list(soup.find_all("img")):
        if img.parent is None:
            continue
        try:
            width = img.get("width", "")
            height = img.get("height", "")
            style = img.get("style", "")
        except Exception:
            continue

        is_tiny = False

        try:
            if width and int(str(width).replace("px", "")) <= 3:
                is_tiny = True
            if height and int(str(height).replace("px", "")) <= 3:
                is_tiny = True
        except (ValueError, TypeError):
            pass

        # Alleen een écht 0/1px-formaat: "width:1px" of "height:0". Zonder de
        # ankers matchte dit ook "width:100%" (de "1" van 100) — waardoor bijna
        # alle afbeeldingen van beehiiv/Mailchimp-nieuwsbrieven (AI Report,
        # Google Workspace) als tracking pixel werden weggegooid (okt 2026).
        if style and re.search(r"(?<![\w-])(width|height)\s*:\s*[01](px)?\s*(;|$)", style):
            is_tiny = True
        if style and re.search(r"display\s*:\s*none", style, re.IGNORECASE):
            is_tiny = True

        # Decoratieve scheidingsbalken (AI Report: "AIR_divider_…png" tussen
        # elke rubriek) kosten op papier alleen ruimte.
        if "divider" in img.get("src", "").lower():
            is_tiny = True

        if is_tiny:
            img.decompose()


def _remove_killlisted_elements(soup: BeautifulSoup) -> None:
    """
    Verwijder elementen die kill-list teksten bevatten:
    - Browser-view prompts ("Bekijk in browser")
    - Social buttons ("Share", "Restack")
    - App download prompts ("Download the app", "Google Play")
    - Placeholder/spam tekst ("Welkom bij onze website")
    - Action buttons ("Subscribe", "Start writing")
    """
    # PASS 1: Zoek in ALLE tekst-bevattende elementen (geen lengte-limiet meer!)
    for elem in list(soup.find_all(["div", "p", "span", "td", "a", "table", "tr",
                                     "section", "center", "li", "h1", "h2", "h3", "h4"])):
        if elem.parent is None:
            continue
        try:
            text = elem.get_text(" ", strip=True)
        except Exception:
            continue

        if not text:
            continue

        # Voor korte teksten (<= 500 chars): check tegen kill-list.
        # Let op: als het element ook substantiële niet-kill inhoud bevat (> 80 chars
        # aan waardevolle kinderen), verwijder dan ALLEEN de kill-matching kinderen —
        # niet de hele container. Dit beschermt artikel-inhoud die toevallig in
        # dezelfde div staat als boilerplate (bijv. Readwise quote + "Favorite / Share →").
        if len(text) <= 500 and _KILLLIST_PATTERN.search(text):
            nonkill_len = sum(
                len(c.get_text(" ", strip=True))
                for c in elem.children
                if hasattr(c, 'get_text')
                and c.get_text(" ", strip=True)
                and not _KILLLIST_PATTERN.search(c.get_text(" ", strip=True))
            )
            if nonkill_len > 80:
                # Container heeft waardevolle inhoud — verwijder alleen kill-kinderen
                for child in list(elem.children):
                    if child.parent is None:
                        continue
                    if hasattr(child, 'get_text'):
                        child_text = child.get_text(" ", strip=True)
                        if child_text and _KILLLIST_PATTERN.search(child_text) and len(child_text) <= 500:
                            child.decompose()
                continue

            target = _find_smallest_killable_parent(elem)
            if target and target.parent is not None:
                target.decompose()
                continue

        # Voor langere teksten: check EERSTE én LAATSTE 200 chars op kill-patronen.
        # Eerste 200: header-rommel bovenaan (browser-view prompts etc.)
        # Laatste 200: boilerplate-links onderaan (Readwise "Favorite / Discard / Tag or Share →")
        if len(text) > 500:
            first_chunk = text[:200]
            last_chunk = text[-200:]

            # Check eerste 200: probeer het eerste matchende child te verwijderen
            if _KILLLIST_PATTERN.search(first_chunk):
                for child in list(elem.children):
                    if child.parent is None:
                        continue
                    if hasattr(child, 'get_text'):
                        child_text = child.get_text(" ", strip=True)
                        if child_text and _KILLLIST_PATTERN.search(child_text) and len(child_text) <= 500:
                            child.decompose()
                            break

            # Check laatste 200: probeer het laatste matchende child te verwijderen
            elif _KILLLIST_PATTERN.search(last_chunk):
                for child in reversed(list(elem.children)):
                    if child.parent is None:
                        continue
                    if hasattr(child, 'get_text'):
                        child_text = child.get_text(" ", strip=True)
                        if child_text and _KILLLIST_PATTERN.search(child_text) and len(child_text) <= 500:
                            child.decompose()
                            break

    # PASS 2: Verwijder specifieke button-achtige links
    for a_tag in list(soup.find_all("a")):
        if a_tag.parent is None:
            continue
        try:
            link_text = a_tag.get_text(strip=True).lower()
        except Exception:
            continue
        if link_text in _BUTTON_KILL_TEXTS:
            parent = a_tag.parent
            a_tag.decompose()
            if parent and parent.parent is not None:
                try:
                    remaining = parent.get_text(strip=True)
                    if not remaining:
                        parent.decompose()
                except Exception:
                    pass

    # PASS 3: Brute-force tekst-scan voor hardnekkige spook-tekst
    # Zoek letterlijk naar "Welkom bij onze website" in ALLE elementen
    _GHOST_PHRASES = [
        "welkom bij onze website",
        "onze diensten: webontwikkeling",
        "onze diensten:",
        "webontwikkeling",
    ]
    for elem in list(soup.find_all(True)):
        if elem.parent is None:
            continue
        try:
            own_text = elem.string  # directe tekst, niet van kinderen
            if own_text and any(phrase in own_text.lower() for phrase in _GHOST_PHRASES):
                # Verwijder het element en zijn parent als die klein genoeg is
                target = _find_smallest_killable_parent(elem)
                if target and target.parent is not None:
                    logger.info(f"    Spook-tekst verwijderd: '{own_text[:80]}...'")
                    target.decompose()
                    continue
        except Exception:
            continue
        # Check ook get_text voor geneste tekst
        try:
            full_text = elem.get_text(strip=True).lower()
            if len(full_text) < 600 and any(phrase in full_text for phrase in _GHOST_PHRASES):
                target = _find_smallest_killable_parent(elem)
                if target and target.parent is not None:
                    logger.info(f"    Spook-tekst verwijderd (genest): '{full_text[:80]}...'")
                    target.decompose()
        except Exception:
            continue


def _find_smallest_killable_parent(elem) -> object:
    """
    Zoek het kleinste parent-element dat veilig verwijderd kan worden.

    Klimt omhoog zolang de parent BIJNA UITSLUITEND kill-list inhoud bevat,
    d.w.z. de parent voegt niet meer dan 60 chars eigen content toe.

    Dit voorkomt dat een container met zowel artikel-inhoud als boilerplate
    (bijv. een div met 150 chars inhoud + "© 2025") per ongeluk volledig
    wordt verwijderd.
    """
    target = elem
    while target.parent and target.parent.name not in ["body", "html", "[document]"]:
        if target.parent.parent is None:
            break
        try:
            parent_text = target.parent.get_text(strip=True)
            target_text = target.get_text(strip=True)
        except Exception:
            break
        parent_len = len(parent_text)
        target_len = len(target_text)
        # Klim alleen omhoog als de parent weinig eigen content toevoegt (≤ 60 chars).
        # Zo voorkomt men dat een artikel-wrapper met losse footer erin wordt gewist.
        if parent_len < 500 and (parent_len - target_len) <= 60:
            target = target.parent
        else:
            break
    return target


def _remove_forwarding_headers(soup: BeautifulSoup) -> None:
    """
    Verwijder standaard e-mail forwarding blokken en disclaimers.
    Patronen: "---------- Forwarded message ---------", "Oorspronkelijk van:",
    "From: ... Date: ... Subject: ... To: ...", "Dit e-mailbericht is uitsluitend bestemd voor..."
    """
    _FORWARD_PATTERNS = [
        re.compile(r"-{3,}\s*forwarded\s+message\s*-{3,}", re.IGNORECASE),
        re.compile(r"-{3,}\s*doorgestuurd\s+bericht\s*-{3,}", re.IGNORECASE),
        re.compile(r"oorspronkelijk\s+(van|bericht)\s*:", re.IGNORECASE),
        re.compile(r"^van\s*:.*datum\s*:.*onderwerp\s*:", re.IGNORECASE | re.DOTALL),
        re.compile(r"^from\s*:.*date\s*:.*subject\s*:.*to\s*:", re.IGNORECASE | re.DOTALL),
        re.compile(r"dit\s+e-?mailbericht\s+is\s+uitsluitend\s+bestemd\s+voor", re.IGNORECASE),
        re.compile(r"dit\s+bericht\s+is\s+uitsluitend\s+bestemd", re.IGNORECASE),
        re.compile(r"this\s+e-?mail\s+is\s+(solely\s+)?intended\s+for", re.IGNORECASE),
        re.compile(r"begin\s+forwarded\s+message", re.IGNORECASE),
        re.compile(r"begin\s+doorgestuurd\s+bericht", re.IGNORECASE),
    ]

    for elem in list(soup.find_all(["div", "p", "span", "td", "tr", "table",
                                     "blockquote", "section", "pre"])):
        if elem.parent is None:
            continue
        try:
            text = elem.get_text(strip=True)
        except Exception:
            continue

        if not text or len(text) < 10:
            continue

        for pattern in _FORWARD_PATTERNS:
            if pattern.search(text):
                # Als het element relatief klein is, verwijder het geheel
                if len(text) < 1500:
                    logger.info(f"    Forward-header verwijderd: '{text[:80]}...'")
                    elem.decompose()
                else:
                    # Bij grotere elementen: probeer alleen het matchende child te verwijderen
                    for child in list(elem.children):
                        if child.parent is None:
                            continue
                        if hasattr(child, 'get_text'):
                            child_text = child.get_text(strip=True)
                            if child_text and pattern.search(child_text) and len(child_text) < 1500:
                                logger.info(f"    Forward-header (child) verwijderd: '{child_text[:80]}...'")
                                child.decompose()
                break


def _remove_killed_sections(soup: BeautifulSoup) -> None:
    """Verwijder een kop als 'Previous Posts:' plus alles wat er in dezelfde container na komt."""
    for elem in list(soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "strong", "b"])):
        if elem.parent is None:
            continue
        if not _SECTION_KILL_PATTERN.match(elem.get_text(" ", strip=True)):
            continue
        for sib in list(elem.next_siblings):
            sib.extract()
        logger.info(f"    Sectie verwijderd vanaf '{elem.get_text(strip=True)[:40]}'")
        elem.decompose()


def _remove_substack_extras(soup: BeautifulSoup) -> None:
    """Substack-knoppen, inhaaldienst-linklijsten en wervingsalinea's voor betaalde abonnementen."""
    for el in soup.select(_SUBSTACK_EXTRA_SELECTOR):
        if el.parent is not None:
            el.decompose()

    # Inhaaldienst: kop + links naar eerdere posts, samen in één blok.
    for node in soup.find_all(string=_CATCHUP_HEADING_RE):
        if node.parent is None:
            continue
        block = node.find_parent(["blockquote", "p", "div", "td"])
        if block is None:
            continue
        outer = block.find_parent("blockquote")
        if outer is not None and len(outer.get_text(strip=True)) <= len(block.get_text(strip=True)) + 20:
            block = outer
        logger.info(f"    Inhaaldienst verwijderd: '{block.get_text(' ', strip=True)[:60]}'")
        block.decompose()

    for el in list(soup.find_all(["p", "div", "blockquote"])):
        if el.parent is None or el.find(["p", "div"]):
            continue
        text = el.get_text(" ", strip=True)
        if len(text) <= _MAX_PROMO_CHARS and _PAID_PROMO_RE.search(text):
            logger.info(f"    Abonnementswerving verwijderd: '{text[:60]}'")
            el.decompose()


# Kop boven een linklijst in podcastposts (Lenny, How I AI): in print alleen ruis.
_LINK_SECTION_HEADING_RE = re.compile(
    r"^\s*(where\s+to\s+find\b.{0,60}|referenced|tools\s+referenced|other\s+references"
    r"|recommended\s+books?|resources\s+mentioned|show\s*notes|timestamps"
    r"|new\s+yorker\s+favou?rites"
    r"|in\s+this\s+episode,?\s+we\s+cover"
    r"|blog\s+and\s+detailed\s+workflow\s+walkthroughs.{0,40})\s*:?\s*$",
    re.IGNORECASE,
)
# Tijdstempelregel: "(19:07) Instagram and Pinterest connectors". In de feed is
# de tijd een link — "(<a>02:06</a>) …" — en geeft get_text(" ") dus "( 02:06 ) …".
_TIMESTAMP_LINE_RE = re.compile(r"^\s*\(?\s*\d{1,2}:\d{2}(:\d{2})?\s*\)?\s+\S")
# "Label: https://…" — een regel die eindigt op een uitgeschreven webadres.
_LABELED_URL_LINE_RE = re.compile(r"^.{0,200}?:?\s*(https?://|www\.)\S+$")
# Platformlabel waarvan de link (een embed) al is weggehaald: "Spotify:", "YouTube:"
_EMPTY_PLATFORM_LABEL_RE = re.compile(
    r"^\s*(spotify|youtube|apple\s+podcasts|pocket\s+casts|overcast|soundcloud)\s*:?\s*$",
    re.IGNORECASE,
)
_HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


def _is_link_line(el) -> bool:
    """Blok dat (vrijwel) alleen uit links of webadressen bestaat."""
    text = el.get_text(" ", strip=True)
    if not text:
        return True
    rest = text
    for a in el.find_all("a"):
        rest = rest.replace(a.get_text(" ", strip=True), "")
    rest = re.sub(r"\S*(https?://|www\.|\.com|\.ai|\.org|\.io|\.nl)\S*", "", rest)
    if len(rest.strip(" •·-–:|\n")) <= 50:
        return True
    # Week 48: "• Why Atlassian has dual track…: https://…" en een <p> met
    # <br>-regels "↳ Create an Automated Approval Digest…: https://…" — elke
    # regel een omschrijving plus een uitgeschreven webadres.
    lines = [l.strip() for l in el.get_text("\n").split("\n") if l.strip()]
    joined, current = [], ""
    for line in lines:  # get_text("\n") knipt ook binnen een regel (span/em/a)
        current = f"{current} {line}".strip()
        if re.search(r"(https?://|www\.)\S+$", current):
            joined.append(current)
            current = ""
    if current:
        return False
    return bool(joined) and all(_LABELED_URL_LINE_RE.match(l) for l in joined)


def _remove_link_sections(soup: BeautifulSoup) -> None:
    """Linklijsten en tijdstempels uit podcastposts, plus lege platformlabels.

    Week 42: bij Lenny en How I AI besloegen 'Where to find…', 'Referenced:',
    'Tools referenced:' en de tijdstempellijst samen ruim drie pagina's met
    alleen webadressen. Na een kop uit _LINK_SECTION_HEADING_RE gaan de
    volgende blokken mee zolang ze uit links bestaan; de eerste echte alinea
    of kop stopt het.
    """
    for heading in list(soup.find_all(_HEADING_TAGS + ["p"])):
        if heading.parent is None:
            continue
        text = heading.get_text(" ", strip=True)
        if len(text) > 100 or not _LINK_SECTION_HEADING_RE.match(text):
            continue
        sib = heading.find_next_sibling()
        while sib is not None and sib.name not in _HEADING_TAGS and _is_link_line(sib):
            nxt = sib.find_next_sibling()
            sib.decompose()
            sib = nxt
        logger.info(f"    Linklijst verwijderd: '{text[:60]}'")
        heading.decompose()

    stamps = [p for p in soup.find_all(["p", "li"])
              if not p.find(["p", "li"]) and _TIMESTAMP_LINE_RE.match(p.get_text(" ", strip=True))]
    if len(stamps) >= 3:
        for p in stamps:
            if p.parent is not None:
                p.decompose()
        logger.info(f"    Tijdstempellijst verwijderd ({len(stamps)} regels)")

    for p in list(soup.find_all(["p", "li"])):
        if p.parent is not None and not p.find("a") and _EMPTY_PLATFORM_LABEL_RE.match(p.get_text(" ", strip=True)):
            p.decompose()


def _remove_trailing_headings(soup: BeautifulSoup) -> None:
    """Kop of aankondiging ('…:') aan het eind van een artikel zonder tekst erachter.

    Ontstaat als een paywall of linklijst is weggehaald ('My biggest takeaways
    from this conversation:' als laatste regel, week 42).
    """
    for _ in range(3):
        blocks = [el for el in soup.find_all(_HEADING_TAGS + ["p", "li"])
                  if el.get_text(strip=True) and not el.find(_HEADING_TAGS + ["p", "li"])]
        if not blocks:
            return
        last = blocks[-1]
        text = last.get_text(" ", strip=True)
        if last.name in _HEADING_TAGS or (last.name == "p" and text.endswith(":") and len(text) < 120):
            logger.info(f"    Losse kop aan het eind verwijderd: '{text[:60]}'")
            last.decompose()
        else:
            return


def _remove_boilerplate_intros(soup: BeautifulSoup) -> None:
    """
    Verwijder bekende boilerplate-intro's van specifieke nieuwsbrieven.
    Bijv. AI Report's standaard openingszin, Readwise's vaste intro.
    """
    for elem in list(soup.find_all(["div", "p", "span", "td", "section", "tr"])):
        if elem.parent is None:
            continue
        try:
            text = elem.get_text(strip=True)
        except Exception:
            continue

        if not text or len(text) > 800:
            continue

        for pattern in _BOILERPLATE_INTROS:
            if pattern.search(text):
                target = _find_smallest_killable_parent(elem)
                if target and target.parent is not None:
                    logger.info(f"    Boilerplate-intro verwijderd: '{text[:80]}...'")
                    target.decompose()
                break


def _remove_advertisements(soup: BeautifulSoup) -> None:
    """
    Verwijder gesponsorde blokken uit nieuwsbrieven.

    Matcht zowel enkelvoudige labels ('ADVERTENTIE', 'Gesponsord', 'Sponsored')
    als meerdere-sponsor-labels ('Vernieuwd door:', 'Brought to you by:',
    'Presented by:', etc.).

    Verwijdert het label-element + ALLE direct volgende siblings die kort zijn
    (<= 350 chars per sibling, max 6 siblings) — dit vangt newsletters met
    meerdere gesponsorde namen onder één header (bijv. Lenny's "Vernieuwd door:
    Glean … Guru …").
    """
    _AD_PATTERN = re.compile(
        r"^\s*("
        r"advertentie"
        r"|gesponsord"
        r"|sponsor(?:ed(?:\s+by)?)?"
        r"|vernieuwd\s+door"
        r"|brought\s+to\s+you\s+by"
        r"|presented\s+by"
        r"|in\s+partnership\s+with"
        r"|met\s+dank\s+aan"
        r"|mogelijk\s+gemaakt\s+door"
        r"|this\s+(?:issue|edition|newsletter)\s+is\s+(?:sponsored|brought\s+to\s+you)"
        r")\s*:?\s*$",
        re.IGNORECASE,
    )

    for elem in list(soup.find_all(["div", "p", "span", "td", "h1", "h2", "h3",
                                     "h4", "h5", "h6", "section", "center"])):
        if elem.parent is None:
            continue
        try:
            text = elem.get_text(strip=True)
        except Exception:
            continue

        if not _AD_PATTERN.match(text):
            continue

        # Verwijder alle korte opvolgende siblings (sponsor-namen / -beschrijvingen).
        # Stop zodra we een langer element tegenkomen — dat is artikel-inhoud.
        removed = 0
        for sib in list(elem.find_next_siblings()):
            if sib.parent is None or removed >= 6:
                break
            try:
                sib_len = len(sib.get_text(strip=True))
            except Exception:
                sib_len = 0
            if sib_len <= 350:
                logger.info(f"    Sponsor-sibling verwijderd ({sib_len} chars)")
                sib.decompose()
                removed += 1
            else:
                break  # lange content = artikelinhoud, stoppen

        # Verwijder het label-element zelf (+ eventueel zijn parent als die klein is)
        target = _find_smallest_killable_parent(elem)
        if target and target.parent is not None:
            logger.info(f"    Advertentie-label verwijderd: '{text[:60]}'")
            target.decompose()


_PROMO_BOX_MAX_CHARS = 600


def _remove_promo_boxes(soup: BeautifulSoup) -> None:
    """Gekleurd beehiiv-kader met plaatje, korte tekst en knop: een advertentie.

    AI Report (week 48) zette de webinar van een sponsor zo in elk nummer, soms
    met kop "Sponsor", soms zonder label. Herkenning op vorm: een vak met eigen
    achtergrondkleur dat een knoprij (`tr.btn_row`) én een afbeelding bevat en
    weinig tekst heeft. Gewone kaders (prompts, citaten) hebben geen knop.
    """
    for td in list(soup.find_all("td", bgcolor=True)):
        if td.parent is None:
            continue
        color = (td.get("bgcolor") or "").strip().lower()
        if color in ("", "transparent", "#ffffff", "#fff", "white"):
            continue
        if not (td.find("tr", class_="btn_row") and td.find("img")):
            continue
        text = td.get_text(" ", strip=True)
        if len(text) <= _PROMO_BOX_MAX_CHARS:
            logger.info(f"    Promokader verwijderd: '{text[:60]}'")
            td.decompose()


def is_paywalled(html_content: str) -> bool:
    """Substack-mail die bij de betaalmuur ophoudt (alleen een voorvertoning)."""
    if not html_content:
        return False
    if _TEASER_END_RE.search(html_content):
        return True
    if "paywall" not in html_content.lower():
        return False
    return BeautifulSoup(html_content, "html.parser").select_one(_PAYWALL_SELECTOR) is not None


def _remove_footers(soup: BeautifulSoup) -> None:
    """
    Verwijder footer-secties die unsubscribe links, adressen etc. bevatten.
    Zoekt van onderaf en verwijdert alles vanaf het eerste footer-marker.

    Let op: alleen de ONDERSTE 40% van elementen wordt gescand. Dit voorkomt
    dat footer-patronen (bijv. "© 2025") in de artikeltekst zelf leiden tot
    verwijdering van de inhoud van korte artikelen.
    """
    body = soup.find("body") or soup
    all_elements = list(body.find_all(["div", "table", "tr", "td", "p", "section", "footer"]))

    # Beperk zoekruimte tot de onderste 40% van elementen (min. 30).
    # Footers staan altijd onderaan — nooit in het midden van de content.
    bottom_count = max(30, len(all_elements) * 2 // 5)
    candidate_elements = all_elements[-bottom_count:]

    footer_elements = []
    for elem in reversed(candidate_elements):
        if elem.parent is None:
            continue
        try:
            text = elem.get_text(strip=True)
        except Exception:
            continue
        if len(text) < 5:
            continue
        if _FOOTER_PATTERN.search(text):
            footer_elements.append(elem)

    if not footer_elements:
        return

    for elem in footer_elements:
        if elem.parent is None:
            continue

        parent = elem
        # Klim omhoog zolang de parent uitsluitend footer-gerelateerde inhoud bevat.
        # Drempel bewust laag (600 chars): voorkomt dat artikelen met minder dan
        # ~100 woorden per ongeluk worden meegezogen met de footer.
        while parent.parent and parent.parent.name not in ["body", "html", "[document]"]:
            if parent.parent.parent is None:
                break
            try:
                parent_text = parent.parent.get_text(strip=True)
            except Exception:
                break
            if _FOOTER_PATTERN.search(parent_text) and len(parent_text) < 600:
                parent = parent.parent
            else:
                break

        try:
            if parent.parent is not None and len(parent.get_text(strip=True)) < 600:
                parent.decompose()
        except Exception:
            pass


# Zinnen die ondubbelzinnig het begin van de mailvoet markeren.
_FOOTER_START_PATTERN = re.compile(
    r"\b(u|je|jij)\s+ontvangt\s+dit\s+(bericht|e-?mail)"
    r"|you\s+(are\s+)?receiv(ed|ing)\s+this\s+(email|message)"
    r"|no\s+longer\s+interested\s+in\s+(these\s+)?emails",
    re.IGNORECASE,
)
_MAX_TAIL_CHARS = 800


def _remove_trailing_footer_text(soup: BeautifulSoup) -> None:
    """
    Knip de mailvoet af die als losse tekst in een groot element hangt.

    _remove_footers() werkt per element (< 600 tekens). Sommige mails
    (WilfredRubens.com) hebben kapotte HTML waarin het hele artikel in één <p>
    zit, met de voet als losse tekstnodes erachter — dat element is te groot om
    te verwijderen. Hier zoeken we de eerste voetzin en verwijderen die plus
    alles wat daarna komt, mits dat samen kort is (dus echt een staart).
    """
    for node in soup.find_all(string=_FOOTER_START_PATTERN):
        if node.parent is None:
            continue
        following = [el for el in node.find_all_next() if el.parent is not None]
        following_strings = [s for s in node.find_all_next(string=True)]
        tail_text = "".join(s.strip() for s in following_strings)
        if len(tail_text) > _MAX_TAIL_CHARS:
            continue
        for s in following_strings:
            if s.parent is not None:
                s.extract()
        for el in following:
            if el.parent is not None and el.name not in ("body", "html"):
                el.decompose()
        node.extract()
        return


def _remove_empty_containers(soup: BeautifulSoup) -> None:
    """Verwijder lege div/td/tr elementen die alleen whitespace bevatten."""
    for tag in list(soup.find_all(["div", "td", "tr", "span"])):
        if tag.parent is None:
            continue
        if tag.find_all(["img", "a", "input", "button", "video", "iframe"]):
            continue
        try:
            text = tag.get_text(strip=True)
            if not text and not tag.find_all(True):
                tag.decompose()
        except Exception:
            continue


# Handtekening-patronen van de gebruiker (Fioretti College)
_SIGNATURE_PATTERNS = [
    re.compile(r"docent\s+maatschappijleer", re.IGNORECASE),
    re.compile(r"decaan\s+vwo", re.IGNORECASE),
    re.compile(r"digicoach", re.IGNORECASE),
    re.compile(r"mijn\s+werkdagen\s+zijn\s+maandag", re.IGNORECASE),
    re.compile(r"fioretti\s+college", re.IGNORECASE),
    re.compile(r"www\.fioretti\.nl", re.IGNORECASE),
    re.compile(r"dit\s+e-?mailbericht\s+is\s+uitsluitend\s+bestemd\s+voor\s+de\s+geadresseerde", re.IGNORECASE),
]


def _remove_user_signature(soup: BeautifulSoup) -> None:
    """
    Verwijder de handtekening en institutionele disclaimers van de gebruiker.
    Herkent Fioretti College-specifieke tekst en generieke disclaimers.
    """
    for elem in list(soup.find_all(["div", "p", "span", "td", "tr", "table",
                                     "blockquote", "section", "pre"])):
        if elem.parent is None:
            continue
        try:
            text = elem.get_text(strip=True)
        except Exception:
            continue

        if not text or len(text) < 5:
            continue

        for pattern in _SIGNATURE_PATTERNS:
            if pattern.search(text):
                # Verwijder het element als het klein genoeg is (handtekening-blok)
                if len(text) < 2000:
                    logger.info(f"    Handtekening/disclaimer verwijderd: '{text[:80]}...'")
                    elem.decompose()
                    break
                # Bij grotere containers: zoek het matching child
                for child in list(elem.children):
                    if child.parent is None:
                        continue
                    if hasattr(child, 'get_text'):
                        child_text = child.get_text(strip=True)
                        if child_text and pattern.search(child_text) and len(child_text) < 2000:
                            logger.info(f"    Handtekening-child verwijderd: '{child_text[:80]}...'")
                            child.decompose()
                break


def _flatten_nrc_drop_caps(soup: BeautifulSoup) -> None:
    """
    Verwijder NRC-specifieke drop-cap constructies die letters laten zweven.

    NRC gebruikt spans of tables met een grote eerste letter (drop cap).
    In PDF-rendering veroorzaakt dit grote witruimtes en zwevende letters.
    Oplossing: unwrap de spans/tables zodat de tekst aaneensluit.
    """
    # Patroon 1: Spans met display:table of float:left als drop-cap
    for span in list(soup.find_all("span")):
        if span.parent is None:
            continue
        style = span.get("style", "")
        # Drop-cap spans hebben typisch een grote font-size of float:left
        if re.search(r"float\s*:\s*left", style, re.IGNORECASE):
            # Controleer of de span slechts 1-2 tekens bevat (drop cap letter)
            text = span.get_text(strip=True)
            if len(text) <= 2:
                logger.info(f"    NRC drop-cap span afgevlakt: '{text}'")
                span.unwrap()

    # Patroon 2: Specifieke NRC table-drop-cap structuur
    # <table><tr><td style="...font-size:large...">E</td><td>n dan de rest...</td></tr></table>
    for table in list(soup.find_all("table")):
        if table.parent is None:
            continue
        rows = table.find_all("tr")
        if len(rows) != 1:
            continue
        cells = rows[0].find_all("td")
        if len(cells) != 2:
            continue

        first_cell_text = cells[0].get_text(strip=True)
        first_cell_style = cells[0].get("style", "")

        # Als de eerste cel maar 1 teken bevat met grote font-size → drop cap table
        if (len(first_cell_text) <= 2 and
                re.search(r"font-size\s*:\s*(\d{2,}px|[3-9]\d*pt|xx?-large|[3-9]\d*em)", first_cell_style, re.IGNORECASE)):
            # Vervang de hele table door de gecombineerde tekst als <p>
            combined_text = table.get_text(strip=False)
            new_p = soup.new_tag("p")
            new_p.string = combined_text.strip()
            logger.info(f"    NRC drop-cap table vervangen door <p>: '{combined_text[:40]}'")
            if table.parent is not None:
                table.replace_with(new_p)

    # Patroon 3: CSS-gebaseerde drop-caps via ::first-letter pseudo — niet te verwijderen via HTML,
    # maar we kunnen de style-attributen die drop-caps veroorzaken forceren naar inline
    for elem in list(soup.find_all(True)):
        if elem.parent is None:
            continue
        style = elem.get("style", "")
        if re.search(r"display\s*:\s*table", style, re.IGNORECASE):
            elem["style"] = re.sub(
                r"display\s*:\s*table\b", "display: inline", style, flags=re.IGNORECASE
            )


def truncate_html_content(html: str, max_words: int = 700) -> str:
    """
    Beperk de lengte van HTML-content tot max_words zichtbare woorden.
    Verwijdert complete blok-elementen van achteren totdat we onder de limiet zitten.
    Voegt een afkap-noot toe onderaan het artikel.

    Args:
        html: De opgeschoonde HTML-content.
        max_words: Maximum aantal zichtbare woorden (default 700 ≈ ~3 A4-pagina's).

    Returns:
        HTML met maximaal max_words woorden, of ongewijzigd als al onder limiet.
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    words = text.split()

    if len(words) <= max_words:
        return html

    logger.info(f"    Artikel ingekort: {len(words)} → max {max_words} woorden")

    # Verwijder blok-elementen van achteren totdat we onder de limiet zitten
    body = soup.find("body") or soup
    block_tags = ["p", "div", "section", "article", "blockquote", "ul", "ol",
                  "h1", "h2", "h3", "h4", "h5", "h6", "table", "figure"]

    # Verzamel alle top-level block-elementen (directe kinderen van body/root)
    blocks = [el for el in body.children if hasattr(el, "get_text")]

    while blocks:
        current_words = len(soup.get_text(separator=" ", strip=True).split())
        if current_words <= max_words:
            break
        last = blocks.pop()
        if last.parent is not None and hasattr(last, "decompose"):
            last.decompose()

    # Voeg afkap-noot toe
    note = soup.new_tag("p")
    note["style"] = (
        "color:#888; font-style:italic; margin-top:20px; "
        "border-top:1px solid #ddd; padding-top:8px; font-size:11px;"
    )
    note.string = "▸ Artikel ingekort. Lees het volledige artikel via de originele bron."
    (soup.find("body") or soup).append(note)

    return str(soup)


def _remove_nrc_promo_footer(soup: BeautifulSoup) -> None:
    """
    Verwijder de NRC promo-footer die begint bij "REACTIES" of
    "Bekijk al onze nieuwsbrieven". Verwijdert dit element EN alle
    volgende siblings tot het einde van de parent.
    """
    _NRC_FOOTER_TRIGGERS = [
        re.compile(r"^reacties$", re.IGNORECASE),
        re.compile(r"bekijk\s+al\s+onze\s+nieuwsbrieven", re.IGNORECASE),
        re.compile(r"broncode\s+van\s+de\s+week", re.IGNORECASE),
        re.compile(r"week\s+van\s+de\s+hoofdredactie", re.IGNORECASE),
    ]

    for elem in list(soup.find_all(True)):
        if elem.parent is None:
            continue
        try:
            text = elem.get_text(strip=True)
        except Exception:
            continue

        if not text:
            continue

        for pattern in _NRC_FOOTER_TRIGGERS:
            if pattern.search(text) and len(text) < 500:
                logger.info(f"    NRC promo-footer gevonden bij: '{text[:60]}' — rest verwijderd")
                # Verwijder dit element EN alle volgende siblings
                siblings_to_remove = list(elem.find_next_siblings())
                for sib in siblings_to_remove:
                    if sib.parent is not None:
                        sib.decompose()
                if elem.parent is not None:
                    elem.decompose()
                return  # Klaar, maar één keer doen
