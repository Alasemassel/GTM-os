"""What makes an MSA, a mosque or a professional network in the outreach lists usable: clean text, one row per organization, a contact that is the
organization's own (its website, a general email or its own social profile, never a directory, a news article or a
post) and a fit the reasons back up. Used when the finders save what they read, and by the one-off repair of rows saved
before these rules (scripts/repair_outreach.py).

Organizations only: never a person's name, personal email or phone number.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlsplit

from sqlmodel import Session, select

from .models import OutreachOrg
from .odoo_links import retire

# Sites that list or write about organizations: where an organization was found, never how to reach it.
DIRECTORY_HOSTS = (
    "wheree.com", "nextsalah.com", "usmosques.com", "findglocal.com", "yelp.com", "zabihah.com", "prayersconnect.com",
    "masjidsinusa.com", "salatomatic.com", "islamicfinder.org", "islamiccenters.net", "masjidnow.com", "halaltrip.com",
    "google.com", "goo.gl", "wikipedia.org", "everybodywiki.com", "grokipedia.com", "youtube.com", "youtu.be",
    "mapquest.com", "mapmybizz.com", "yellowpages.com", "tripadvisor.com", "foursquare.com", "manta.com", "bizapedia.com",
    "guidestar.org", "causeiq.com", "charitynavigator.org", "propublica.org", "opencorporates.com", "chamberofcommerce.com",
    "desi.guide", "travelportland.com", "apostille.us", "launchgood.com", "linkedin.com", "reddit.com", "quora.com",
    "eventbrite.com", "allevents.in", "meetup.com", "medium.com", "substack.com", "bing.com",
)
NEWS_HOSTS = (
    "yahoo.com", "msn.com", "patch.com", "nytimes.com", "washingtonpost.com", "cnn.com", "foxnews.com", "apnews.com",
    "reuters.com", "nbcnews.com", "cbsnews.com", "abcnews.go.com", "npr.org", "usatoday.com", "theguardian.com",
    "oklahoman.com", "sltrib.com", "wtop.com", "wjhl.com", "fox29.com", "local12.com", "voz.us", "antaranews.com",
    "texasscorecard.com", "rairfoundation.com", "truthinamericaneducation.com", "ahmadiyyafactcheckblog.com",
    "acaciamag.com", "prairiepublic.org", "wisconsinlife.org", "state-journal.com", "normantranscript.com",
    "thebrownandwhite.com", "temple-news.com", "browndailyherald.com", "dailyuw.com", "psucollegian.com",
    "thisweekinthetriangle.com", "wyomingnews.com", "burlingtondailynews.net", "lufkindailynews.com", "kadem.org.tr",
)
NEWS_HOST_WORDS = re.compile(r"(^|\.)(the)?(news|daily|herald|times|journal|tribune|gazette|collegian|chronicle|courier)", re.I)
ARTICLE_PATH = re.compile(r"/(19|20)\d\d/(\d\d?/)?|/news/|/articles?/|/story/|/stories/|/blog/|/press-release", re.I)
SOCIAL_HOSTS = ("instagram.com", "facebook.com", "fb.com", "twitter.com", "x.com", "tiktok.com", "threads.net")
# A social page that is one post, reel, event or photo, not the organization's own profile.
SOCIAL_POST = re.compile(
    r"^/(reel|reels|tv|explore|stories|share|watch|events|photo\.php|story\.php|permalink\.php|hashtag|search)(/|$)|"
    r"/(posts|videos|photos|events|status|video|reel|permalink)(/|$)",
    re.I,
)
INSTAGRAM_POST = re.compile(r"^/p/", re.I)  # on facebook, /p/ is a page
PERSON_PROFILE = re.compile(r"^/(in|pub|people)/", re.I)  # linkedin-style personal profiles

# A general email of the organization. Anything else (a first name, a personal address) is dropped.
# Short words that are also parts of names ("thomas", "icculus", "emailme") only count as a whole part of the address,
# between dots, dashes, underscores or digits.
GENERAL_EMAIL = re.compile(
    r"^([\w.+-]*(info|contact|msa|mso|mosque|masjid|admin|office|board|outreach|events?|youth|hello|team|general|"
    r"community|center|centre|islam|muslim|isna|secretary|president|treasurer)[\w.+-]*"
    r"|([\w.+-]*[._+\d-])?(mas|icc|mail)([._+\d-][\w.+-]*)?)@[\w-]+(\.[\w-]+)+$",
    re.I,
)

STOP_WORDS = {"the", "of", "at", "a", "an", "in", "and", "for", "inc", "llc"}
GENERIC_MSA_WORDS = {"muslim", "muslims", "student", "association", "msa", "mso", "union", "organization", "organisation", "society", "club", "group", "chapter", "islamic"}
STATUS_RANK = {"partner": 5, "talking": 4, "contacted": 3, "interested": 2, "not_for_us": 1, "new": 0}

# What a fit of 4 or 5 has to rest on: what the reasons and size say, not only the AI's number.
# A network gets 4 or 5 only when its page shows members ("500 dentists", any profession) or activity.
NETWORK_ACTIVE = re.compile(r"(?<![\d,])(?!(?:19|20)\d\d\b)\d[\d,]*\+?\s*(?!(?:years?|months?|weeks?|days?|hours?|minutes?|in|at|of|from|since|across|by|for|with|on)\b)"
                            r"(?:(?!(?:in|at|of|from|since|across|by|for|with|on)\b)[a-z-]+\s+){0,2}(?!(?:states|cities|countries|counties|locations|years)\b)[a-z]+s\b|members|chapters?|conference|gala|summit|events?|webinars?|meetups?|annual", re.I)
YOUNG_ADULTS = re.compile(r"young (professional|adult)|college|universit|campus|student|\bmsa\b|graduate|career|ages? \d+\s*(-|–|to)\s*([2-9]\d)", re.I)
YOUTH = re.compile(r"\byouth|\bteen|young (muslim|people)|\bmyc\b|\bmyn\b", re.I)
MSA_ACTIVE = re.compile(r"\d|member|follower|event|program|weekly|jumm?ah|iftar|halaq|activ|meeting|conference|service|dinner", re.I)
MSA_LARGE = re.compile(r"\d{3}|\d,\d{3}|\d+k\b|large(st)?|biggest|hundreds|thousands|oldest", re.I)


def fix_text(text: str) -> str:
    """Text as the organization wrote it: mojibake undone, the replacement character turned back into what it most likely
    was (an apostrophe inside or at the end of a word, a dash between spaces), spaces collapsed."""
    if re.search(r"â€|Ã.|Â", text):
        try:
            text = text.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            text = text.replace("â€™", "'").replace("â€“", "–").replace("â€”", "—").replace("Â", "")
    text = re.sub(r"(?<=\w)�(?=\w)", "'", text)  # Students�s, Women�s
    text = re.sub(r"(?<=s)�(?=\s)", "'", text)  # Students� Association
    text = re.sub(r"\s�+\s", " – ", text)  # ICWC � Islamic Center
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
    """The organization's own website (or a page on its campus site), not a social profile."""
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
    """A name without a bare acronym or a "City, ST" part next to it ("ICWC – Islamic Center of Williamson County",
    "Islamic Complex and Youth Center — Richardson, TX"), and the city when the name gave one."""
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
    text = re.sub(r"\bstudents?['’]?s?\b", "student", text)
    text = re.sub(r"\bm\.s\.a\.?", "msa", text)
    words = re.sub(r"[^a-z0-9 ]", " ", text.replace("'", "").replace("’", "")).split()
    return [word for word in words if word not in STOP_WORDS]


