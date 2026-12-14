"""Small static accessibility guardrails for the single-page frontend.

These checks catch common source regressions; they do not replace a browser,
keyboard, screen-reader, or WCAG audit.
"""
from html.parser import HTMLParser
from pathlib import Path


FRONTEND_DIR = Path(__file__).resolve().parents[2] / "Frontend"
FRONTEND_HTMLS = (FRONTEND_DIR / "index.html", FRONTEND_DIR / "admin.html")


class AccessibilityMarkupParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.explicit_labels = set()
        self.controls = []
        self.buttons = []
        self.images = []
        self.label_depth = 0
        self.button_stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "label":
            if attrs.get("for"):
                self.explicit_labels.add(attrs["for"])
            self.label_depth += 1
        if tag in {"input", "select", "textarea"}:
            if tag != "input" or attrs.get("type", "text").lower() != "hidden":
                self.controls.append((tag, attrs, self.label_depth > 0))
        if tag == "button":
            self.button_stack.append([attrs, []])
        if tag == "img":
            self.images.append(attrs)

    def handle_data(self, data):
        if self.button_stack:
            self.button_stack[-1][1].append(data)

    def handle_endtag(self, tag):
        if tag == "label" and self.label_depth:
            self.label_depth -= 1
        elif tag == "button" and self.button_stack:
            attrs, text = self.button_stack.pop()
            self.buttons.append((attrs, " ".join(" ".join(text).split())))


def _parse_frontends():
    parser = AccessibilityMarkupParser()
    for path in FRONTEND_HTMLS:
        parser.feed(path.read_text(encoding="utf-8"))
    return parser


def test_form_controls_have_programmatic_labels():
    parser = _parse_frontends()
    missing = []
    for tag, attrs, wrapped_by_label in parser.controls:
        control_id = attrs.get("id")
        labelled = bool(
            attrs.get("aria-label")
            or attrs.get("aria-labelledby")
            or wrapped_by_label
            or (control_id and control_id in parser.explicit_labels)
        )
        if not labelled:
            missing.append(f"<{tag} id={control_id!r}>")
    assert not missing, "Controls need an associated label or ARIA name: " + ", ".join(missing)


def test_buttons_and_images_have_accessible_names():
    parser = _parse_frontends()
    unnamed_buttons = [attrs for attrs, text in parser.buttons
                       if not (attrs.get("aria-label") or attrs.get("aria-labelledby") or text)]
    images_without_alt = [attrs for attrs in parser.images if "alt" not in attrs]
    assert not unnamed_buttons, f"Buttons without an accessible name: {unnamed_buttons}"
    assert not images_without_alt, f"Images missing alt text (use alt='' if decorative): {images_without_alt}"
