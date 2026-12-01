"""PyInstaller entry point; keep engine mode free of GUI initialization."""
import multiprocessing
from photorecipelab.desktop import main

if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
