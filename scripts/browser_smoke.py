"""Compatibility launcher for current HTTP-based workbench browser acceptance.

Use an isolated PRL_WORKSPACE. Screenshots and photos stay outside the repository.
Historical offline mock evidence can be reproduced from commit 5419934.
"""
from browser_acceptance import run


def main():
    run('workbench_controls_smoke.cjs', __doc__)


if __name__ == '__main__':
    main()
