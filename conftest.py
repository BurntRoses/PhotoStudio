"""Keep default API test storage disposable, separate from real photo workspaces."""
import os
from tempfile import TemporaryDirectory


def pytest_configure(config):
    if 'PRL_WORKSPACE' not in os.environ:
        workspace = TemporaryDirectory(prefix='photostudio-tests-')
        config._photostudio_test_workspace = workspace
        os.environ['PRL_WORKSPACE'] = workspace.name


def pytest_unconfigure(config):
    workspace = getattr(config, '_photostudio_test_workspace', None)
    if workspace is not None:
        os.environ.pop('PRL_WORKSPACE', None)
        workspace.cleanup()
