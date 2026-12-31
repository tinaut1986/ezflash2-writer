"""EZ-Flash II writer: USB writer, firmware, EZ-Flash II and original cartridges."""
__version__ = '0.7.10'       # the next release; a release build replaces it with its tag (ezflash2/_build.py)
CHANNEL = 'dev'             # 'release', 'beta' (a tag on an unmerged release/* branch) or 'dev' (not a release build)
try:
    from ._build import VERSION as __version__, CHANNEL  # noqa: F401  written by .github/workflows/build-release.yml
except ImportError:
    pass