def site_identity(url: str) -> str:
    """The organization's own site, as one key: its host, plus the first path part on shared hosts (a campus groups
    platform, a social profile)."""
    if not is_url(url) or is_source_only(url):
        return ""
    host = _host(url)
    first = next((part for part in urlsplit(url).path.lower().split("/") if part), "")
    shared = is_social(url) or host.endswith(".edu") or re.search(r"campus(groups|labs)|presence\.io|weebly|wixsite|linktr\.ee", host)
    return f"{host}/{first}" if shared and first else host


def org_key(kind: str, state: str, name: str, school: str, website: str = "") -> Optional[str]:
    """One key per organization. An MSA is its school (or the school in its name, "UCLA MSA"); with neither, its own
    website; with none of these it is too vague to reach and has no key. A mosque is its name, cleaned."""
    if kind == "msa":
        school_words = name_words(school)
        core = [word for word in name_words(name) if word not in GENERIC_MSA_WORDS]
        words = school_words or core
        if not words:
            site = site_identity(website)
            return f"{kind}:{state}:site:{site}"[:200] if site else None
    else:
        words = name_words(name)
        if len(words) > 1 and words[-1] == state.lower():  # "MAS Youth Center of NJ"
            words = words[:-1]
    return f"{kind}:{state}:{''.join(words)[:120]}" if words else None


