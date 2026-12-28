"""Acceptance tests for spec 008: Mobile-friendly layout pass.

Covers document, stylesheet, and inline script contract criteria 1 through 8
from specs/008-mobile-friendly-layout-pass.md via GET / on the HTTP client fixture.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable

VOID_ELEMENTS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


@dataclass
class HtmlNode:
    tag: str
    attrs: dict[str, str | None]
    parent: HtmlNode | None = field(default=None, repr=False)
    children: list[HtmlNode] = field(default_factory=list, repr=False)
    text_parts: list[str] = field(default_factory=list, repr=False)

    @property
    def id(self) -> str | None:
        return self.attrs.get("id")

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class") or ""
        return set(raw.split())

    @property
    def raw_text(self) -> str:
        chunks = list(self.text_parts)
        for child in self.children:
            chunks.append(child.raw_text)
        return "".join(chunks)

    @property
    def normalized_text(self) -> str:
        parts: list[str] = []
        self._collect_visible_text(parts)
        return " ".join(" ".join(parts).split())

    def _collect_visible_text(self, out: list[str]) -> None:
        if self.tag in ("script", "style"):
            return
        if self.text_parts:
            out.append("".join(self.text_parts))
        for child in self.children:
            child._collect_visible_text(out)

    def descendants(self) -> list[HtmlNode]:
        result: list[HtmlNode] = []
        for child in self.children:
            result.append(child)
            result.extend(child.descendants())
        return result

    def ancestors(self) -> list[HtmlNode]:
        result: list[HtmlNode] = []
        cur = self.parent
        while cur is not None:
            result.append(cur)
            cur = cur.parent
        return result

    def find_all(
        self,
        tag: str | None = None,
        *,
        predicate: Callable[[HtmlNode], bool] | None = None,
    ) -> list[HtmlNode]:
        tag_lower = tag.lower() if tag is not None else None
        matches: list[HtmlNode] = []
        for node in self.descendants():
            if tag_lower is not None and node.tag != tag_lower:
                continue
            if predicate is not None and not predicate(node):
                continue
            matches.append(node)
        return matches

    def find_by_id(self, elem_id: str) -> HtmlNode | None:
        for node in self.descendants():
            if node.id == elem_id:
                return node
        return None


class _DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = HtmlNode(tag="#document", attrs={})
        self._stack: list[HtmlNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        self._auto_close_implicit(tag_lower)
        attr_dict: dict[str, str | None] = {}
        for k, v in attrs:
            attr_dict[k.lower()] = v
        node = HtmlNode(tag=tag_lower, attrs=attr_dict, parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if tag_lower not in VOID_ELEMENTS:
            self._stack.append(node)

    def _auto_close_implicit(self, new_tag: str) -> None:
        top = self._stack[-1].tag
        if new_tag == "option" and top == "option":
            self._stack.pop()
        elif new_tag == "li" and top == "li":
            self._stack.pop()
        elif new_tag in ("td", "th") and top in ("td", "th"):
            self._stack.pop()
        elif new_tag == "tr":
            if top in ("td", "th"):
                self._stack.pop()
                top = self._stack[-1].tag
            if top == "tr":
                self._stack.pop()
        elif new_tag in ("tbody", "thead", "tfoot"):
            while self._stack[-1].tag in ("td", "th", "tr", "thead", "tbody", "tfoot"):
                self._stack.pop()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        attr_dict: dict[str, str | None] = {}
        for k, v in attrs:
            attr_dict[k.lower()] = v
        node = HtmlNode(tag=tag_lower, attrs=attr_dict, parent=self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in VOID_ELEMENTS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag_lower:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].text_parts.append(data)


def _parse_index(client) -> tuple[HtmlNode, str, str]:
    resp = client.get("/")
    assert resp.status_code == 200, resp.text
    assert "text/html" in resp.headers.get("content-type", "").lower()
    parser = _DomBuilder()
    parser.feed(resp.text)
    parser.close()
    doc = parser.root
    css_text = "\n".join(node.raw_text for node in doc.find_all("style"))
    js_text = "\n".join(node.raw_text for node in doc.find_all("script"))
    return doc, css_text, js_text


# ---------------------------------------------------------------------------
# Minimal CSS rule & selector helpers (balanced braces, cascade-aware)
# ---------------------------------------------------------------------------


@dataclass
class CssRule:
    selector: str
    declarations: list[tuple[str, str, bool]]  # (prop, value_without_important, important)
    order: int


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def _split_css_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    paren = 0
    bracket = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(text):
                i += 1
                cur.append(text[i])
            elif ch == quote:
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
                cur.append(ch)
            elif ch == "(":
                paren += 1
                cur.append(ch)
            elif ch == ")":
                paren = max(0, paren - 1)
                cur.append(ch)
            elif ch == "[":
                bracket += 1
                cur.append(ch)
            elif ch == "]":
                bracket = max(0, bracket - 1)
                cur.append(ch)
            elif ch == sep and paren == 0 and bracket == 0:
                parts.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _split_css_whitespace(value: str) -> list[str]:
    tokens: list[str] = []
    cur: list[str] = []
    paren = 0
    quote: str | None = None
    i = 0
    while i < len(value):
        ch = value[i]
        if quote is not None:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(value):
                i += 1
                cur.append(value[i])
            elif ch == quote:
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
                cur.append(ch)
            elif ch == "(":
                paren += 1
                cur.append(ch)
            elif ch == ")":
                paren = max(0, paren - 1)
                cur.append(ch)
            elif ch.isspace() and paren == 0:
                if cur:
                    tokens.append("".join(cur))
                    cur = []
            else:
                cur.append(ch)
        i += 1
    if cur:
        tokens.append("".join(cur))
    return tokens


def _iter_css_blocks(css: str) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    n = len(css)
    i = 0
    prelude_start = 0
    quote: str | None = None
    while i < n:
        ch = css[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "{":
            prelude = css[prelude_start:i].strip()
            depth = 1
            j = i + 1
            inner_quote: str | None = None
            while j < n and depth > 0:
                c = css[j]
                if inner_quote is not None:
                    if c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c == inner_quote:
                        inner_quote = None
                else:
                    if c in ("'", '"'):
                        inner_quote = c
                    elif c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                j += 1
            body = css[i + 1 : j - 1]
            blocks.append((prelude, body))
            i = j
            prelude_start = i
            continue
        if ch == ";" and css[prelude_start:i].lstrip().startswith("@"):
            prelude_start = i + 1
        i += 1
    return blocks


def _expand_shorthand(prop: str, val: str) -> list[tuple[str, str]]:
    if prop in ("padding", "margin", "inset"):
        tokens = _split_css_whitespace(val)
        if not tokens:
            return []
        if len(tokens) == 1:
            t, r, b, left = tokens[0], tokens[0], tokens[0], tokens[0]
        elif len(tokens) == 2:
            t, r, b, left = tokens[0], tokens[1], tokens[0], tokens[1]
        elif len(tokens) == 3:
            t, r, b, left = tokens[0], tokens[1], tokens[2], tokens[1]
        else:
            t, r, b, left = tokens[0], tokens[1], tokens[2], tokens[3]
        if prop == "inset":
            return [("top", t), ("right", r), ("bottom", b), ("left", left)]
        return [
            (f"{prop}-top", t),
            (f"{prop}-right", r),
            (f"{prop}-bottom", b),
            (f"{prop}-left", left),
        ]
    if prop == "overflow":
        tokens = _split_css_whitespace(val)
        if len(tokens) == 1:
            return [("overflow", val), ("overflow-x", tokens[0]), ("overflow-y", tokens[0])]
        if len(tokens) >= 2:
            return [("overflow", val), ("overflow-x", tokens[0]), ("overflow-y", tokens[1])]
    return [(prop, val)]


def _parse_declarations(body: str) -> list[tuple[str, str, bool]]:
    decls: list[tuple[str, str, bool]] = []
    for raw in _split_css_top_level(body, ";"):
        item = raw.strip()
        if not item or ":" not in item:
            continue
        prop, val = item.split(":", 1)
        prop_clean = prop.strip().lower()
        val_clean = val.strip()
        important = False
        imp_match = re.search(r"\s*!important\s*$", val_clean, flags=re.IGNORECASE)
        if imp_match:
            important = True
            val_clean = val_clean[: imp_match.start()].strip()
        decls.append((prop_clean, val_clean, important))
        for exp_prop, exp_val in _expand_shorthand(prop_clean, val_clean):
            if exp_prop != prop_clean:
                decls.append((exp_prop, exp_val, important))
    return decls


@dataclass
class ParsedStylesheet:
    base_rules: list[CssRule]
    mobile_639_rules: list[CssRule]
    min_640_rules: list[CssRule]
    print_rules: list[CssRule]


def _parse_stylesheet(css_raw: str) -> ParsedStylesheet:
    cleaned = _strip_css_comments(css_raw)
    base_rules: list[CssRule] = []
    mobile_639_rules: list[CssRule] = []
    min_640_rules: list[CssRule] = []
    print_rules: list[CssRule] = []
    order = 0

    def add_rules(target: list[CssRule], selector_group: str, body: str) -> None:
        nonlocal order
        decls = _parse_declarations(body)
        for sel in _split_css_top_level(selector_group, ","):
            sel_clean = " ".join(sel.split())
            if sel_clean:
                target.append(CssRule(selector=sel_clean, declarations=decls, order=order))
                order += 1

    for prelude, body in _iter_css_blocks(cleaned):
        if prelude.lower().startswith("@media"):
            is_mobile_639 = bool(
                re.search(r"\(\s*max-width\s*:\s*639px\s*\)", prelude, flags=re.IGNORECASE)
            )
            is_min_640 = bool(
                re.search(r"\(\s*min-width\s*:\s*640px\s*\)", prelude, flags=re.IGNORECASE)
            )
            is_print = bool(re.search(r"\bprint\b", prelude, flags=re.IGNORECASE))
            for sub_prelude, sub_body in _iter_css_blocks(body):
                if sub_prelude.startswith("@"):
                    continue
                if is_mobile_639:
                    add_rules(mobile_639_rules, sub_prelude, sub_body)
                if is_min_640:
                    add_rules(min_640_rules, sub_prelude, sub_body)
                if is_print:
                    add_rules(print_rules, sub_prelude, sub_body)
        elif prelude.startswith("@"):
            continue
        else:
            add_rules(base_rules, prelude, body)

    return ParsedStylesheet(
        base_rules=base_rules,
        mobile_639_rules=mobile_639_rules,
        min_640_rules=min_640_rules,
        print_rules=print_rules,
    )


def _split_pseudo_element(selector: str) -> tuple[str, str | None]:
    sel = selector.strip()
    m = re.search(r"(?:::|:)(before|after)\s*$", sel, flags=re.IGNORECASE)
    if m:
        return sel[: m.start()].strip(), m.group(1).lower()
    if re.search(r"::[a-zA-Z0-9_-]+\s*$", sel):
        return sel, "other"
    return sel, None


def _tokenize_selector_chain(selector: str) -> list[tuple[str | None, str]]:
    chain: list[tuple[str | None, str]] = []
    cur: list[str] = []
    pending_comb: str | None = None
    paren = 0
    bracket = 0
    quote: str | None = None
    i = 0
    n = len(selector)
    while i < n:
        ch = selector[i]
        if quote is not None:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                cur.append(selector[i])
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            cur.append(ch)
            i += 1
            continue
        if ch == "(":
            paren += 1
            cur.append(ch)
            i += 1
            continue
        if ch == ")":
            paren = max(0, paren - 1)
            cur.append(ch)
            i += 1
            continue
        if ch == "[":
            bracket += 1
            cur.append(ch)
            i += 1
            continue
        if ch == "]":
            bracket = max(0, bracket - 1)
            cur.append(ch)
            i += 1
            continue
        if paren == 0 and bracket == 0 and (ch.isspace() or ch in (">", "+", "~")):
            if cur:
                chain.append((pending_comb, "".join(cur)))
                cur = []
                pending_comb = None
            sep_chars: list[str] = []
            while i < n and (selector[i].isspace() or selector[i] in (">", "+", "~")):
                sep_chars.append(selector[i])
                i += 1
            sep_str = "".join(sep_chars)
            if ">" in sep_str:
                pending_comb = ">"
            elif "+" in sep_str:
                pending_comb = "+"
            elif "~" in sep_str:
                pending_comb = "~"
            elif chain:
                pending_comb = " "
            continue
        cur.append(ch)
        i += 1
    if cur:
        chain.append((pending_comb, "".join(cur)))
    return chain


def _match_attr_selector(expr: str, node: HtmlNode) -> bool:
    inner = expr.strip()
    if not inner:
        return False
    m = re.match(r"^([a-zA-Z0-9_:-]+)\s*(?:([~|^$*]?=)\s*(.*))?$", inner, flags=re.DOTALL)
    if not m:
        return False
    attr_name = m.group(1).lower()
    op = m.group(2)
    rest = (m.group(3) or "").strip()
    if op is None:
        return attr_name in node.attrs
    if attr_name not in node.attrs:
        return False
    actual = node.attrs.get(attr_name) or ""
    case_insensitive = attr_name == "type"
    flag_match = re.search(r"\s+([isIS])$", rest)
    if flag_match and rest[: flag_match.start()].strip()[:1] in ("'", '"'):
        case_insensitive = flag_match.group(1).lower() == "i"
        rest = rest[: flag_match.start()].strip()
    if len(rest) >= 2 and rest[0] in ("'", '"') and rest[-1] == rest[0]:
        expected = rest[1:-1]
    else:
        expected = rest
    if case_insensitive:
        actual = actual.lower()
        expected = expected.lower()
    if op == "=":
        return actual == expected
    if op == "~=":
        return bool(expected) and expected in actual.split()
    if op == "|=":
        return actual == expected or actual.startswith(f"{expected}-")
    if op == "^=":
        return bool(expected) and actual.startswith(expected)
    if op == "$=":
        return bool(expected) and actual.endswith(expected)
    if op == "*=":
        return bool(expected) and expected in actual
    return False


def _match_compound(
    compound: str,
    node: HtmlNode,
    scope_node: HtmlNode | None = None,
) -> bool:
    i = 0
    n = len(compound)
    if i < n and (compound[i] == "*" or compound[i].isalnum() or compound[i] in ("_", "-")):
        start = i
        if compound[i] == "*":
            i += 1
        else:
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
        tag_sel = compound[start:i].lower()
        if tag_sel != "*" and node.tag != tag_sel:
            return False
    while i < n:
        ch = compound[i]
        if ch == "#":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            if node.id != compound[start:i]:
                return False
        elif ch == ".":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            if compound[start:i] not in node.classes:
                return False
        elif ch == "[":
            j = i + 1
            quote: str | None = None
            while j < n:
                c = compound[j]
                if quote is not None:
                    if c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c == quote:
                        quote = None
                elif c in ("'", '"'):
                    quote = c
                elif c == "]":
                    break
                j += 1
            if not _match_attr_selector(compound[i + 1 : j], node):
                return False
            i = j + 1
        elif ch == ":":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            pseudo_name = compound[start:i].lower()
            if i < n and compound[i] == "(":
                depth = 1
                j = i + 1
                quote = None
                while j < n and depth > 0:
                    c = compound[j]
                    if quote is not None:
                        if c == "\\" and j + 1 < n:
                            j += 2
                            continue
                        if c == quote:
                            quote = None
                    elif c in ("'", '"'):
                        quote = c
                    elif c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                    j += 1
                arg = compound[i + 1 : j - 1]
                i = j
                sub_sels = [s.strip() for s in _split_css_top_level(arg, ",") if s.strip()]
                if pseudo_name == "not":
                    if any(_selector_matches(s, node, scope_node) for s in sub_sels):
                        return False
                elif pseudo_name in ("is", "where", "-webkit-any", "matches"):
                    if not any(_selector_matches(s, node, scope_node) for s in sub_sels):
                        return False
                elif pseudo_name == "has":
                    descendants = node.descendants()
                    matched_has = False
                    for s in sub_sels:
                        scoped = f":scope {s}"
                        if any(_selector_matches(scoped, d, scope_node=node) for d in descendants):
                            matched_has = True
                            break
                    if not matched_has:
                        return False
                else:
                    return False
            else:
                if pseudo_name == "scope":
                    if node is not scope_node:
                        return False
                elif pseudo_name == "root":
                    if node.tag != "html":
                        return False
                elif pseudo_name == "first-child":
                    if node.parent is None or not node.parent.children:
                        return False
                    if node.parent.children[0] is not node:
                        return False
                elif pseudo_name == "last-child":
                    if node.parent is None or not node.parent.children:
                        return False
                    if node.parent.children[-1] is not node:
                        return False
                elif pseudo_name == "empty":
                    if node.children or node.raw_text.strip():
                        return False
                else:
                    return False
        else:
            return False
    return True


def _match_chain(
    chain: list[tuple[str | None, str]],
    idx: int,
    node: HtmlNode,
    scope_node: HtmlNode | None,
) -> bool:
    comb, compound = chain[idx]
    if not _match_compound(compound, node, scope_node):
        return False
    if idx == 0:
        return comb is None
    prev_comb = comb
    if prev_comb == " ":
        return any(_match_chain(chain, idx - 1, anc, scope_node) for anc in node.ancestors())
    if prev_comb == ">":
        return node.parent is not None and _match_chain(chain, idx - 1, node.parent, scope_node)
    if prev_comb in ("+", "~"):
        if node.parent is None:
            return False
        siblings = node.parent.children
        try:
            pos = siblings.index(node)
        except ValueError:
            return False
        if pos == 0:
            return False
        if prev_comb == "+":
            return _match_chain(chain, idx - 1, siblings[pos - 1], scope_node)
        return any(_match_chain(chain, idx - 1, siblings[k], scope_node) for k in range(pos))
    return False


def _selector_matches(
    selector: str,
    node: HtmlNode,
    scope_node: HtmlNode | None = None,
) -> bool:
    chain = _tokenize_selector_chain(selector)
    if not chain:
        return False
    return _match_chain(chain, len(chain) - 1, node, scope_node)


def _selector_specificity(selector: str) -> tuple[int, int, int]:
    base_sel, pseudo = _split_pseudo_element(selector)
    a, b, c = 0, 0, (1 if pseudo in ("before", "after") else 0)
    for _, compound in _tokenize_selector_chain(base_sel):
        ca, cb, cc = _compound_specificity(compound)
        a += ca
        b += cb
        c += cc
    return (a, b, c)


def _compound_specificity(compound: str) -> tuple[int, int, int]:
    a = b = c = 0
    i = 0
    n = len(compound)
    if i < n and (compound[i] == "*" or compound[i].isalnum() or compound[i] in ("_", "-")):
        if compound[i] == "*":
            i += 1
        else:
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            c += 1
    while i < n:
        ch = compound[i]
        if ch == "#":
            a += 1
            i += 1
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
        elif ch == ".":
            b += 1
            i += 1
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
        elif ch == "[":
            b += 1
            j = i + 1
            quote: str | None = None
            while j < n:
                ch2 = compound[j]
                if quote is not None:
                    if ch2 == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if ch2 == quote:
                        quote = None
                elif ch2 in ("'", '"'):
                    quote = ch2
                elif ch2 == "]":
                    break
                j += 1
            i = j + 1
        elif ch == ":":
            i += 1
            start = i
            while i < n and (compound[i].isalnum() or compound[i] in ("_", "-")):
                i += 1
            pname = compound[start:i].lower()
            if i < n and compound[i] == "(":
                depth = 1
                j = i + 1
                quote = None
                while j < n and depth > 0:
                    ch2 = compound[j]
                    if quote is not None:
                        if ch2 == "\\" and j + 1 < n:
                            j += 2
                            continue
                        if ch2 == quote:
                            quote = None
                    elif ch2 in ("'", '"'):
                        quote = ch2
                    elif ch2 == "(":
                        depth += 1
                    elif ch2 == ")":
                        depth -= 1
                    j += 1
                arg = compound[i + 1 : j - 1]
                i = j
                if pname == "where":
                    continue
                if pname in ("is", "not", "has", "-webkit-any", "matches"):
                    subs = [s.strip() for s in _split_css_top_level(arg, ",") if s.strip()]
                    if subs:
                        sa, sb, sc = max(_selector_specificity(s) for s in subs)
                        a += sa
                        b += sb
                        c += sc
                else:
                    b += 1
            else:
                b += 1
        else:
            i += 1
    return (a, b, c)


def _compute_styles(
    node: HtmlNode,
    rules: list[CssRule],
    *,
    pseudo: str | None = None,
    include_inline: bool = False,
) -> dict[str, str]:
    winners: dict[str, tuple[tuple[int, int, int, int, int, int], str]] = {}
    for rule in rules:
        base_sel, rule_pseudo = _split_pseudo_element(rule.selector)
        if rule_pseudo != pseudo:
            continue
        if not base_sel or not _selector_matches(base_sel, node):
            continue
        spec_a, spec_b, spec_c = _selector_specificity(rule.selector)
        for decl_idx, (prop, val, important) in enumerate(rule.declarations):
            prio = (1 if important else 0, spec_a, spec_b, spec_c, rule.order, decl_idx)
            prev = winners.get(prop)
            if prev is None or prio >= prev[0]:
                winners[prop] = (prio, val)
    if include_inline and pseudo is None and node.attrs.get("style"):
        for decl_idx, (prop, val, important) in enumerate(
            _parse_declarations(node.attrs["style"] or "")
        ):
            prio = (1 if important else 0, 1000, 0, 0, 10**9, decl_idx)
            prev = winners.get(prop)
            if prev is None or prio >= prev[0]:
                winners[prop] = (prio, val)
    return {prop: entry[1] for prop, entry in winners.items()}


def _css_length_px(val: str | None) -> float | None:
    if val is None:
        return None
    s = val.strip().lower()
    if s == "0":
        return 0.0
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*(px|rem|em)$", s)
    if m:
        num = float(m.group(1))
        unit = m.group(2)
        return num if unit == "px" else num * 16.0

    def _replace_env(match: re.Match[str]) -> str:
        inner = match.group(1)
        parts = _split_css_top_level(inner, ",")
        return parts[1].strip() if len(parts) >= 2 else "0px"

    if s.startswith("calc(") and s.endswith(")"):
        expr = s[5:-1].strip()
        while "env(" in expr:
            new_expr = re.sub(r"env\(([^()]*)\)", _replace_env, expr)
            if new_expr == expr:
                break
            expr = new_expr
        tokens = re.findall(r"([+-]?)\s*(\d+(?:\.\d+)?)\s*(px|rem|em)?", expr)
        if tokens:
            total = 0.0
            for sign, num_s, unit in tokens:
                mult = -1.0 if sign == "-" else 1.0
                num = float(num_s)
                if unit in ("rem", "em"):
                    total += mult * num * 16.0
                elif unit == "px" or num == 0.0:
                    total += mult * num
                else:
                    return None
            return total
    return None


def _build_chain(*specs: tuple[str, dict[str, str | None]]) -> HtmlNode:
    """Create a parent->child chain of synthetic HtmlNodes and return the leaf."""
    root = HtmlNode(tag="html", attrs={})
    cur = root
    for tag, attrs in specs:
        child = HtmlNode(tag=tag, attrs=dict(attrs), parent=cur)
        cur.children.append(child)
        cur = child
    return cur


# ---------------------------------------------------------------------------
# JavaScript function & call-graph inspection helpers
# ---------------------------------------------------------------------------


def _skip_js_template(js: str, start_after_tick: int) -> int:
    i = start_after_tick
    n = len(js)
    while i < n:
        ch = js[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "`":
            return i + 1
        if ch == "$" and i + 1 < n and js[i + 1] == "{":
            i = _skip_js_brace_block(js, i + 1)
            continue
        i += 1
    return n


def _skip_js_brace_block(js: str, open_brace_idx: int) -> int:
    assert js[open_brace_idx] == "{"
    depth = 1
    i = open_brace_idx + 1
    n = len(js)
    prev_sig = "{"
    while i < n and depth > 0:
        ch = js[i]
        if ch == "/" and i + 1 < n and js[i + 1] == "/":
            nl = js.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "/" and i + 1 < n and js[i + 1] == "*":
            end_c = js.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if js[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if js[i] == quote:
                    i += 1
                    break
                i += 1
            prev_sig = quote
            continue
        if ch == "`":
            i = _skip_js_template(js, i + 1)
            prev_sig = "`"
            continue
        if ch == "/" and prev_sig in ("=", "(", "[", ",", ":", ";", "!", "&", "|", "?", "{", "}"):
            j = i + 1
            in_class = False
            while j < n and js[j] != "\n":
                if js[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if js[j] == "[":
                    in_class = True
                elif js[j] == "]":
                    in_class = False
                elif js[j] == "/" and not in_class:
                    j += 1
                    while j < n and js[j].isalpha():
                        j += 1
                    i = j
                    prev_sig = "/"
                    break
                j += 1
            else:
                i += 1
            continue
        if ch == "{":
            depth += 1
            prev_sig = "{"
        elif ch == "}":
            depth -= 1
            prev_sig = "}"
        elif not ch.isspace():
            prev_sig = ch
        i += 1
    return i


def _extract_js_functions(js: str) -> dict[str, str]:
    funcs: dict[str, str] = {}
    params_re = r"(?:\([^)]*\)|[^)])*"
    patterns = [
        re.compile(
            rf"\b(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\({params_re}\)\s*\{{",
        ),
        re.compile(
            rf"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"
            rf"(?:async\s+)?(?:function\s*\({params_re}\)|(?:\({params_re}\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>)\s*\{{"
        ),
    ]
    for pat in patterns:
        for m in pat.finditer(js):
            name = m.group(1)
            brace_idx = m.end() - 1
            end_idx = _skip_js_brace_block(js, brace_idx)
            funcs[name] = js[m.start() : end_idx]
    return funcs


def _extract_js_constants(js: str) -> dict[str, str]:
    consts: dict[str, str] = {}
    for m in re.finditer(
        r"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*([^;]{1,600})",
        js,
    ):
        name = m.group(1)
        val = m.group(2).strip()
        if not val.startswith("function") and "=>" not in val:
            consts[name] = val
    return consts


def _reachable_js_source(
    funcs: dict[str, str],
    consts: dict[str, str],
    roots: list[str],
    *,
    max_depth: int = 3,
) -> str:
    visited: list[str] = []
    seen: set[str] = set()
    frontier = [r for r in roots if r in funcs]
    for _ in range(max_depth + 1):
        next_frontier: list[str] = []
        for fn in frontier:
            if fn in seen:
                continue
            seen.add(fn)
            body = funcs[fn]
            visited.append(body)
            for cand in funcs:
                if cand not in seen and re.search(rf"\b{re.escape(cand)}\s*\(", body):
                    next_frontier.append(cand)
        frontier = next_frontier
        if not frontier:
            break
    combined = "\n".join(visited)
    extra_consts: list[str] = []
    for cname, cval in consts.items():
        if re.search(rf"\b{re.escape(cname)}\b", combined):
            extra_consts.append(f"{cname} = {cval}")
    if extra_consts:
        combined = combined + "\n" + "\n".join(extra_consts)
    return combined


def _extract_data_labels_from_js(src: str) -> tuple[set[str], bool]:
    """Return (explicit_data_labels, has_dynamic_data_label)."""
    labels: set[str] = set()
    for m in re.finditer(r"""data-label\s*=\s*\\?["']([^"'\\$]+)\\?["']""", src):
        labels.add(m.group(1))
    for m in re.finditer(
        r"""setAttribute\(\s*["']data-label["']\s*,\s*["']([^"']+)["']\s*\)""", src
    ):
        labels.add(m.group(1))
    for m in re.finditer(r"""\.dataset\.label\s*=\s*["']([^"']+)["']""", src):
        labels.add(m.group(1))
    has_dynamic = bool(
        re.search(r"""data-label\s*=\s*\\?["']?\$\{""", src)
        or re.search(r"""setAttribute\(\s*["']data-label["']\s*,\s*(?!["'])""", src)
        or re.search(r"""\.dataset\.label\s*=\s*(?!["'])""", src)
    )
    return labels, has_dynamic


def _strip_js_comments(js: str) -> str:
    out: list[str] = []
    i = 0
    n = len(js)
    while i < n:
        ch = js[i]
        if ch == "/" and i + 1 < n and js[i + 1] == "/":
            nl = js.find("\n", i + 2)
            if nl == -1:
                break
            out.append("\n")
            i = nl + 1
            continue
        if ch == "/" and i + 1 < n and js[i + 1] == "*":
            end_c = js.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(js[i])
                if js[i] == "\\" and i + 1 < n:
                    i += 1
                    out.append(js[i])
                elif js[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Acceptance tests for Criteria 1 through 8
# ---------------------------------------------------------------------------


def test_ac1_mobile_bottom_nav_structure_and_buttons(client):
    """AC 1: #app has #mobile-bottom-nav with Home, Spending, Net Worth, Retirement, and More."""
    doc, _, _ = _parse_index(client)
    app = doc.find_by_id("app")
    assert app is not None, "Expected #app container in GET /"

    nav = app.find_by_id("mobile-bottom-nav")
    assert nav is not None, "Expected #mobile-bottom-nav inside #app"
    assert nav.tag == "nav", f"Expected <nav id='mobile-bottom-nav'>, got <{nav.tag}>"
    assert "mobile-bottom-nav" in nav.classes
    assert nav.attrs.get("aria-label") == "Primary navigation"

    buttons = nav.find_all("button")
    assert len(buttons) == 5, f"Expected 5 buttons in #mobile-bottom-nav, got {len(buttons)}"

    expected_primary = [
        ("home", "Home"),
        ("spending", "Spending"),
        ("networth", "Net Worth"),
        ("retirement", "Retirement"),
    ]
    for idx, (tab_key, label_text) in enumerate(expected_primary):
        btn = buttons[idx]
        assert btn.attrs.get("type") == "button", f"Button {idx} must have type='button'"
        assert btn.attrs.get("data-mobile-tab") == tab_key, (
            f"Button {idx} expected data-mobile-tab={tab_key!r}, "
            f"got {btn.attrs.get('data-mobile-tab')!r}"
        )
        assert label_text in btn.normalized_text, (
            f"Button {idx} text {btn.normalized_text!r} missing {label_text!r}"
        )

    more_btn = buttons[4]
    assert more_btn.attrs.get("type") == "button"
    assert more_btn.id == "mobile-more-btn"
    assert "More" in more_btn.normalized_text
    assert more_btn.attrs.get("aria-haspopup") == "dialog"
    assert more_btn.attrs.get("aria-expanded") == "false"
    assert more_btn.attrs.get("aria-controls") == "mobile-more-sheet"


def test_ac2_mobile_more_backdrop_and_sheet_dialog(client):
    """AC 2: #mobile-more-backdrop and #mobile-more-sheet dialog structure and 4 secondary tabs."""
    doc, _, _ = _parse_index(client)

    backdrop = doc.find_by_id("mobile-more-backdrop")
    assert backdrop is not None, "Expected #mobile-more-backdrop element"
    assert "mobile-more-backdrop" in backdrop.classes
    assert "hidden" in backdrop.attrs, "Expected #mobile-more-backdrop to start hidden"

    sheet = doc.find_by_id("mobile-more-sheet")
    assert sheet is not None, "Expected #mobile-more-sheet element"
    assert "mobile-more-sheet" in sheet.classes
    assert sheet.attrs.get("role") == "dialog"
    assert sheet.attrs.get("aria-modal") == "true"
    assert sheet.attrs.get("aria-labelledby") == "mobile-more-title"
    assert "hidden" in sheet.attrs, "Expected #mobile-more-sheet to start hidden"

    title = sheet.find_by_id("mobile-more-title")
    assert title is not None, "Expected #mobile-more-title inside #mobile-more-sheet"
    assert title.normalized_text != "", "Expected #mobile-more-title to have visible text"

    close_btn = sheet.find_by_id("mobile-more-close")
    assert close_btn is not None, "Expected #mobile-more-close inside #mobile-more-sheet"
    assert close_btn.tag == "button"
    assert close_btn.attrs.get("type") == "button"
    assert (close_btn.attrs.get("aria-label") or "").strip() != "", (
        "Expected #mobile-more-close to carry a non-empty aria-label"
    )

    items = sheet.find_all("button", predicate=lambda n: "mobile-sheet-item" in n.classes)
    assert len(items) == 4, f"Expected 4 .mobile-sheet-item buttons, got {len(items)}"

    expected_secondary = [
        ("budget", "Budget"),
        ("investments", "Investments"),
        ("rental", "Rental"),
        ("backup", "Backup & Report"),
    ]
    for idx, (tab_key, label_text) in enumerate(expected_secondary):
        item = items[idx]
        assert item.attrs.get("type") == "button", f"Sheet item {idx} must have type='button'"
        assert item.attrs.get("data-mobile-tab") == tab_key, (
            f"Sheet item {idx} expected data-mobile-tab={tab_key!r}, "
            f"got {item.attrs.get('data-mobile-tab')!r}"
        )
        assert label_text in item.normalized_text, (
            f"Sheet item {idx} text {item.normalized_text!r} missing {label_text!r}"
        )


def test_ac3_desktop_tabs_preserved_and_offline_assets_only(client):
    """AC 3: Desktop <nav class='tabs'> keeps all 8 .tab-btn buttons and zero external URLs."""
    doc, _, _ = _parse_index(client)

    tabs_navs = doc.find_all("nav", predicate=lambda n: "tabs" in n.classes)
    assert len(tabs_navs) >= 1, "Expected desktop <nav class='tabs'>"
    tab_btns = tabs_navs[0].find_all("button", predicate=lambda n: "tab-btn" in n.classes)
    assert len(tab_btns) == 8, f"Expected 8 desktop .tab-btn buttons, got {len(tab_btns)}"

    actual_tabs: list[str] = []
    for btn in tab_btns:
        tab_name = btn.attrs.get("data-tab")
        if not tab_name:
            m = re.search(r"showTab\(\s*['\"]([^'\"]+)['\"]", btn.attrs.get("onclick") or "")
            tab_name = m.group(1) if m else ""
        actual_tabs.append(tab_name)

    assert actual_tabs == [
        "home",
        "spending",
        "budget",
        "networth",
        "investments",
        "rental",
        "retirement",
        "backup",
    ]

    for tag in ("script", "link", "img"):
        for elem in doc.find_all(tag):
            for attr in ("src", "href", "srcset"):
                val = (elem.attrs.get(attr) or "").strip().lower()
                if not val:
                    continue
                assert not val.startswith(("http://", "https://", "//")), (
                    f"External URL {val!r} found on <{tag} {attr}=...>"
                )


def test_ac4_base_mobile_and_print_stylesheet_rules(client):
    """AC 4: Base hides mobile nav; <=639px swaps nav, pads body, raises toast; print hides chrome."""
    doc, css_text, _ = _parse_index(client)
    styles = _parse_stylesheet(css_text)
    desktop_rules = styles.base_rules + styles.min_640_rules
    mobile_rules = styles.base_rules + styles.mobile_639_rules

    assert len(styles.mobile_639_rules) > 0, "Expected @media (max-width: 639px) rules in <style>"

    nav_node = doc.find_by_id("mobile-bottom-nav") or _build_chain(
        ("body", {}),
        ("div", {"id": "app"}),
        ("nav", {"id": "mobile-bottom-nav", "class": "mobile-bottom-nav"}),
    )
    desktop_nav = _compute_styles(nav_node, desktop_rules)
    assert desktop_nav.get("display") == "none", (
        f"Expected .mobile-bottom-nav hidden outside <=639px, got {desktop_nav.get('display')!r}"
    )

    tabs_candidates = doc.find_all("nav", predicate=lambda n: "tabs" in n.classes)
    tabs_node = (
        tabs_candidates[0]
        if tabs_candidates
        else _build_chain(
            ("body", {}),
            ("div", {"id": "app"}),
            ("header", {"class": "dash-header"}),
            ("nav", {"class": "tabs"}),
        )
    )
    mobile_tabs = _compute_styles(tabs_node, mobile_rules)
    assert mobile_tabs.get("display") == "none", (
        "Expected .dash-header .tabs (or .tabs) hidden inside @media (max-width: 639px)"
    )

    mobile_nav = _compute_styles(nav_node, mobile_rules)
    assert mobile_nav.get("display") not in (None, "none"), (
        f"Expected .mobile-bottom-nav displayed on mobile, got {mobile_nav.get('display')!r}"
    )
    assert mobile_nav.get("position") == "fixed", (
        f"Expected .mobile-bottom-nav position: fixed on mobile, got {mobile_nav.get('position')!r}"
    )
    assert _css_length_px(mobile_nav.get("bottom")) == 0.0, (
        f"Expected .mobile-bottom-nav bottom: 0 on mobile, got {mobile_nav.get('bottom')!r}"
    )

    dash_bodies = doc.find_all(predicate=lambda n: "dash-body" in n.classes)
    dash_body = (
        dash_bodies[0]
        if dash_bodies
        else _build_chain(("body", {}), ("div", {"id": "app"}), ("div", {"class": "dash-body"}))
    )
    mobile_body_only = _compute_styles(dash_body, styles.mobile_639_rules)
    pb_val = mobile_body_only.get("padding-bottom") or ""
    pb_px = _css_length_px(pb_val)
    assert "safe-area-inset-bottom" in pb_val or (pb_px is not None and pb_px >= 72.0), (
        "Expected @media (max-width: 639px) to add bottom padding to .dash-body "
        f"(safe-area-inset-bottom or >= 4.5rem), got {pb_val!r}"
    )

    toasts = doc.find_all(predicate=lambda n: "toast" in n.classes)
    toast_node = (
        toasts[0]
        if toasts
        else _build_chain(("body", {}), ("div", {"id": "toast", "class": "toast"}))
    )
    desktop_toast_px = _css_length_px(_compute_styles(toast_node, desktop_rules).get("bottom")) or 0
    mobile_toast_only = _compute_styles(toast_node, styles.mobile_639_rules)
    mobile_toast_raw = mobile_toast_only.get("bottom")
    mobile_toast_px = _css_length_px(mobile_toast_raw)
    assert (
        mobile_toast_raw is not None
        and mobile_toast_px is not None
        and mobile_toast_px >= 52.0
        and mobile_toast_px > desktop_toast_px
    ), f"Expected mobile .toast bottom raised above bottom bar, got {mobile_toast_raw!r}"

    for elem_id, cls_name, tag in (
        ("mobile-bottom-nav", "mobile-bottom-nav", "nav"),
        ("mobile-more-sheet", "mobile-more-sheet", "div"),
        ("mobile-more-backdrop", "mobile-more-backdrop", "div"),
    ):
        print_node = _build_chain(
            ("body", {}),
            ("div", {"id": "app"}),
            (tag, {"id": elem_id, "class": cls_name}),
        )
        print_css = _compute_styles(print_node, styles.print_rules)
        assert print_css.get("display") == "none", (
            f"Expected @media print to hide #{elem_id} / .{cls_name}, got {print_css!r}"
        )


def test_ac5_mobile_cards_tables_sort_bar_and_data_labels(client):
    """AC 5: 5 tables use .mobile-cards-table, tx sort bar exists, JS sets data-label, CSS stacks."""
    doc, css_text, js_text = _parse_index(client)
    styles = _parse_stylesheet(css_text)
    desktop_rules = styles.base_rules + styles.min_640_rules
    mobile_rules = styles.base_rules + styles.mobile_639_rules
    funcs = _extract_js_functions(js_text)
    consts = _extract_js_constants(js_text)

    for table_id in (
        "transactions-table",
        "budget-table",
        "manage-accounts-table",
        "inv-accounts-table",
    ):
        tbl = doc.find_by_id(table_id)
        assert tbl is not None, f"Expected <table id={table_id!r}> in HTML"
        assert tbl.tag == "table", f"Expected #{table_id} to be a <table>, got <{tbl.tag}>"
        assert "mobile-cards-table" in tbl.classes, (
            f"Expected #{table_id} to carry class 'mobile-cards-table', got {tbl.classes!r}"
        )

    assert "nwAccountTableHtml" in funcs, "Expected nwAccountTableHtml function in inline <script>"
    nw_table_js = _reachable_js_source(funcs, consts, ["nwAccountTableHtml"])
    table_tag_match = re.search(r"<table\b[^>]*>", nw_table_js, flags=re.IGNORECASE)
    assert table_tag_match is not None, "Expected <table> markup in nwAccountTableHtml"
    cls_match = re.search(r"""class\s*=\s*\\?["']([^"'\\]+)\\?["']""", table_tag_match.group(0))
    assert cls_match is not None, "Expected class attribute on <table> in nwAccountTableHtml"
    nw_table_classes = set(cls_match.group(1).split())
    assert {"nw-acct-table", "mobile-cards-table"} <= nw_table_classes, (
        f"Expected nwAccountTableHtml <table> to have nw-acct-table and mobile-cards-table, "
        f"got {nw_table_classes!r}"
    )

    tx_card = doc.find_by_id("transactions-card")
    assert tx_card is not None, "Expected #transactions-card in HTML"
    sort_bar = tx_card.find_by_id("tx-mobile-sort-bar")
    assert sort_bar is not None, "Expected #tx-mobile-sort-bar inside #transactions-card"
    assert _compute_styles(sort_bar, desktop_rules).get("display") == "none", (
        "Expected #tx-mobile-sort-bar hidden outside @media (max-width: 639px)"
    )
    assert "hidden" not in sort_bar.attrs, (
        "#tx-mobile-sort-bar should be toggled via CSS media query rather than static [hidden]"
    )
    assert _compute_styles(sort_bar, mobile_rules).get("display") not in (None, "none"), (
        "Expected #tx-mobile-sort-bar displayed inside @media (max-width: 639px)"
    )

    sort_select = sort_bar.find_by_id("tx-mobile-sort")
    assert sort_select is not None and sort_select.tag == "select", (
        "Expected <select id='tx-mobile-sort'> inside #tx-mobile-sort-bar"
    )
    option_values = [opt.attrs.get("value") for opt in sort_select.find_all("option")]
    assert option_values == ["date", "description", "account", "amount", "category"], (
        f"Expected #tx-mobile-sort options [date, description, account, amount, category], "
        f"got {option_values!r}"
    )

    sort_dir_btn = sort_bar.find_by_id("tx-mobile-sort-dir")
    assert sort_dir_btn is not None and sort_dir_btn.tag == "button", (
        "Expected <button id='tx-mobile-sort-dir'> inside #tx-mobile-sort-bar"
    )
    assert sort_dir_btn.attrs.get("type") == "button"

    expected_table_labels: list[tuple[str, list[str], tuple[str, ...]]] = [
        (
            "Transactions",
            ["renderTransactionsPage", "loadTransactions"],
            ("Date", "Description", "Account", "Amount", "Category"),
        ),
        (
            "Budget",
            ["loadBudgetTab", "renderBudgetTab", "renderBudgetTable"],
            ("Category", "Budget", "Actual", "Progress"),
        ),
        (
            "Net Worth Accounts",
            ["nwAccountRowHtml", "nwAccountTableHtml"],
            ("Account", "Balance", "Updated", "Range Change"),
        ),
        (
            "Manage Accounts",
            ["renderManageAccounts", "loadManageAccounts"],
            ("Name", "Type", "Owner", "Aliases", "Actions"),
        ),
        (
            "Investment Accounts",
            ["loadInvestmentsTab", "renderInvestmentsTab", "renderInvestmentAccounts"],
            ("Account", "Type", "Owner", "Latest Balance", "As of"),
        ),
    ]
    for table_label, roots, expected_labels in expected_table_labels:
        present_roots = [r for r in roots if r in funcs]
        assert present_roots, f"Expected JS renderer function for {table_label} ({roots})"
        src = _reachable_js_source(funcs, consts, present_roots)
        explicit_labels, has_dynamic = _extract_data_labels_from_js(src)
        for lbl in expected_labels:
            if lbl in explicit_labels:
                continue
            if has_dynamic and re.search(rf"""["']{re.escape(lbl)}["']""", src):
                continue
            raise AssertionError(
                f"{table_label} renderer missing data-label={lbl!r} "
                f"(found explicit data-labels: {sorted(explicit_labels)})"
            )

    thead_node = _build_chain(
        ("body", {}),
        ("div", {"id": "app"}),
        ("table", {"class": "mobile-cards-table"}),
        ("thead", {}),
    )
    assert _compute_styles(thead_node, mobile_rules).get("display") == "none", (
        "Expected .mobile-cards-table thead to have display: none inside @media (max-width: 639px)"
    )

    td_data = _build_chain(
        ("body", {}),
        ("div", {"id": "app"}),
        ("table", {"class": "mobile-cards-table"}),
        ("tbody", {}),
        ("tr", {}),
        ("td", {"data-label": "Category"}),
    )
    tr_node = td_data.parent
    assert tr_node is not None
    tr_mobile_css = _compute_styles(tr_node, mobile_rules)
    assert tr_mobile_css.get("display") in ("block", "flex", "grid"), (
        "Expected .mobile-cards-table tbody tr styled as stacked card (block/flex/grid), "
        f"got display={tr_mobile_css.get('display')!r}"
    )
    card_props = {
        "border",
        "border-top",
        "border-radius",
        "padding",
        "padding-top",
        "margin-bottom",
        "background",
        "background-color",
    }
    assert len(card_props & set(tr_mobile_css.keys())) >= 2, (
        f"Expected stacked card box styling on .mobile-cards-table tbody tr, got {tr_mobile_css!r}"
    )

    td_before_css = _compute_styles(td_data, mobile_rules, pseudo="before")
    assert "attr(data-label)" in (td_before_css.get("content") or ""), (
        f"Expected data td::before to use attr(data-label), got {td_before_css!r}"
    )
    assert td_before_css.get("display") != "none"

    td_colspan = _build_chain(
        ("body", {}),
        ("div", {"id": "app"}),
        ("table", {"class": "mobile-cards-table"}),
        ("tbody", {}),
        ("tr", {}),
        ("td", {"colspan": "5", "class": "empty-state"}),
    )
    colspan_before_css = _compute_styles(td_colspan, mobile_rules, pseudo="before")
    colspan_content = (colspan_before_css.get("content") or "").strip().lower()
    assert (
        not colspan_content
        or colspan_content in ("none", "normal", '""', "''")
        or colspan_before_css.get("display") == "none"
    ), (
        f"Expected td[colspan] empty/error row not to render ::before label, got {colspan_before_css!r}"
    )
    assert any("colspan" in r.selector.lower() for r in styles.mobile_639_rules), (
        "Expected @media (max-width: 639px) rules to explicitly style/reset td[colspan] rows"
    )


def test_ac6_chart_and_wide_table_scroll_wrappers(client):
    """AC 6: Chart scroll wrappers, #ret-income-chart-wrap, bare table wrappers, and min-width: 0."""
    doc, css_text, _ = _parse_index(client)
    styles = _parse_stylesheet(css_text)
    mobile_rules = styles.base_rules + styles.mobile_639_rules

    wide_chart_ids = (
        "cashflow-bar-chart",
        "networth-line-chart",
        "rental-cashflow-chart",
        "retirement-line-chart",
        "retirement-income-tax-chart",
        "retirement-stress-chart",
    )
    for chart_id in wide_chart_ids:
        canvas = doc.find_by_id(chart_id)
        assert canvas is not None and canvas.tag == "canvas", f"Expected <canvas id={chart_id!r}>"
        inner = canvas.parent
        assert inner is not None and "chart-scroll-inner" in inner.classes, (
            f"Expected #{chart_id} parent to carry .chart-scroll-inner, "
            f"got {inner.classes if inner else None!r}"
        )
        wrap = next((a for a in canvas.ancestors() if "chart-scroll-wrap" in a.classes), None)
        assert wrap is not None, f"Expected #{chart_id} to have a .chart-scroll-wrap ancestor"

        wrap_css = _compute_styles(wrap, mobile_rules, include_inline=True)
        assert wrap_css.get("overflow-x") == "auto", (
            f"Expected .chart-scroll-wrap around #{chart_id} to have overflow-x: auto, "
            f"got {wrap_css.get('overflow-x')!r}"
        )
        assert wrap_css.get("max-width") == "100%", (
            f"Expected .chart-scroll-wrap around #{chart_id} to have max-width: 100%, "
            f"got {wrap_css.get('max-width')!r}"
        )

        inner_mobile_css = _compute_styles(inner, mobile_rules, include_inline=True)
        min_w_px = _css_length_px(inner_mobile_css.get("min-width"))
        assert min_w_px is not None and min_w_px >= 560.0, (
            f"Expected #{chart_id} .chart-scroll-inner min-width >= 560px on mobile, "
            f"got {inner_mobile_css.get('min-width')!r}"
        )

    for compact_id in ("account-bar-chart", "rental-expense-chart"):
        canvas = doc.find_by_id(compact_id)
        assert canvas is not None and canvas.tag == "canvas", f"Expected <canvas id={compact_id!r}>"
        wrap = next((a for a in canvas.ancestors() if "chart-scroll-wrap" in a.classes), None)
        assert wrap is not None, f"Expected #{compact_id} inside .chart-scroll-wrap"

    ret_wrap = doc.find_by_id("ret-income-chart-wrap")
    ret_canvas = doc.find_by_id("retirement-income-tax-chart")
    assert ret_wrap is not None, "Expected #ret-income-chart-wrap preserved in HTML"
    assert "hidden" in ret_wrap.attrs, "Expected #ret-income-chart-wrap to preserve [hidden]"
    assert ret_canvas is not None
    assert ret_wrap in ret_canvas.ancestors() and ret_wrap is not ret_canvas.parent, (
        "Expected #ret-income-chart-wrap to remain the outer wrapper around "
        "#retirement-income-tax-chart and its .chart-scroll-inner"
    )

    for container_id in ("csv-review", "hold-review", "equity-comp-card"):
        container = doc.find_by_id(container_id)
        assert container is not None, f"Expected #{container_id} in HTML"
        tables = container.find_all("table")
        assert len(tables) >= 1, f"Expected <table> inside #{container_id}"
        for tbl in tables:
            scroll_anc = next(
                (
                    anc
                    for anc in tbl.ancestors()
                    if anc.classes & {"mobile-scroll-wrap", "table-scroll"}
                ),
                None,
            )
            assert scroll_anc is not None, (
                f"Expected table in #{container_id} wrapped in .mobile-scroll-wrap or .table-scroll"
            )
            anc_css = _compute_styles(scroll_anc, mobile_rules, include_inline=True)
            assert anc_css.get("overflow-x") == "auto", (
                f"Expected wrapper around #{container_id} table to have overflow-x: auto, "
                f"got {anc_css.get('overflow-x')!r}"
            )

    generic_wrap = _build_chain(("body", {}), ("div", {"class": "chart-scroll-wrap"}))
    base_wrap_css = _compute_styles(generic_wrap, styles.base_rules)
    assert base_wrap_css.get("overflow-x") == "auto"
    assert base_wrap_css.get("max-width") == "100%"

    card_node = _build_chain(
        ("body", {}),
        ("div", {"id": "app"}),
        ("div", {"class": "dash-body"}),
        ("div", {"class": "card"}),
    )
    card_css = _compute_styles(card_node, mobile_rules)
    assert _css_length_px(card_css.get("min-width")) == 0.0, (
        f"Expected .card to set min-width: 0, got {card_css.get('min-width')!r}"
    )


def test_ac7_mobile_input_typography_and_touch_targets(client):
    """AC 7: <=639px sets 16px font & >=44px height on inputs/selects and >=44px on key buttons."""
    _, css_text, _ = _parse_index(client)
    styles = _parse_stylesheet(css_text)
    assert len(styles.mobile_639_rules) > 0, "Expected @media (max-width: 639px) rules in <style>"
    mobile_rules = styles.base_rules + styles.mobile_639_rules

    for input_type in ("text", "number", "date", "month", "password", "file"):
        inp = _build_chain(
            ("body", {}),
            ("div", {"id": "app"}),
            ("div", {"class": "dash-body"}),
            ("div", {"class": "card"}),
            ("input", {"type": input_type}),
        )
        inp_css = _compute_styles(inp, mobile_rules)
        fs_px = _css_length_px(inp_css.get("font-size"))
        mh_px = _css_length_px(inp_css.get("min-height"))
        assert fs_px is not None and fs_px >= 16.0, (
            f"Expected input[type={input_type!r}] font-size 16px/1rem on mobile, "
            f"got {inp_css.get('font-size')!r}"
        )
        assert mh_px is not None and mh_px >= 44.0, (
            f"Expected input[type={input_type!r}] min-height >= 44px on mobile, "
            f"got {inp_css.get('min-height')!r}"
        )

    sel_node = _build_chain(
        ("body", {}),
        ("div", {"id": "app"}),
        ("div", {"class": "dash-body"}),
        ("div", {"class": "card"}),
        ("select", {}),
    )
    sel_css = _compute_styles(sel_node, mobile_rules)
    sel_fs_px = _css_length_px(sel_css.get("font-size"))
    sel_mh_px = _css_length_px(sel_css.get("min-height"))
    assert sel_fs_px is not None and sel_fs_px >= 16.0, (
        f"Expected <select> font-size 16px/1rem on mobile, got {sel_css.get('font-size')!r}"
    )
    assert sel_mh_px is not None and sel_mh_px >= 44.0, (
        f"Expected <select> min-height >= 44px on mobile, got {sel_css.get('min-height')!r}"
    )

    button_contexts: list[tuple[str, HtmlNode]] = [
        (
            ".btn",
            _build_chain(
                ("body", {}),
                ("div", {"id": "app"}),
                ("div", {"class": "dash-body"}),
                ("button", {"type": "button", "class": "btn"}),
            ),
        ),
        (
            ".mobile-nav-btn",
            _build_chain(
                ("body", {}),
                ("div", {"id": "app"}),
                ("nav", {"id": "mobile-bottom-nav", "class": "mobile-bottom-nav"}),
                ("button", {"type": "button", "class": "mobile-nav-btn"}),
            ),
        ),
        (
            ".mobile-sheet-item",
            _build_chain(
                ("body", {}),
                ("div", {"id": "app"}),
                ("div", {"id": "mobile-more-sheet", "class": "mobile-more-sheet"}),
                ("button", {"type": "button", "class": "mobile-sheet-item"}),
            ),
        ),
        (
            ".mobile-sheet-close",
            _build_chain(
                ("body", {}),
                ("div", {"id": "app"}),
                ("div", {"id": "mobile-more-sheet", "class": "mobile-more-sheet"}),
                (
                    "button",
                    {
                        "type": "button",
                        "id": "mobile-more-close",
                        "class": "mobile-sheet-close",
                    },
                ),
            ),
        ),
        (
            ".nw-group-header",
            _build_chain(
                ("body", {}),
                ("div", {"id": "app"}),
                ("div", {"class": "dash-body"}),
                ("button", {"type": "button", "class": "nw-group-header"}),
            ),
        ),
        (
            ".ret-seg-btn",
            _build_chain(
                ("body", {}),
                ("div", {"id": "app"}),
                ("div", {"class": "dash-body"}),
                ("div", {"class": "ret-seg-group"}),
                ("button", {"type": "button", "class": "ret-seg-btn"}),
            ),
        ),
    ]
    for label, btn_node in button_contexts:
        btn_css = _compute_styles(btn_node, mobile_rules)
        mh_px = _css_length_px(btn_css.get("min-height"))
        assert mh_px is not None and mh_px >= 44.0, (
            f"Expected {label} min-height >= 44px on mobile, got {btn_css.get('min-height')!r}"
        )


def test_ac8_mobile_sheet_and_tab_navigation_script_lifecycle(client):
    """AC 8: Sheet open/close helpers, showTab active/aria sync, showLoginScreen, and Escape."""
    _, _, js_text = _parse_index(client)
    js_clean = _strip_js_comments(js_text)
    funcs = _extract_js_functions(js_text)
    consts = _extract_js_constants(js_clean)

    has_open_close = "openMobileMoreSheet" in funcs and "closeMobileMoreSheet" in funcs
    has_toggle = "toggleMobileMoreSheet" in funcs
    assert has_open_close or has_toggle, (
        "Expected openMobileMoreSheet & closeMobileMoreSheet (or toggleMobileMoreSheet) in <script>"
    )

    sheet_roots = [
        fn
        for fn in ("openMobileMoreSheet", "closeMobileMoreSheet", "toggleMobileMoreSheet")
        if fn in funcs
    ]
    sheet_src = _reachable_js_source(funcs, consts, sheet_roots)
    assert "mobile-more-sheet" in sheet_src, (
        "Expected sheet functions to reference #mobile-more-sheet"
    )
    assert "mobile-more-backdrop" in sheet_src, (
        "Expected sheet functions to reference #mobile-more-backdrop"
    )
    assert re.search(
        r"\.hidden\b|(?:set|remove|toggle)Attribute\(\s*['\"]hidden['\"]",
        sheet_src,
    ), "Expected sheet functions to toggle hidden on sheet and backdrop"
    assert "mobile-more-btn" in sheet_src and "aria-expanded" in sheet_src, (
        "Expected sheet functions to update aria-expanded on #mobile-more-btn"
    )

    assert "showTab" in funcs, "Expected showTab function in <script>"
    show_tab_src = _reachable_js_source(funcs, consts, ["showTab"])
    assert ".tab-btn" in show_tab_src, "Expected showTab to update desktop .tab-btn controls"
    assert "data-mobile-tab" in show_tab_src or "mobileTab" in show_tab_src, (
        "Expected showTab to update mobile [data-mobile-tab] controls"
    )
    assert re.search(r"classList\.(?:toggle|add|remove)\(\s*['\"]active['\"]", show_tab_src), (
        "Expected showTab to toggle .active class"
    )
    assert "aria-current" in show_tab_src and "page" in show_tab_src, (
        "Expected showTab to set/clear aria-current='page'"
    )
    assert "mobile-more-btn" in show_tab_src, (
        "Expected showTab to update #mobile-more-btn active state"
    )

    lists_all_four = all(
        re.search(rf"['\"]{tab}['\"]", show_tab_src)
        for tab in ("budget", "investments", "rental", "backup")
    )
    queries_sheet_dom = bool(
        re.search(r"mobile-more-sheet.*data-mobile-tab|mobile-sheet-item", show_tab_src)
    )
    assert lists_all_four or queries_sheet_dom, (
        "Expected showTab to mark #mobile-more-btn active for budget, investments, rental, backup"
    )

    closes_in_show_tab = bool(
        re.search(r"\bcloseMobileMoreSheet\s*\(", show_tab_src)
        or (
            "mobile-more-sheet" in show_tab_src
            and "mobile-more-backdrop" in show_tab_src
            and re.search(
                r"\.hidden\s*=\s*true|setAttribute\(\s*['\"]hidden['\"]",
                show_tab_src,
            )
        )
    )
    assert closes_in_show_tab, "Expected showTab to close the More sheet"

    assert "showLoginScreen" in funcs, "Expected showLoginScreen function in <script>"
    login_src = _reachable_js_source(funcs, consts, ["showLoginScreen"])
    closes_in_login = bool(
        re.search(r"\bcloseMobileMoreSheet\s*\(", login_src)
        or (
            "mobile-more-sheet" in login_src
            and re.search(
                r"\.hidden\s*=\s*true|setAttribute\(\s*['\"]hidden['\"]",
                login_src,
            )
        )
    )
    assert closes_in_login, "Expected showLoginScreen to close the More sheet"

    has_escape_handler = bool(
        re.search(r"keydown", js_clean)
        and re.search(r"['\"]Escape['\"]", js_clean)
        and (
            re.search(
                r"Escape[\s\S]{0,300}?"
                r"(?:closeMobileMoreSheet|toggleMobileMoreSheet|mobile-more-sheet)",
                js_clean,
            )
            or re.search(
                r"(?:closeMobileMoreSheet|toggleMobileMoreSheet|mobile-more-sheet)"
                r"[\s\S]{0,300}?Escape",
                js_clean,
            )
        )
    )
    assert has_escape_handler, "Expected a keydown Escape handler that closes the More sheet"
