"""Public Extension."""

from __future__ import annotations

import re
import sys
import textwrap
from functools import partial
from typing import TYPE_CHECKING
from urllib.parse import unquote

import mdformat.plugins
from mdformat.renderer import DEFAULT_RENDERERS, RenderContext, RenderTreeNode

from ._helpers import ContextOptions, get_conf
from ._normalize_list import normalize_list as unbounded_normalize_list
from ._postprocess_inline import postprocess_list_wrap as _postprocess_list_wrap
from .mdit_plugins import (
    AMSMATH_BLOCK,
    DOLLARMATH_BLOCK,
    DOLLARMATH_BLOCK_LABEL,
    DOLLARMATH_INLINE,
    MKDOCSTRINGS_AUTOREFS_PREFIX,
    MKDOCSTRINGS_CROSSREFERENCE_PREFIX,
    MKDOCSTRINGS_HEADING_AUTOREFS_PREFIX,
    MKDOCSTRINGS_INJECTION_PREFIX,
    PYMD_ABBREVIATIONS_PREFIX,
    PYMD_BLOCKS_PREFIX,
    PYMD_CAPTIONS_PREFIX,
    PYMD_SNIPPET_PREFIX,
    PYTHON_MARKDOWN_ATTR_LIST_PREFIX,
    TEXMATH_BLOCK_EQNO,
    escape_deflist,
    material_admon_plugin,
    material_content_tabs_plugin,
    material_deflist_plugin,
    mkdocstrings_autorefs_plugin,
    mkdocstrings_crossreference_plugin,
    mkdocstrings_injection_plugin,
    pymd_abbreviations_plugin,
    pymd_admon_plugin,
    pymd_arithmatex_plugin,
    pymd_blocks_plugin,
    pymd_captions_plugin,
    pymd_snippet_plugin,
    python_markdown_attr_list_plugin,
    render_material_definition_body,
    render_material_definition_list,
    render_material_definition_term,
    spaced_url_link_plugin,
)

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from markdown_it import MarkdownIt
    from mdformat.renderer.typing import Postprocess, Render


def cli_is_ignore_missing_references(options: ContextOptions) -> bool:
    """user-specified flag to turn off bracket escaping when no link reference found.

    Addresses: https://github.com/KyleKing/mdformat-mkdocs/issues/19

    """
    return bool(get_conf(options, "ignore_missing_references")) or False


def cli_is_align_semantic_breaks_in_lists(options: ContextOptions) -> bool:
    """user-specified flag for toggling semantic breaks.

    - 3-spaces on subsequent lines in semantic numbered lists
    - and 2-spaces on subsequent bulleted items

    """
    return bool(get_conf(options, "align_semantic_breaks_in_lists")) or False


def cli_is_no_mkdocs_math(options: ContextOptions) -> bool:
    """user-specified flag to disable math/LaTeX rendering."""
    return bool(get_conf(options, "no_mkdocs_math")) or False


def add_cli_argument_group(group: argparse._ArgumentGroup) -> None:
    """Add options to the mdformat CLI.

    Stored in `mdit.options["mdformat"]["plugin"]["mkdocs"]`

    """
    group.add_argument(
        "--align-semantic-breaks-in-lists",
        action="store_const",
        const=True,
        help="If specified, align semantic indents in numbered and bulleted lists to the text",
    )
    group.add_argument(
        "--ignore-missing-references",
        action="store_const",
        const=True,
        help="If set, do not escape link references when no definition is found. This is required when references are dynamic, such as with python mkdocstrings",
    )
    group.add_argument(
        "--no-mkdocs-math",
        action="store_const",
        const=True,
        help="If set, disable math/LaTeX rendering (Arithmatex). By default, math is enabled.",
    )


MIN_RECURSION_LIMIT = 10_000
"""Building a SyntaxTreeNode from a deeply nested token stream (e.g. `maxNesting` raised
for deeply nested MkDocs lists) recurses past Python's default limit (1000)."""

REQUIRED_EXTENSIONS = ("gfm", "front_matters", "footnote")
"""Hard dependencies chained into `mkdocs` so `extensions={"mkdocs"}` alone is enough to
avoid corrupting MkDocs-supported syntax; mdformat's Python API otherwise never activates
an installed plugin unless its name is explicitly passed."""