def legacy_key(kind: str, state: str, name: str, school: str) -> str:
    """The key rows were saved under before org_key: still looked up so a row saved then is found again."""
    words = school if kind == "msa" and school else name
    words = re.sub(r"\b(the|of|at)\b", " ", words.lower())
    return f"{kind}:{state}:{re.sub(r'[^a-z0-9]', '', words)[:120]}"


def checked_fit(kind: str, fit: int, why: str, size: str, school: str) -> int:
    """The AI's fit, capped where the reasons don't back it up. A mosque gets 5 only for young adults (college, young
    professionals, a university), 4 for youth programs, else at most 3. An MSA gets 4 or 5 only with signs of an active
    chapter, and 5 only with signs it is large."""
    if fit <= 3:
        return fit
    said = f"{why} {size}"
    if kind == "network":
        return fit if NETWORK_ACTIVE.search(said) else 3
    if kind == "mosque":
        if YOUNG_ADULTS.search(said) or school.strip():
            return fit
        return min(fit, 4) if YOUTH.search(said) else 3
    active, large = bool(MSA_ACTIVE.search(said)), bool(MSA_LARGE.search(said))
    if active and large:
        return fit
    return min(fit, 4) if active or large else 3


def city_from(state: str, *texts: str) -> str:
    """A city a name or a page title gives with the state ("— Richardson, TX", "| Orlando FL")."""
    for text in texts:
        _rest, city = _strip_parts(fix_text(text))
        if city:
            return city
        found = re.search(rf"(?:^|[|–—-]\s*|\bin\s+)([A-Z][a-z]+(?: [A-Z][a-z]+){{0,2}}),?\s+{state}\b", fix_text(text))
        if found:
            return found.group(1)
    return ""


# The one-off repair of rows saved before these rules.


@dataclass
class RowFix:
    id: int
    name: str
    changes: dict[str, tuple[str, str]] = field(default_factory=dict)  # field: (before, after)


@dataclass
class RepairPlan:
    fixes: list[RowFix] = field(default_factory=list)
    merges: list[tuple[int, list[int]]] = field(default_factory=list)  # kept id, ids folded into it and deleted
    vague: list[int] = field(default_factory=list)  # too vague to reach: deleted
    vague_kept: list[int] = field(default_factory=list)  # too vague, but you marked them: left alone
    total: int = 0

    def count(self, name: str) -> int:
        return sum(1 for fix in self.fixes if name in fix.changes)

    def summary(self) -> dict[str, int]:
        return {
            "rows": self.total,
            "rows_changed": len(self.fixes),
            "text_cleaned": sum(1 for fix in self.fixes if any(key in fix.changes for key in ("name", "school", "city_text", "size", "why"))),
            "contacts_removed": sum(1 for fix in self.fixes if "contact" in fix.changes and not fix.changes["contact"][1]),
            "contacts_replaced": sum(1 for fix in self.fixes if "contact" in fix.changes and fix.changes["contact"][0] and fix.changes["contact"][1]),
            "contacts_added": sum(1 for fix in self.fixes if "contact" in fix.changes and not fix.changes["contact"][0]),
            "cities_filled": self.count("city"),
            "fits_capped": self.count("fit"),
            "keys_changed": self.count("key"),
            "duplicate_groups": len(self.merges),
            "duplicates_deleted": sum(len(dropped) for _kept, dropped in self.merges),
            "vague_deleted": len(self.vague),
            "vague_kept_marked": len(self.vague_kept),
        }


