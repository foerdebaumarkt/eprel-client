"""``python -m eprel_client``: the command ``eprel``."""

from .cli import main

# Guarded, so that importing the module -- as a tool that walks every module
# of the package does -- runs nothing.
if __name__ == "__main__":
    raise SystemExit(main())
