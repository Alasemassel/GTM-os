"""What makes an organization in the Starter Pack finder's list usable: clean text, one row per organization, a contact
that is the organization's own (its website, a general email or its own social profile, never a directory, a news
article or a post) and a fit the reasons back up. Used when the finder saves what it reads.

Organizations only: never a person's name, personal email or phone number.
"""

import re
from typing import Optional
from urllib.parse import urlsplit

# Sites that list or write about organizations: where an organization was found, never how to reach it.
DIRECTORY_HOSTS = (
    "google.com", "goo.gl", "bing.com", "wikipedia.org", "youtube.com", "youtu.be", "yelp.com", "yellowpages.com",
    "pagesjaunes.fr", "societe.com", "pappers.fr", "infogreffe.fr", "verif.com", "manageo.fr", "annuaire-entreprises.data.gouv.fr",
    "opencorporates.com", "crunchbase.com", "dealroom.co", "clutch.co", "sortlist.com", "sortlist.fr", "goodfirms.co",
    "malt.fr", "malt.com", "upwork.com", "fiverr.com", "comet.co", "codeur.com", "freelance-info.fr",
    "linkedin.com", "reddit.com", "quora.com", "eventbrite.com", "eventbrite.fr", "allevents.in", "meetup.com",
    "medium.com", "substack.com", "glassdoor.com", "indeed.com", "welcometothejungle.com", "trustpilot.com", "g2.com",
)
NEWS_HOSTS = (
    "yahoo.com", "msn.com", "nytimes.com", "washingtonpost.com", "cnn.com", "reuters.com", "apnews.com", "bbc.co.uk",
    "bbc.com", "theguardian.com", "ft.com", "forbes.com", "businessinsider.com", "techcrunch.com", "lemonde.fr",
    "lefigaro.fr", "lesechos.fr", "latribune.fr", "bfmtv.com", "challenges.fr", "journaldunet.com", "maddyness.com",
    "frenchweb.fr", "usine-digitale.fr", "lenouveleconomiste.fr", "capital.fr", "20minutes.fr", "ouest-france.fr",
    "lesoir.be", "lecho.be", "letemps.ch", "rts.ch", "wort.lu", "lessentiel.lu",
)
NEWS_HOST_WORDS = re.compile(r"(^|\.)(the)?(news|daily|herald|times|journal|tribune|gazette|chronicle|courier)", re.I)
ARTICLE_PATH = re.compile(r"/(19|20)\d\d/(\d\d?/)?|/news/|/actualites?/|/articles?/|/story/|/stories/|/blog/|/press-release|/communique", re.I)
SOCIAL_HOSTS = ("instagram.com", "facebook.com", "fb.com", "twitter.com", "x.com", "tiktok.com", "threads.net")
# A social page that is one post, reel, event or photo, not the organization's own profile.
SOCIAL_POST = re.compile(
    r"^/(reel|reels|tv|explore|stories|share|watch|events|photo\.php|story\.php|permalink\.php|hashtag|search)(/|$)|"
    r"/(posts|videos|photos|events|status|video|reel|permalink)(/|$)",
    re.I,
)
INSTAGRAM_POST = re.compile(r"^/p/", re.I)  # on facebook, /p/ is a page
PERSON_PROFILE = re.compile(r"^/(in|pub|people)/", re.I)  # linkedin-style personal profiles

# A general email of the organization. Anything else (a first name, a personal address) is dropped. Short words that
# hide inside surnames (Grasso, Boardman, Steamer) count only as a part of their own, between dots, dashes or digits.
GENERAL_EMAIL = re.compile(
    r"^([\w.+-]*(contact|bonjour|hello|admin|office|bureau|equipe|general|community|communaute|"
    r"secretariat|accueil|members?|membres|adherents|events?|evenements|partenariats?|partnerships?|president|"
    r"presidence|association|network|reseau)[\w.+-]*"
    r"|([\w.+-]*[._+\d-])?(infos?|team|board|asso|club)([._+\d-][\w.+-]*)?)@[\w-]+(\.[\w-]+)+$",
    re.I,
)

