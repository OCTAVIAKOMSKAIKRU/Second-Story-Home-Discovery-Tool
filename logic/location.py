"""Listing location from the Property24 URL path.

The path carries the portal's own suburb / town / province slugs, e.g.
/for-sale/ferndale/randburg/gauteng/<suburb_id>/<listing_id>, which is more
reliable than tile CSS selectors and disambiguates suburb names that exist in
several towns (there is more than one Ferndale in South Africa).
"""
from urllib.parse import urlparse

PROVINCES = {
    "gauteng": "Gauteng", "western-cape": "Western Cape", "kwazulu-natal": "KwaZulu-Natal",
    "eastern-cape": "Eastern Cape", "free-state": "Free State", "mpumalanga": "Mpumalanga",
    "limpopo": "Limpopo", "north-west": "North West", "northern-cape": "Northern Cape",
}


def _title(slug):
    return " ".join(w.capitalize() for w in slug.replace("-", " ").split())


def parse_location(url):
    """Return dict(suburb, town, province, suburb_key) or None when the path has no province segment."""
    if not isinstance(url, str) or not url:
        return None
    parts = [p for p in urlparse(url).path.split("/") if p]
    for i, part in enumerate(parts):
        if part in PROVINCES and i >= 2:
            suburb_slug, town_slug = parts[i - 2], parts[i - 1]
            return dict(
                suburb=_title(suburb_slug),
                town=_title(town_slug),
                province=PROVINCES[part],
                suburb_key=f"{suburb_slug}|{town_slug}|{part}",
            )
    return None
