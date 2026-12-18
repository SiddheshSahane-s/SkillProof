"""Supported geographic scopes and Maharashtra -> Pune area directory."""

DEFAULT_STATE = "Maharashtra"
DEFAULT_DISTRICT = "Pune"

SUPPORTED_STATES = ("Maharashtra",)

DISTRICTS_BY_STATE = {
    "Maharashtra": ("Pune",),
}

PUNE_AREAS = (
    "Aundh",
    "Baner",
    "Bavdhan",
    "Camp",
    "Deccan Gymkhana",
    "Hadapsar",
    "Hinjewadi",
    "Katraj",
    "Kharadi",
    "Kothrud",
    "Pimpri-Chinchwad",
    "Shivajinagar",
    "Viman Nagar",
    "Wakad",
    "Warje",
)


def get_area_choices() -> list[tuple[str, str]]:
    """Return (value, label) tuples for Pune areas."""
    return [("", "Select Area (Pune)")] + [(area, area) for area in PUNE_AREAS]