STOP_WORDS = {"the", "of", "at", "a", "an", "in", "and", "for", "inc", "llc", "ltd", "sas", "sarl", "asbl", "de", "des", "du",
              "la", "le", "les", "et", "l", "d"}
STATUS_RANK = {"partner": 5, "talking": 4, "contacted": 3, "interested": 2, "not_for_us": 1, "new": 0}

# What a fit of 4 or 5 has to rest on: what the reasons and size say, not only the AI's number. An organization gets 4
# or 5 only when its page shows members or activity, and 5 only when it also reaches independent experts.
ACTIVE = re.compile(
    r"\d[\d ,.]*\s*k?\+?\s*(?:[a-zé-]+\s+){0,2}(?:members|membres|adhérents|adherents|experts|consultants|freelances?|"
    r"freelancers|indépendants|independants|professionals|professionnels)\b|\bmembers\b|\bmembres\b|adhérents|chapters?|"
    r"conference|conférence|summit|\bevents?\b|événements?|webinars?|webinaires?|meetups?|rencontres|afterworks?|annual|annuel",
    re.I,
)
EXPERTS = re.compile(
    r"independent|indépendant|independant|freelanc|consultant|expert|fractional|temps partagé|solo|self-employed|"
    r"auto-entrepreneur|portage|boutique|cabinet",
    re.I,
)


def fix_text(text: str) -> str:
    """Text as the organization wrote it: mojibake undone, the replacement character turned back into what it most likely
    was (an apostrophe inside or at the end of a word, a dash between spaces), spaces collapsed."""
    if re.search(r"â€|Ã.|Â", text):
        try:
            text = text.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            text = text.replace("â€™", "'").replace("â€“", "–").replace("â€”", "—").replace("Â", "")
    text = re.sub(r"(?<=\w)�(?=\w)", "'", text)
    text = re.sub(r"(?<=s)�(?=\s)", "'", text)
    text = re.sub(r"\s�+\s", " – ", text)
    text = text.replace("�", "").replace("®", "").replace("‑", "-")
    return " ".join(text.split())


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _on(host: str, sites: tuple[str, ...]) -> bool:
    return any(host == site or host.endswith(f".{site}") for site in sites)


def is_url(contact: str) -> bool:
    try:
        parts = urlsplit(contact)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and not str(parts.hostname).endswith(".invalid")


def is_social(url: str) -> bool:
    return _on(_host(url), SOCIAL_HOSTS)


def is_source_only(url: str) -> bool:
    """A directory, a search or map page, a news article or one social post: where an organization was found, not its own
    page. An article on the organization's own site (a dated path, /news/) counts too: it is about one day, not a way in."""
    if not is_url(url):
        return True
    host, path = _host(url), urlsplit(url).path
    if _on(host, DIRECTORY_HOSTS) or _on(host, NEWS_HOSTS) or host.endswith(".gov") or host.endswith(".gov.us"):
        return True
    if _on(host, SOCIAL_HOSTS):
        post = SOCIAL_POST.search(path) or (_on(host, ("instagram.com",)) and INSTAGRAM_POST.search(path))
        return bool(post) or path.strip("/") == ""
    if PERSON_PROFILE.search(path):
        return True
    return bool(NEWS_HOST_WORDS.search(host)) or bool(ARTICLE_PATH.search(path))


def is_own_site(url: str) -> bool:
    """The organization's own website, not a social profile."""
    return is_url(url) and not is_social(url) and not is_source_only(url)


def usable_contact(contact: str) -> bool:
    """A way to reach the organization itself: a general email, its own website, or its own social profile."""
    contact = contact.strip()
    if not contact:
        return False
    if "@" in contact and "/" not in contact:
        return bool(GENERAL_EMAIL.match(contact))
    return is_url(contact) and not is_source_only(contact)


def general_contact(contact: str) -> str:
    """The organization's own contact out of what the AI gave: a general email or its own page. A personal email, a phone
    number, a directory, an article or a post gives ""."""
    contact = contact.strip().removeprefix("mailto:").strip()
    return contact if usable_contact(contact) else ""


