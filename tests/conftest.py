import os
import sys

# Let tests import the scripts one directory up (update_tracker.py, check_config.py, ...).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
