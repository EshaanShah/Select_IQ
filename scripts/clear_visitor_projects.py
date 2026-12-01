#!/usr/bin/env python3
"""B-15 (#44): after the showcase, delete every visitor's culls and their photos.

Deletes each project a visitor's browser created (database rows, stored photographs, and
exports). Galleries created by the operator outside the web app are kept.

Stop the server first, so no analysis is running. Then, from the repository root:

  PYTHONPATH=backend/src backend/.venv/bin/python scripts/clear_visitor_projects.py         # count only
  PYTHONPATH=backend/src backend/.venv/bin/python scripts/clear_visitor_projects.py --yes   # delete
"""

import argparse
import sys

from selectiq.api.dependencies import get_project_service


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--yes", action="store_true", help="actually delete; without it, only count")
    args = parser.parse_args()

    service = get_project_service()
    if not args.yes:
        count = len(service.repository.visitor_project_ids())
        print(f"{count} visitor culls would be deleted. Run again with --yes to delete them.")
        return 0
    deleted = service.delete_visitor_projects()
    print(f"Deleted {len(deleted)} visitor culls and their photos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
