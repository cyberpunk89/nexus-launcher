"""One reading of a config.toml switch, for the CLI's and the GUI's loaders."""


def as_bool(v, default: bool = True) -> bool:
    """`steam = "no"` is a truthy string; only real booleans, and the words
    1/true/yes/on (any case), count as on; 0/false/no/off as off."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() in ('1', 'true', 'yes', 'on')
    return default
