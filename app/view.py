"""Entry point: python app/view.py --dir shared --port 8765"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from davinciview.viewer import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
