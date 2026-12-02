"""One-command demo: python demo.py"""
import sys

from wib.cli import main

sys.exit(main(["run", "--orders", "6", "--seed", "7", "--out", "demo-out"]))