def best_contact(given: str, source: str, source_is_its_own: bool) -> str:
    """A general email first, then the organization's own website, then its own social profile. The source page counts
    only when it is about this organization alone (source_is_its_own) and is its own website."""
    given = general_contact(given)
    if given and "@" in given and "/" not in given:
        return given
    if given and is_own_site(given):
        return given
    if source_is_its_own and is_own_site(source):
        return source
    return given


def contact_rank(contact: str) -> int:
    """3 for a general email, 2 for the organization's own website, 1 for its own social profile, 0 for none."""
    contact = general_contact(contact)
    if not contact:
        return 0
    if "@" in contact and "/" not in contact:
        return 3
    return 2 if is_own_site(contact) else 1


def better_contact(kept: str, found: str) -> str:
    """Of a contact kept and one found again, the better one. Otherwise the one kept, as it was: a search that finds
    nothing usable never empties a stored contact. The board and CSV apply the current rule when they show it."""
    return general_contact(found) if contact_rank(found) > contact_rank(kept) else kept


def _strip_parts(name: str) -> tuple[str, str]:
    """A name without a bare acronym or a "City, XX" part next to it ("CJD – Centre des Jeunes Dirigeants",
    "Freelance Club — Lyon, FR"), and the city when the name gave one."""
    city = ""
    parts = [part.strip() for part in re.split(r"\s[–—-]\s|\s\|\s", name) if part.strip()]
    kept = []
    for part in parts:
        place = re.fullmatch(r"([A-Z][a-z.']+(?: [A-Z][a-z.']+){0,2}),\s*[A-Z]{2}", part)
        if place and len(parts) > 1:
            city = place.group(1).strip()
        elif re.fullmatch(r"[A-Z][A-Z&.]{1,7}", part) and len(parts) > 1:
            continue
        else:
            kept.append(part)
    return " ".join(kept) or name, city


def name_words(text: str) -> list[str]:
    text = fix_text(text)
    text, _city = _strip_parts(text)
    text = re.sub(r"\([^)]*\)", " ", text).lower().replace("&", " and ")
    words = re.sub(r"[^a-z0-9 ]", " ", text.replace("'", "").replace("’", "")).split()
    return [word for word in words if word not in STOP_WORDS]


def site_identity(url: str) -> str:
    """The organization's own site, as one key: its host, plus the first path part on shared hosts (a site builder,
    a social profile)."""
    if not is_url(url) or is_source_only(url):
        return ""
    host = _host(url)
    first = next((part for part in urlsplit(url).path.lower().split("/") if part), "")
    shared = is_social(url) or re.search(r"weebly|wixsite|linktr\.ee|notion\.site|helloasso", host)
    return f"{host}/{first}" if shared and first else host


def org_key(kind: str, state: str, name: str, school: str = "", website: str = "") -> Optional[str]:
    """One key per organization: its name, cleaned, in its country. With no name words, its own website; with neither
    it is too vague to reach and has no key."""
    words = name_words(name)
    if len(words) > 1 and words[-1] == state.lower():  # "Freelance Network FR"
        words = words[:-1]
    if not words:
        site = site_identity(website)
        return f"{kind}:{state}:site:{site}"[:200] if site else None
    return f"{kind}:{state}:{''.join(words)[:120]}"


def checked_fit(kind: str, fit: int, why: str, size: str, school: str) -> int:
    """The AI's fit, capped where the reasons don't back it up: 4 or 5 only with signs of an active organization, and 5
    only when it also reaches independent experts or small firms."""
    if fit <= 3:
        return fit
    said = f"{why} {size} {school}"
    if not ACTIVE.search(said):
        return 3
    return fit if EXPERTS.search(said) else min(fit, 4)


def city_from(state: str, *texts: str) -> str:
    """A city a name or a page title gives next to the organization ("Freelance Club — Lyon, FR")."""
    for text in texts:
        _rest, city = _strip_parts(fix_text(text))
        if city:
            return city
    return ""
