// The app's rules, mirrored for SQL. tests/test_warehouse_rules.py fails if these drift from logic/*.py.
// RULES-JSON-START
const RULES = {
  "MIN_VALID_PRICE": 50000,
  "MAX_VALID_PRICE": 50000000,
  "MIN_RENT": 1000,
  "MAX_RENT": 100000,
  "MIN_SAMPLE": 3,
  "MAX_AGE_DAYS": 90,
  "FRESH_DAYS": 2,
  "RECENT_DAYS": 7,
  "LEGACY_LAST_SEEN": "2026-01-18T01:57:25Z",
  "HOME": "\\b(apartment|flat|townhouse|house|cottage|duplex|simplex|penthouse|loft)\\b",
  "NOT_HOME": "\\b(commercial|industrial|office|retail|warehouse|farm|vacant land|room)\\b",
  "STUDIO": "\\b(studio|bachelor)\\b",
  "PROVINCES": ["gauteng", "western-cape", "kwazulu-natal", "eastern-cape", "free-state", "mpumalanga", "limpopo", "north-west", "northern-cape"]
};
// RULES-JSON-END

// SQL literal for a case-insensitive RE2 pattern (logic/rents.py uses re.I).
const re = (name) => `r'(?i)${RULES[name].replace(/\\\\/g, "\\")}'`;
// Size band exactly as logic/rents.py: bedrooms_of() then size_band(). NULL = unknown size.
function bandSql(bedrooms, title) {
  const b = `IF(${bedrooms} > 0, ${bedrooms}, IF(REGEXP_CONTAINS(${title}, ${re("STUDIO")}), 1.0, NULL))`;
  return `CASE WHEN ${b} IS NULL THEN NULL WHEN ${b} <= 1 THEN '1' WHEN ${b} < 3 THEN '2' ELSE '3' END`;
}
// suburb_key exactly as logic/location.py parse_location(): the slugs before the province segment.
function suburbKeySql(url) {
  const path = `REGEXP_EXTRACT(${url}, r'^https?://[^/]+(/[^?#]*)')`;
  const provinces = RULES.PROVINCES.join("|");
  return `REPLACE(REGEXP_EXTRACT(${path}, r'/([^/]+/[^/]+/(?:${provinces}))(?:/|$)'), '/', '|')`;
}
module.exports = { RULES, re, bandSql, suburbKeySql };
