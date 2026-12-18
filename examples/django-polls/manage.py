#!/usr/bin/env python
"""Django management commands for the polls example."""

import os
import sys

from django.core.management import execute_from_command_line


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pollsite.settings")
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
