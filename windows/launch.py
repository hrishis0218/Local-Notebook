"""Entry point for the installed Windows application."""
import os
from pathlib import Path

os.environ["LOCAL_NOTEBOOK_WORKSPACE"] = str(Path(os.environ["LOCALAPPDATA"]) / "Local Notebook")
os.environ["HOST"] = "127.0.0.1"

from run import main

if __name__ == "__main__":
    main()
