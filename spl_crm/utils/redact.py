"""Remove secrets from data before it is written to a log. Pure Python: no Frappe, no database.

Any key whose name contains one of SECRET_MARKERS (case-insensitive) has its value replaced,
at any depth inside dicts and lists. Used for Integration Request logs and raw payloads, so a
webhook key sent inside a request body (Google Ads sends one) never reaches the database.
"""

SECRET_MARKERS = (
	"secret",
	"token",
	"password",
	"api_key",
	"apikey",
	"crm_key",
	"google_key",
	"authorization",
	"signature",
)
MASK = "***"


def is_secret_key(key):
	name = str(key).lower().replace("-", "_")
	return any(marker in name for marker in SECRET_MARKERS)


def redact(value):
	"""Return a copy of `value` with every secret-looking key masked. Non-containers are returned as is."""
	if isinstance(value, dict):
		return {k: (MASK if is_secret_key(k) and v not in (None, "") else redact(v)) for k, v in value.items()}
	if isinstance(value, (list, tuple)):
		return [redact(v) for v in value]
	return value
