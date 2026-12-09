import sys
from pathlib import Path

from viziocontrol import updates
from viziocontrol.ui import main, verify_install

if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-install"]:
        verify_install()
    elif getattr(sys, "frozen", False) and len(sys.argv) == 4 and sys.argv[1] == "--apply-update":
        raise SystemExit(updates.apply_update(Path(sys.argv[2]), sys.argv[3]))
    else:
        main()
