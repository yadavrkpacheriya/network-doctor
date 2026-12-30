# 9.182 (Rakesh, 31 Dec 04:00 "Both" after Qustodio screenshots).
#
# Category web filter + age presets for the family parental-control module. Qustodio does this
# by running a VPN on the kid's phone; ND does it ONE LAYER UP on the MikroTik, by blocking
# the category's domain list at the router. This is cheaper, battery-free on the phone, and
# cannot be bypassed by uninstalling anything.
#
# Categories are stock lists shipped with the app (add/remove via a chat tool). Age presets
# turn on a bundle of categories appropriate for an age band so Rakesh doesn't have to pick
# each one.

from __future__ import annotations

# ---- Category -> starter domain list ----------------------------------
# These are the obvious high-signal picks. Rakesh can add to each list in-app with
# `family_block_add_site` (existing) or supply his own via `family_blocks` (existing).

CATEGORIES: dict[str, list[str]] = {
    "adult": [
        "pornhub.com", "xvideos.com", "xnxx.com", "redtube.com", "youporn.com",
        "xhamster.com", "onlyfans.com", "chaturbate.com", "stripchat.com",
        "spankbang.com", "thothub.tv", "motherless.com", "livejasmin.com",
    ],
    "gambling": [
        "bet365.com", "parimatch.com", "stake.com", "1xbet.com", "melbet.com",
        "dafabet.com", "betway.com", "dream11.com", "mpl.live", "pokerbaazi.com",
        "rummycircle.com", "a23.com", "my11circle.com",
    ],
    "games": [
        "roblox.com", "fortnite.com", "epicgames.com", "minecraft.net",
        "pubgmobile.com", "freefire.com", "callofduty.com", "ea.com",
        "miniclip.com", "crazygames.com", "poki.com", "y8.com", "friv.com",
    ],
    "social": [
        "instagram.com", "tiktok.com", "snapchat.com", "facebook.com",
        "twitter.com", "x.com", "reddit.com", "tumblr.com", "pinterest.com",
        "discord.com", "telegram.org", "whatsapp.com",
    ],
    "video_long": [
        # long-form distractions (not all of YouTube - it's used for schoolwork)
        "netflix.com", "primevideo.com", "hotstar.com", "sonyliv.com",
        "zee5.com", "voot.com", "jiocinema.com", "aha.video",
    ],
    "torrent": [
        "1337x.to", "thepiratebay.org", "rarbg.to", "yts.mx", "limetorrents.cc",
        "torrentz2.eu", "kickasstorrents.to", "nyaa.si",
    ],
    "proxy_vpn": [
        # child cannot bypass the filter with a free VPN
        "hola.org", "windscribe.com", "nordvpn.com", "expressvpn.com",
        "surfshark.com", "protonvpn.com", "psiphon.ca",
        "freeproxy.world", "kproxy.com", "hidester.com", "cro-xy.com",
    ],
}

# Age presets - which categories to block for which age band.
# Values are the category keys above; everything else stays open.
AGE_PRESETS: dict[str, list[str]] = {
    "under_8":   ["adult", "gambling", "social", "video_long", "torrent", "proxy_vpn", "games"],
    "8_to_12":   ["adult", "gambling", "social", "torrent", "proxy_vpn"],
    "13_to_17":  ["adult", "gambling", "torrent", "proxy_vpn"],
    "none":      [],
}


def preset_categories(preset: str) -> list[str]:
    return list(AGE_PRESETS.get(preset or "none", []))


def category_domains(category: str) -> list[str]:
    return list(CATEGORIES.get(category or "", []))


def resolve_age_preset(age: int) -> str:
    """Suggest a preset from a stated age."""
    try:
        a = int(age or 0)
    except Exception:
        return "none"
    if a <= 0:    return "none"
    if a < 8:     return "under_8"
    if a <= 12:   return "8_to_12"
    if a <= 17:   return "13_to_17"
    return "none"


def all_blocked_domains(categories: list[str]) -> list[str]:
    """Flatten a list of category keys into the unique set of domains to block."""
    out: list[str] = []
    seen: set[str] = set()
    for c in categories or []:
        for d in category_domains(c):
            if d not in seen:
                seen.add(d); out.append(d)
    return out


def list_categories() -> list[str]:
    return list(CATEGORIES.keys())


def list_presets() -> list[str]:
    return list(AGE_PRESETS.keys())


# ---- Social-message keyword matching (Bundle B seed) -------------------
# Phone-agent 1.22.0 (separate release) will stream WhatsApp/Instagram/TikTok/Snap
# notification text to ND; the admin-side matcher below flags concerning messages.
# Keep this list TIGHT (false positives spam Rakesh). Multi-language because kids
# code-switch Hindi-English. Not a replacement for talking to the kid.

DEFAULT_SOCIAL_KEYWORDS: list[str] = [
    # English - self-harm / crisis
    "kill myself", "kms", "suicide", "suicidal", "end it all", "cutting myself",
    "want to die", "don't want to live", "no reason to live",
    # English - bullying
    "nobody likes me", "everyone hates me", "please stop bullying",
    "you're a loser", "kys", "go die",
    # English - predation / stranger danger
    "send nudes", "send pic", "send me a photo",
    "meet in person", "don't tell your parents",
    "keep it a secret", "our little secret",
    # English - substances
    "weed", "vape", "ganja", "charas",
    # Hindi/Hinglish
    "mar jaunga", "jeena nahi", "khud ko mar", "zindagi khatam",
]


def match_keywords(text: str, keywords: list[str] | None = None) -> list[str]:
    """Return every keyword found in `text` (case-insensitive). Empty list = not flagged."""
    kws = keywords if keywords is not None else DEFAULT_SOCIAL_KEYWORDS
    t = (text or "").lower()
    hits = []
    for k in kws:
        if not k: continue
        if k.lower() in t:
            hits.append(k)
    return hits
