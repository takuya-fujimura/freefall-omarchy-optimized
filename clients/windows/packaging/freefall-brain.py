#!python
"""freefall-brain on PATH: the bundled brain, `freefall.cli serve`, with the arguments as typed.

make_launcher.py wraps this in pip's launcher as bin\\freefall-brain.exe. It
used to be bin\\freefall-brain.cmd, which passed %* through cmd.exe: an
unquoted & | < > or ^ in an argument ran as a command.
"""

import sys

from freefall.cli import main

sys.exit(main(["serve", *sys.argv[1:]]))
