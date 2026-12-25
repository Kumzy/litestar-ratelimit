"""Sphinx configuration."""

from importlib.metadata import version as package_version

project = "litestar-ratelimit"
author = "Julien Courtes"
copyright = "2026, Julien Courtes"
release = version = package_version("litestar-ratelimit")

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.githubpages",
    "sphinx.ext.intersphinx",
    "sphinx.ext.napoleon",
    "sphinx_copybutton",
    "sphinx_design",
]
exclude_patterns = ["_build", "superpowers"]

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "litestar": ("https://docs.litestar.dev/main", None),
}

autoclass_content = "both"
autodoc_member_order = "bysource"
autodoc_preserve_defaults = True
autodoc_typehints_format = "short"
python_maximum_signature_line_length = 80
python_use_unqualified_type_names = True
toc_object_entries_show_parents = "hide"

html_theme = "shibuya"
html_title = "litestar-ratelimit"
html_baseurl = "https://kumzy.github.io/litestar-ratelimit/"
html_context = {
    "source_type": "github",
    "source_user": "Kumzy",
    "source_repo": "litestar-ratelimit",
    "source_docs_path": "/docs/",
}
html_theme_options = {
    "accent_color": "amber",
    "github_url": "https://github.com/Kumzy/litestar-ratelimit",
}
