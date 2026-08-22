from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"
TEMPLATES_DIR = PROJECT_ROOT / "templates"
LEARN_DIR = PROJECT_ROOT / "learn"
ARTICLES_DIR = LEARN_DIR / "articles"
LEARN_INDEX_PATH = LEARN_DIR / "index.json"