def update_mdit(mdit: MarkdownIt) -> None:
    """Update the parser."""
    sys.setrecursionlimit(max(sys.getrecursionlimit(), MIN_RECURSION_LIMIT))
    active_extensions = mdit.options.setdefault("parser_extension", [])
    for name in REQUIRED_EXTENSIONS:
        plugin = mdformat.plugins.PARSER_EXTENSIONS[name]
        if plugin not in active_extensions:
            active_extensions.append(plugin)
            plugin.update_mdit(mdit)
    mdit.use(material_admon_plugin)
    if not cli_is_no_mkdocs_math(mdit.options):
        mdit.use(pymd_arithmatex_plugin)
    mdit.use(pymd_captions_plugin)
    mdit.use(pymd_blocks_plugin)
    mdit.use(material_content_tabs_plugin)
    mdit.use(material_deflist_plugin)
    mdit.use(mkdocstrings_autorefs_plugin)
    mdit.use(mkdocstrings_injection_plugin)
    mdit.use(pymd_abbreviations_plugin)
    mdit.use(pymd_admon_plugin)
    mdit.use(pymd_snippet_plugin)
    mdit.use(python_markdown_attr_list_plugin)
    mdit.use(spaced_url_link_plugin)

    if cli_is_ignore_missing_references(mdit.options):
        mdit.use(mkdocstrings_crossreference_plugin)


def _render_node_content(node: RenderTreeNode, context: RenderContext) -> str:  # ruff: ignore[unused-function-parameter]
    """Return node content without additional processing."""
    return node.content


def _render_math_inline(node: RenderTreeNode, context: RenderContext) -> str:  # ruff: ignore[unused-function-parameter]
    """Render inline math with original delimiters."""
    markup = node.markup
    content = node.content
    if markup == "$":
        return f"${content}$"
    if markup == "\\(":
        return f"\\({content}\\)"
    # Fallback
    return f"${content}$"


def _strip_blockquote_markers(content: str) -> str:
    """Strip blockquote markers from math block content.

    markdown-it includes "> " prefixes when block math appears inside blockquotes.
    """
    lines = content.split("\n")
    return "\n".join(
        line.removeprefix("> ") if line.startswith("> ") else line for line in lines
    )


def _split_math_block_content(content: str) -> tuple[str, str, str]:
    """Split math block content into (cleaned content, leading sep, trailing sep).

    A separator is a newline if the raw content already had whitespace on that
    side (safe to normalize, since that whitespace collapses the same way
    whether it's a space or a newline), and empty otherwise. Content with no
    surrounding whitespace (Issue #84) must not gain a separator: inserting
    one would change the math block's rendered text content, so the plugin's
    idempotency validation would fail.
    """
    unquoted = _strip_blockquote_markers(content)
    leading_sep = "\n" if unquoted[:1].isspace() else ""
    trailing_sep = "\n" if unquoted[-1:].isspace() else ""
    return unquoted.strip(), leading_sep, trailing_sep


def _render_math_block(node: RenderTreeNode, context: RenderContext) -> str:  # ruff: ignore[unused-function-parameter]
    """Render block math with original delimiters."""
    markup = node.markup
    cleaned_content, leading_sep, trailing_sep = _split_math_block_content(node.content)

    if markup == "\\[":
        return f"\\[{leading_sep}{cleaned_content}{trailing_sep}\\]"
    # "$$" and fallback
    return f"$${leading_sep}{cleaned_content}{trailing_sep}$$"


def _render_math_block_eqno(node: RenderTreeNode, context: RenderContext) -> str:  # ruff: ignore[unused-function-parameter]
    """Render block math with equation label."""
    markup = node.markup
    label = node.info
    cleaned_content, leading_sep, trailing_sep = _split_math_block_content(node.content)

    if markup == "\\[":
        return f"\\[{leading_sep}{cleaned_content}{trailing_sep}\\] ({label})"
    # "$$" and fallback
    return f"$${leading_sep}{cleaned_content}{trailing_sep}$$ ({label})"


def _render_amsmath(node: RenderTreeNode, context: RenderContext) -> str:  # ruff: ignore[unused-function-parameter]
    """Render amsmath environment."""
    # Content already includes \begin{} and \end{}
    return node.content


def _render_meta_content(node: RenderTreeNode, context: RenderContext) -> str:  # ruff: ignore[unused-function-parameter]
    """Return node content without additional processing."""
    return node.meta.get("content", "")


def _render_inline_content(node: RenderTreeNode, context: RenderContext) -> str:  # ruff: ignore[unused-function-parameter]
    """Render the node's inline content."""
    [inline] = node.children
    return inline.content


_ESCAPED_LINK_SPACED_URL = re.compile(r"\\\[([^\]]*)\\\]\(([^)]*[ ][^)]*)\)")
_PERCENT_ENCODED_URL_LINK = re.compile(r"\[([^\]]*)\]\(([^)]*%20[^)]*)\)")
_ANGLE_BRACKET_SPACED_URL_SOURCE = re.compile(r"\]\(<([^>]* [^>]*)>\)")
_UNBRACKETED_SPACED_URL_SOURCE = re.compile(r"\]\(([^<>()]*\s[^<>()]*)\)")


