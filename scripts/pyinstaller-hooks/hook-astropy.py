"""PhotoStudio uses FITS I/O; plotting and Astropy's test suite are unnecessary."""
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

excludedimports = ['astropy.visualization']

datas = collect_data_files('astropy', excludes=['**/tests/**'])
datas += [(source,target) for source,target in collect_data_files('astropy',include_py_files=True)
          if source.endswith(('_parsetab.py','_lextab.py'))]
datas += copy_metadata('astropy') + copy_metadata('numpy')
# Constants/unit implementations are selected dynamically even by FITS I/O.
hiddenimports = collect_submodules('astropy', filter=lambda name: '.tests' not in name and not name.startswith('astropy.visualization'))
hiddenimports += ['numpy.lib.recfunctions']