def _cleaned(org: OutreachOrg, url_count: dict[str, int]) -> dict[str, str | int]:
    name, school, size, why = (fix_text(value) for value in (org.name, org.school, org.size, org.why))
    city = fix_text(org.city) or city_from(org.state, org.name, "" if is_source_only(org.url) else org.source_title)
    contact = best_contact(org.contact, org.url, url_count[org.url] == 1)
    return {
        "name": name, "school": school, "city": city, "size": size, "why": why, "contact": contact,
        "fit": checked_fit(org.kind, org.fit, why, size, school),
    }


def plan_repair(session: Session) -> RepairPlan:
    """What the repair would change, without changing anything."""
    orgs = list(session.exec(select(OutreachOrg).order_by(OutreachOrg.id)).all())
    plan = RepairPlan(total=len(orgs))
    url_count: dict[str, int] = defaultdict(int)
    for org in orgs:
        url_count[org.url] += 1
    cleaned = {org.id: _cleaned(org, url_count) for org in orgs}
    groups: dict[str, list[OutreachOrg]] = defaultdict(list)
    for org in orgs:
        new = cleaned[org.id]
        website = str(new["contact"]) if is_url(str(new["contact"])) else (org.url if url_count[org.url] == 1 else "")
        key = org_key(org.kind, org.state, str(new["name"]), str(new["school"]), website)
        if key is None:
            (plan.vague if org.status == "new" else plan.vague_kept).append(int(org.id or 0))
            continue
        groups[key].append(org)
    for key, members in groups.items():
        kept = max(members, key=lambda org: (STATUS_RANK.get(org.status, 0), bool(cleaned[org.id]["contact"]), int(cleaned[org.id]["fit"]), -int(org.id or 0)))
        others = [org for org in members if org is not kept]
        if others:
            plan.merges.append((int(kept.id or 0), [int(org.id or 0) for org in others]))
        merged = dict(cleaned[kept.id])
        for other in others:  # fill what the kept row lacks; the best-backed fit wins
            theirs = cleaned[other.id]
            for name in ("school", "city", "size", "why", "contact"):
                if not merged[name] and theirs[name]:
                    merged[name] = theirs[name]
            if int(theirs["fit"]) > int(merged["fit"]):
                merged["fit"], merged["why"] = theirs["fit"], theirs["why"] or merged["why"]
        merged["key"] = key
        if others:
            merged["seen"] = sum(org.seen for org in members)
        fix = RowFix(id=int(kept.id or 0), name=kept.name)
        for name, after in merged.items():
            before = getattr(kept, name)
            if before != after:
                fix.changes["city_text" if name == "city" and before else name] = (str(before), str(after))
        if fix.changes:
            plan.fixes.append(fix)
    return plan


def apply_repair(session: Session, plan: RepairPlan) -> None:
    """Carries out a plan from plan_repair: folds duplicates into the row kept (times found added up, the earliest found
    date kept), deletes the duplicates and the rows too vague to reach, and saves the cleaned fields."""
    by_id = {org.id: org for org in session.exec(select(OutreachOrg)).all()}
    for kept_id, dropped in plan.merges:
        kept = by_id[kept_id]
        for org_id in dropped:
            other = by_id[org_id]
            kept.found_at = min(kept.found_at, other.found_at)
            kept.last_seen_at = max(kept.last_seen_at, other.last_seen_at)
            retire(session, "organizations", org_id, kept_id)
            session.delete(other)
    for org_id in plan.vague:
        retire(session, "organizations", org_id)
        session.delete(by_id[org_id])
    session.flush()
    changed = [fix for fix in plan.fixes if fix.id in by_id]
    for fix in changed:  # keys move through a temporary one so two rows never hold the same key at once
        if "key" in fix.changes:
            by_id[fix.id].key = f"repair:{fix.id}"
            session.add(by_id[fix.id])
    session.flush()
    for fix in changed:
        org = by_id[fix.id]
        for name, (_before, after) in fix.changes.items():
            name = "city" if name == "city_text" else name
            setattr(org, name, int(after) if name in ("fit", "seen") else after)
        session.add(org)
    session.commit()