def _fix_links_with_spaced_urls(
    text: str,
    node: RenderTreeNode,
    context: RenderContext,  # ruff: ignore[unused-function-parameter]
) -> str:
    r"""Rewrite links with space-containing URLs to angle-bracket syntax.

    CommonMark requires link destinations with spaces to use angle brackets.
    Handles three cases:

    1. markdown-it fails to parse [text](url space) as a link and mdformat
       escapes the brackets — detects ``\\[text\\](url space)`` and rewrites to
       ``[text](<url space>)``. (Fallback for edge cases not caught by the
       spaced_url_link mdit rule.)
    2. markdown-it parses [text](<url space>) correctly but percent-encodes
       the space in the href — detects [text](url%20space) and restores to
       [text](<url space>) using the original source in node.content.
    3. The spaced_url_link mdit rule parses [text](url space) as a link with
       percent-encoded href — same rewrite as case 2, but source has no
       angle brackets so a separate pattern extracts the original URL.

    Addresses: https://github.com/KyleKing/mdformat-mkdocs/issues/80

    """
    text = _ESCAPED_LINK_SPACED_URL.sub(
        lambda m: f"[{m.group(1)}](<{m.group(2)}>)",
        text,
    )

    spaced_urls_from_source = {
        m.group(1) for m in _ANGLE_BRACKET_SPACED_URL_SOURCE.finditer(node.content)
    } | {m.group(1) for m in _UNBRACKETED_SPACED_URL_SOURCE.finditer(node.content)}
    if spaced_urls_from_source:

        def _restore_spaced_url(m: re.Match[str]) -> str:
            link_text, encoded_url = m.group(1), m.group(2)
            decoded_url = unquote(encoded_url)
            if decoded_url in spaced_urls_from_source:
                return f"[{link_text}](<{decoded_url}>)"
            return m.group(0)

        text = _PERCENT_ENCODED_URL_LINK.sub(_restore_spaced_url, text)

    return text


def _render_text(node: RenderTreeNode, context: RenderContext) -> str:
    r"""Re-escape dollar signs that mdformat core stripped.

    mdformat removes "unnecessary" backslash escapes (\$ -> $), but with math enabled
    those bare $ become math delimiters. Compares text content against the parent
    inline token (which preserves backslashes) to detect and restore the escapes.

    Related: https://github.com/KyleKing/mdformat-mkdocs/issues/77
    """
    default_renderer = DEFAULT_RENDERERS.get("text")
    if default_renderer is None:
        return node.content

    text = default_renderer(node, context)

    if cli_is_no_mkdocs_math(context.options):
        return text

    if node.parent and node.parent.type == "inline":
        parent_content = node.parent.content
        if "$" in text and r"\$" in parent_content:
            text = re.sub(r"(?<!\\)\$", r"\$", text)

    return text


def _render_heading_autoref(node: RenderTreeNode, context: RenderContext) -> str:
    """Render autorefs directly above a heading."""
    [*autorefs, heading] = node.children
    lines = [_render_meta_content(n_, context) for n_ in autorefs]
    lines.append(f"{heading.markup} {_render_inline_content(heading, context)}")
    return "\n".join(lines)


def _render_with_default_renderer(
    node: RenderTreeNode,
    context: RenderContext,
    syntax_type: str,
) -> str:
    """Attempt to render using the mdformat DEFAULT.

    Adapted from:
    https://github.com/hukkin/mdformat-gfm/blob/bd3c3392830fc4805d51582adcd1ae0d0630aed4/src/mdformat_gfm/plugin.py#L35-L46

    """
    text = DEFAULT_RENDERERS.get(syntax_type, _render_node_content)(node, context)
    for postprocessor in context.postprocessors.get(syntax_type, ()):
        text = postprocessor(text, node, context)
    return text


def _render_cross_reference(node: RenderTreeNode, context: RenderContext) -> str:
    """Render a MkDocs crossreference link."""
    if cli_is_ignore_missing_references(context.options):
        return _render_meta_content(node, context)
    # Default to treating the matched content as a link
    return _render_with_default_renderer(node, context, "link")


# Start: copied from mdformat-admon


def render_admon(node: RenderTreeNode, context: RenderContext) -> str:
    """Render a `RenderTreeNode` of type `admonition`."""
    prefix = node.markup.split(" ")[0]
    title = node.info.strip()
    title_line = f"{prefix} {title}"

    elements = [render for child in node.children if (render := child.render(context))]
    separator = "\n\n"

    # Then indent to either 3 or 4 based on the length of the prefix
    #   For reStructuredText, '..' should be indented 3-spaces
    #       While '!!!', , '...', '???', '???+', etc. are indented 4-spaces
    indent = " " * (min(len(prefix), 3) + 1)
    content = textwrap.indent(separator.join(elements), indent)

    return title_line + "\n" + content if content else title_line


def render_admon_title(
    node: RenderTreeNode,  # ruff: ignore[unused-function-parameter]
    context: RenderContext,  # ruff: ignore[unused-function-parameter]
) -> str:
    """Skip rendering the title when called from the `node.children`."""
    return ""


# End: copied from mdformat-admon


def add_extra_admon_newline(node: RenderTreeNode, context: RenderContext) -> str:
    """Return admonition with additional newline after the title for mkdocs."""
    result = render_admon(node, context)
    if "\n" not in result:
        return result
    title, *content = result.split("\n", maxsplit=1)
    return f"{title}\n\n{''.join(content)}"


def render_pymd_caption(node: RenderTreeNode, context: RenderContext) -> str:
    """Render caption with normalized format."""
    caption_type = node.info or "caption"
    attrs = node.meta.get("attrs")
    number = node.meta.get("number")
    rendered_content = "".join(
        child.render(context) for child in node.children[0].children
    )
    caption_number = f" | {number}" if number else ""
    caption_attrs = f"\n    {attrs}" if attrs else ""
    return f"/// {caption_type}{caption_number}{caption_attrs}\n{rendered_content}\n///"


def render_pymd_block(node: RenderTreeNode, context: RenderContext) -> str:
    """Render a generic pymdownx.blocks block, preserving option indentation."""
    header = f"{node.markup} {node.info}"
    options = node.meta.get("options")
    content = "\n\n".join(
        render for child in node.children if (render := child.render(context))
    )

    text = header
    if options:
        text += f"\n{options}"
    if content:
        text += f"\n\n{content}"
    return f"{text}\n{node.markup}"


# A mapping from syntax tree node type to a function that renders it.
# This can be used to overwrite renderer functions of existing syntax
# or add support for new syntax.
RENDERERS: Mapping[str, Render] = {
    "admonition": add_extra_admon_newline,
    "admonition_title": render_admon_title,
    "admonition_mkdocs": add_extra_admon_newline,
    "admonition_mkdocs_title": render_admon_title,
    "content_tab_mkdocs": add_extra_admon_newline,
    "content_tab_mkdocs_title": render_admon_title,
    "dd": render_material_definition_body,
    "dl": render_material_definition_list,
    "dt": render_material_definition_term,
    "text": _render_text,
    # Math support (from mdit-py-plugins)
    DOLLARMATH_INLINE: _render_math_inline,
    DOLLARMATH_BLOCK: _render_math_block,
    DOLLARMATH_BLOCK_LABEL: _render_math_block_eqno,
    TEXMATH_BLOCK_EQNO: _render_math_block_eqno,
    AMSMATH_BLOCK: _render_amsmath,
    # Other plugins
    PYMD_BLOCKS_PREFIX: render_pymd_block,
    PYMD_CAPTIONS_PREFIX: render_pymd_caption,
    MKDOCSTRINGS_AUTOREFS_PREFIX: _render_meta_content,
    MKDOCSTRINGS_CROSSREFERENCE_PREFIX: _render_cross_reference,
    MKDOCSTRINGS_INJECTION_PREFIX: _render_node_content,
    MKDOCSTRINGS_HEADING_AUTOREFS_PREFIX: _render_heading_autoref,
    PYMD_ABBREVIATIONS_PREFIX: _render_inline_content,
    PYMD_SNIPPET_PREFIX: _render_inline_content,
    PYTHON_MARKDOWN_ATTR_LIST_PREFIX: _render_meta_content,
}


if TYPE_CHECKING:
    normalize_list: Postprocess
    postprocess_inline: Postprocess
else:
    normalize_list = partial(
        unbounded_normalize_list,
        check_if_align_semantic_breaks_in_lists=cli_is_align_semantic_breaks_in_lists,
    )

    def postprocess_inline(
        text: str,
        node: RenderTreeNode,
        context: RenderContext,
    ) -> str:
        """Run all inline postprocessors in sequence."""
        text = _postprocess_list_wrap(text, node, context)
        return _fix_links_with_spaced_urls(text, node, context)


# A mapping from `RenderTreeNode.type` to a `Postprocess` that does
# postprocessing for the output of the `Render` function. Unlike
# `Render` funcs, `Postprocess` funcs are collaborative: any number of
# plugins can define a postprocessor for a syntax type and all of them
# will run in series.
POSTPROCESSORS: Mapping[str, Postprocess] = {
    "bullet_list": normalize_list,
    "inline": postprocess_inline,
    "ordered_list": normalize_list,
    "paragraph": escape_deflist,
}
