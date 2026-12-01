"""Guards for the frontend: the app shell, its ES modules and DOM/icon contracts.

There is no JS test runner in the image (no bundler, no node_modules), so these
checks run in Python: they fail loudly when a rename breaks the shell, exactly the
kind of breakage that would otherwise appear only as a blank page in the browser.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from tests.support import Client, TempStorage

WEB_DIR = Path(__file__).resolve().parents[2] / "web"


class ServedShellTests(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage(static_dir=WEB_DIR)
        self.addCleanup(self.storage.cleanup)
        self.client = Client(self.storage.app(), credentials=None)

    def test_index_html_is_the_app_shell(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.header("content-type") or "")
        self.assertIn("PromptDB", response.text)
        self.assertIn('type="module" src="/js/main.js"', response.text)

    def test_every_asset_referenced_by_the_shell_is_served(self) -> None:
        html = self.client.get("/").text
        references = sorted(set(re.findall(r'(?:src|href)="(/[^"?#]+)"', html)))
        self.assertTrue(references)
        for reference in references:
            response = self.client.get(reference)
            self.assertEqual(response.status, 200, f"{reference} is not served")

    def test_static_assets_revalidate_with_etag(self) -> None:
        first = self.client.get("/js/main.js")
        etag = first.header("etag")
        self.assertTrue(etag)
        again = self.client.request("GET", "/js/main.js", headers={"If-None-Match": etag})
        self.assertEqual(again.status, 304)


class ModuleContractTests(unittest.TestCase):
    def modules(self) -> dict[str, str]:
        return {path.name: path.read_text(encoding="utf-8") for path in sorted((WEB_DIR / "js").glob("*.js"))}

    def test_local_imports_resolve(self) -> None:
        modules = self.modules()
        self.assertIn("main.js", modules)
        for name, text in modules.items():
            for target in re.findall(r'from\s+"(\./[^"]+)"', text):
                self.assertTrue((WEB_DIR / "js" / target.lstrip("./")).is_file(), f"{name} imports missing {target}")

    def test_element_ids_exist_in_the_shell(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        declared = set(re.findall(r'id="([^"]+)"', html))
        for name, text in self.modules().items():
            for element_id in re.findall(r'getElementById\("([^"]+)"\)', text):
                self.assertIn(element_id, declared, f"{name} looks up unknown id #{element_id}")

    def test_icons_exist_in_the_svg_sprite(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        symbols = set(re.findall(r'<symbol id="i-([a-z-]+)"', html))
        for name, text in self.modules().items():
            for icon_name in re.findall(r'icon\("([a-z-]+)"', text):
                self.assertIn(icon_name, symbols, f"{name} uses unknown icon i-{icon_name}")

    def test_no_inline_style_attributes_are_generated(self) -> None:
        # CSP ships style-src 'self' without 'unsafe-inline', so templates must not
        # emit style="..."; dynamic sizing goes through the CSSOM instead.
        for name, text in {**self.modules(), "index.html": (WEB_DIR / "index.html").read_text(encoding="utf-8")}.items():
            self.assertNotIn('style="', text, f"{name} emits an inline style attribute")

    def test_every_api_call_exists(self) -> None:
        source = (WEB_DIR / "js" / "api.js").read_text(encoding="utf-8")
        block = source[source.index("export const api = {") :]
        declared = set(re.findall(r"^\s*([a-zA-Z_][\w]*)\s*[:(]", block, re.MULTILINE))
        declared |= set(re.findall(r"^\s*([a-zA-Z_][\w]*)\s*,", block, re.MULTILINE))
        self.assertTrue(declared)
        for name, text in self.modules().items():
            if name == "api.js":
                continue
            for method in re.findall(r"\bapi\.([a-zA-Z_][\w]*)\(", text):
                self.assertIn(method, declared, f"{name} calls unknown api.{method}()")

    def test_upload_picker_accepts_supported_formats(self) -> None:
        from app.media.formats import IMAGE_FORMATS, VIDEO_FORMATS

        accepted = re.search(r'ACCEPT = "([^"]+)"', self.modules()["upload.js"]).group(1)
        declared = {item.strip() for item in accepted.split(",")}
        server_mimes = set(IMAGE_FORMATS.values()) | set(VIDEO_FORMATS.values())
        for mime in sorted(server_mimes):
            self.assertIn(mime, declared, f"{mime} is not selectable in the file picker")

    def test_upload_form_controls_are_input_elements(self) -> None:
        # The field builders hand back {wrap, input}. A control must be the input
        # itself: storing the wrapper leaves session.controls[key].value undefined
        # and the save button dies with a TypeError in the browser.
        source = self.modules()["upload.js"]
        for rhs in re.findall(r"session\.controls(?:\[[^\]]+\]|\.\w+)\s*=\s*([^;\n]+)", source):
            self.assertTrue(rhs.strip().endswith(".input"), f"control assigned from {rhs.strip()}")
        self.assertNotIn("Object.assign(session.controls", source)

        form = source[source.index("const fields = {") : source.index("const favorite = checkboxField")]
        declared = set(re.findall(r"^\s*(\w+):\s*\w+Field\(", form, re.MULTILINE))
        self.assertTrue(declared)
        for name in re.findall(r'\bvalue\("(\w+)"\)', source):
            self.assertIn(name, declared, f'sharedValues() reads value("{name}") with no form field')
        hints = re.search(r"const HINT_FIELDS = \[([^\]]*)\]", source).group(1)
        for name in re.findall(r'"(\w+)"', hints):
            self.assertIn(name, declared, f"metadata prefill targets unknown field {name}")

    def test_video_cards_fall_back_to_a_first_frame(self) -> None:
        # ffmpeg is optional: a video without a preview file must still show a
        # frame, which the browser paints from a range request on the original.
        source = self.modules()["feed.js"]
        self.assertIn('el("video"', source)
        self.assertIn("#t=", source)

        from app.web.response import DEFAULT_HEADERS

        self.assertIn("media-src 'self'", DEFAULT_HEADERS["Content-Security-Policy"])

    def test_a_card_carries_a_single_copy_affordance(self) -> None:
        # A card is acted on from the top-right action row. A second copy glyph
        # painted on the media was an overlay, not a button, so it only looked
        # like something broken.
        source = self.modules()["feed.js"]
        self.assertNotIn('class: "badge badge-prompt"', source)
        self.assertEqual(1, source.count('icon("copy", "small")'))
        self.assertIn('title: "Copy prompt"', source)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertNotIn(".badge-prompt", css)

    def test_the_settings_panel_covers_the_backup_lifecycle(self) -> None:
        # A copy nobody can reach from the browser is a copy nobody makes. The card
        # has to make one, keep a chosen number, put one back and take one away.
        source = self.modules()["panels.js"]
        for call in (
            "api.backups(",
            "api.saveBackupSettings(",
            "api.createBackup(",
            "api.restoreBackup(",
            "api.deleteBackup(",
            "api.backupDownloadUrl(",
        ):
            self.assertIn(call, source, f"the settings panel never calls {call}")
        self.assertIn("docs/BACKUP.md", source, "the backup guide is no longer reachable from the UI")

        # Restoring throws away the live library, so it is never a single click, and
        # the feed has to be rebuilt from the restored database afterwards.
        self.assertIn("Restore this copy?", source)
        self.assertIn("window.location.reload()", source)

        # An empty folder field must not be read as a request to reset the folder.
        self.assertIn('if (folder()) body.dir = folder();', source)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        for rule in (".backup-list", ".backup-row", ".backup-schedule"):
            self.assertIn(rule, css, f"{rule} is missing from the stylesheet")

    def test_only_the_content_column_scrolls(self) -> None:
        # The shell is a fixed frame: a document-level scrollbar drags the
        # sidebar along with the feed, which is what sticky could not prevent.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        shell = css[css.index("body {\n") : css.index(".sprite {")]
        self.assertIn("overflow: hidden", shell)

        sidebar = css[css.index(".sidebar {") : css.index(".nav-item span {")]
        self.assertNotIn("position: sticky", sidebar)
        self.assertIn("overflow-y: auto", sidebar)

        main = css[css.index(".main {\n") : css.index(".main-scroll {")]
        self.assertIn("min-height: 0", main)
        # The panel itself no longer scrolls: the shade layer that gives the frame
        # its depth has to stay put, and an absolutely positioned child of a scroll
        # container scrolls away with the content.
        self.assertNotIn("overflow-y: auto", main)
        scroller = css[css.index(".main-scroll {") : css.index(".main::after {")]
        self.assertIn("overflow-y: auto", scroller)
        self.assertIn("overscroll-behavior: contain", scroller)
        self.assertIn("body.modal-open .main-scroll { overflow: hidden; }", css)

        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        shell = html[html.index('<main class="main"') : html.index("</main>")]
        self.assertIn('<div class="main-scroll">', shell)
        self.assertIn('id="feed-sentinel"', shell)

    def test_statistics_sit_in_a_static_page_footer(self) -> None:
        # The counters used to hang off the bottom of the sidebar, where a feed
        # longer than one screen slid them out of view. They own a shell row now.
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("sidebar-foot", html)
        self.assertIn('id="app-footer"', html)
        footer = html[html.index('<footer class="footer"') : html.index("</footer>")]
        self.assertIn('id="footer-stats"', footer)

        source = self.modules()["main.js"]
        self.assertIn('document.getElementById("footer-stats")', source)
        self.assertIn("els.footer.hidden = !stats;", source)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        shell = css[css.index("body {\n") : css.index(".sprite {")]
        self.assertIn("grid-template-rows: auto minmax(0, 1fr) auto;", shell)
        self.assertIn('grid-template-areas: "sidebar topbar frame" "sidebar main frame" "sidebar footer frame";', shell)

        sidebar = css[css.index(".sidebar {") : css.index(".nav-item span {")]
        self.assertIn("grid-row: 1 / 4;", sidebar)
        self.assertNotIn(".sidebar-foot", css)

        bar = css[css.index(".footer {") : css.index(".footer-stats {")]
        self.assertIn("grid-area: footer;", bar)
        self.assertIn("min-height: var(--footer-height);", bar)
        # A bar that scrolls is just the feed with a different name.
        self.assertNotIn("overflow", bar)

        mobile = css[css.index("@media (max-width: 900px) {") : css.index(".viewer {\n    grid-template-columns")]
        self.assertIn('"topbar" "main" "footer"', mobile)

    def test_settings_entry_stays_at_the_bottom_of_the_sidebar(self) -> None:
        # Settings is not a library view: it leaves the primary list and is
        # pinned to the foot of the panel, which needs its own nav block.
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        primary = html[html.index('<nav class="nav" id="nav"') : html.index('id="nav-foot"')]
        self.assertNotIn('href="#/settings"', primary)
        self.assertIn('aria-label="Preferences"', html)

        foot = html[html.index('id="nav-foot"') : html.index("</aside>")]
        self.assertIn('href="#/settings"', foot)

    def test_the_menu_is_an_icon_rail(self) -> None:
        # The reference shots show a rail of icon tiles. Its colour is whatever
        # the theme paints, so the rail itself only ever names the token.
        # Labels leave the layout, never the markup, and a narrow screen swaps
        # the rail for a labelled drawer.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn("--sidebar-width: 78px;", css)

        rail = css[css.index(".sidebar {") : css.index(".nav-item span {")]
        self.assertIn("background: var(--rail-bg);", rail)
        self.assertIn("align-items: center;", rail)

        item = css[css.index(".nav-item {\n") : css.index(".nav-item .icon")]
        self.assertIn("width: var(--rail-tile);", item)
        self.assertIn("height: var(--rail-tile);", item)
        self.assertIn("border-radius: var(--rail-radius);", item)
        self.assertIn("color: var(--rail-fg);", item)
        # The open entry is not filled in: the rail stays flat.
        self.assertIn(".nav-item.is-active { color: var(--rail-fg-active); }", css)
        self.assertNotIn(".nav-item.is-active { background", css)
        self.assertNotIn(".nav-item.is-active .count", css)

        hidden = css[css.index(".nav-item span {") : css.index(".nav { display: flex")]
        self.assertIn("clip-path: inset(50%);", hidden)
        self.assertIn(".nav-item span", hidden)

        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('<a class="nav-item" href="#/" title="Home">', html)
        self.assertIn('title="Settings"', html)
        # A rail of icons carries no logo of its own: the plate above the
        # entries was decoration, and it pushed the first entry away from Home.
        self.assertNotIn('class="brand"', html)
        self.assertNotIn(".brand {", css)

        mobile = css[css.index("@media (max-width: 900px) {") : css.index(".viewer {\n    grid-template-columns")]
        self.assertIn("width: 246px;", mobile)
        self.assertIn("clip-path: none;", mobile)

    def test_the_feed_sits_inside_one_frame(self) -> None:
        # Rail, top panel and counters share one dark ground, closed on the right
        # by a narrow strip, so the feed reads as a light panel set into a frame.
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('<div class="frame" aria-hidden="true"></div>', html)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn("--frame-width: 16px;", css)

        shell = css[css.index("body {\n") : css.index(".sprite {")]
        self.assertIn("grid-template-columns: var(--sidebar-width) minmax(0, 1fr) var(--frame-width);", shell)
        self.assertIn('grid-template-areas: "sidebar topbar frame" "sidebar main frame" "sidebar footer frame";', shell)
        self.assertIn("background: var(--rail-bg);", shell)

        blocks = (
            (".sidebar {", ".nav-item span {"),
            (".topbar {", ".topbar-menu {"),
            (".footer {", ".footer-stats {"),
            (".frame {", ".topbar {"),
        )
        for start, end in blocks:
            block = css[css.index(start) : css.index(end)]
            self.assertIn("background: var(--rail-bg);", block, f"{start} must join the frame colour")
            # One colour all around: a hairline here only draws a seam in the
            # middle of the frame, which is what made the edges look painted over.
            self.assertNotIn("border", block, f"{start} must not draw a seam inside the frame")

        # Without seams the frame has to win on tone alone, which in the dark
        # theme means a ground darker than the feed panel.
        dark = css[css.index(':root[data-theme="dark"] {') : css.index("html, body {")]
        self.assertIn("--rail-bg: #0b0d10;", dark)

        panel = css[css.index(".main {\n") : css.index(".active-filter {")]
        self.assertIn("background: var(--bg);", panel)
        self.assertIn("border-radius: var(--panel-radius);", panel)

        # Only the controls inside the frame switch to dark colours; the dialogs
        # and panels in the feed keep the theme palette.
        self.assertIn('.topbar .chip[aria-pressed="true"] { background: var(--rail-brand);', css)
        self.assertIn('.chip[aria-pressed="true"] { background: var(--surface); color: var(--text); box-shadow: var(--shadow); }', css)

        mobile = css[css.index("@media (max-width: 900px) {") : css.index(".viewer {\n    grid-template-columns")]
        self.assertIn(".frame { display: none; }", mobile)

        source = self.modules()["main.js"]
        self.assertIn('els.sidebar.querySelectorAll(".nav-item")', source)
        self.assertIn("els.sidebar.querySelector(`[href=", source)
        self.assertIn('(route.name === "item" && href === "/")', source)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        block = css[css.index(".nav-foot {") : css.index(".nav-foot {") + 120]
        self.assertIn("margin-top: auto;", block)

    def test_the_feed_tiles_stay_compact(self) -> None:
        # A card always fills its masonry column, so the column target IS the
        # tile width: the feed divides its width into floor(width / target)
        # columns, capped by --max-columns. The thumbnail size setting cannot
        # make tiles smaller, which is why these numbers are guarded.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn("--column-target: 200px;", css)
        self.assertIn("--max-columns: 8;", css)
        self.assertIn(":root { --column-target: 180px; }", css)
        self.assertIn(":root { --gap: 9px; --column-target: 112px; --max-columns: 3; }", css)

        # A card is only as wide as its column, so the tile chrome has to stay
        # a small share of it.
        title = css[css.index(".card-title {") : css.index(".card-title span {")]
        self.assertIn("font-size: 0.84rem;", title)
        self.assertIn("padding: 8px 10px 9px;", title)

        # The fallbacks in the layout code mirror the tokens, and the title row
        # height added to every estimate matches the CSS above.
        source = self.modules()["feed.js"]
        self.assertIn('getPropertyValue("--column-target")) || 200;', source)
        self.assertIn('getPropertyValue("--max-columns")) || 8;', source)
        self.assertIn("const TITLE_HEIGHT = 34;", source)

    def test_the_chrome_is_grey_in_light_and_dark_in_dark(self) -> None:
        # The menu rail, top panel, footer and right strip share one tone, so
        # both themes have to define the whole rail palette: light grey over a
        # lighter feed panel, near black in the dark theme.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        light = css[css.index(':root,\n:root[data-theme="light"] {') : css.index(':root[data-theme="dark"] {')]
        dark = css[css.index(':root[data-theme="dark"] {') : css.index("html, body {")]

        tokens = (
            "--rail-bg",
            "--rail-border",
            "--rail-fg",
            "--rail-fg-active",
            "--rail-hover",
            "--rail-brand",
            "--rail-brand-fg",
            "--rail-field",
            "--rail-scheme",
        )
        for token in tokens:
            self.assertIn(f"{token}: ", light, f"{token} must be set by the light theme")
            self.assertIn(f"{token}: ", dark, f"{token} must be set by the dark theme")

        for colour in ("#e6e9ee", "#59626e", "#1b1f26", "#ffffff"):
            self.assertIn(colour, light)
        self.assertIn("--rail-scheme: light;", light)
        for colour in ("#0b0d10", "#97a0ad", "#f2f4f7", "#f7f5ef"):
            self.assertIn(colour, dark)
        self.assertIn("--rail-scheme: dark;", dark)

        # The frame has no border lines, so its edge only reads as a tone step:
        # both themes have to keep a visible step between the chrome and the feed
        # panel, otherwise the rounded inset edge of .main disappears into the menu.
        for name, block in (("light", light), ("dark", dark)):
            panel = self._luminance(block, "--bg")
            ground = self._luminance(block, "--rail-bg")
            self.assertLess(ground, panel, f"the {name} frame must sit below the feed panel")
            self.assertGreaterEqual(
                (panel + 0.05) / (ground + 0.05),
                1.1,
                f"the {name} frame needs a tone step against the feed panel",
            )

        rail_ground = self._luminance(light, "--rail-bg")
        for name in ("--rail-field", "--rail-brand"):
            value = self._token(light, name)
            self.assertTrue(value.startswith("#"), f"{name} must be a flat colour in the light theme")
            self.assertGreater(self._luminance(light, name), rail_ground, f"{name} must read as raised on the frame")

        # A dropdown in the frame has to follow the theme instead of forcing a
        # dark popup onto a grey panel.
        select = css[css.index(".topbar .select select {") : css.index(".topbar .button.ghost {")]
        self.assertIn("color-scheme: var(--rail-scheme);", select)
        self.assertNotIn("color-scheme: dark;", select)

    def test_the_feed_is_shaded_inside_its_own_edges(self) -> None:
        # The panels carry no seam lines, so something has to separate the frame
        # from the feed. A shadow on each panel cast onto the panel next to it and
        # drew a visible edge at every joint; one inset ring on the feed panel does
        # the same job with no joints, and it sits above the tiles so material
        # reads as passing under the frame.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        for start, end in (
            (".sidebar {", ".nav-item span {"),
            (".topbar {", ".topbar-menu {"),
            (".footer {", ".footer-stats {"),
            (".frame {", ".topbar {"),
        ):
            block = css[css.index(start) : css.index(end)]
            self.assertNotIn("box-shadow", block, f"{start} may not shade its neighbours")

        self.assertIn("--shade-blur: 56px;", css)
        self.assertIn("--shade-spread: 6px;", css)
        light = css[css.index(':root,\n:root[data-theme="light"] {') : css.index(':root[data-theme="dark"] {')]
        dark = css[css.index(':root[data-theme="dark"] {') : css.index("html, body {")]
        for name, block in (("light", light), ("dark", dark)):
            self.assertIn("--shade: ", block, f"the {name} theme must set the shade colour")

        overlay = css[css.index(".main::after {") : css.index(".active-filter {")]
        self.assertIn('content: "";', overlay)
        self.assertIn("position: absolute;", overlay)
        self.assertIn("inset: 0;", overlay)
        self.assertIn("pointer-events: none;", overlay)
        self.assertIn("box-shadow: inset 0 0 var(--shade-blur) var(--shade-spread) var(--shade);", overlay)
        # The ring has to outlive a hovered card and follow the rounded panel.
        self.assertIn("z-index: 3;", overlay)
        self.assertLess(int(css[css.index(".card:hover {") : css.index("@keyframes card-in")].split("z-index: ")[1].split(";")[0]), 3)
        self.assertIn("border-radius: var(--panel-radius);", overlay)

        # A drawer floats over the page, so it keeps a shadow of its own.
        mobile = css[css.index("@media (max-width: 900px) {") :]
        at = mobile.index(".sidebar {")
        self.assertIn("box-shadow: var(--shadow-strong);", mobile[at : mobile.index("}", at)])
        # A square panel needs a square ring, or the shade lifts off the corners.
        self.assertIn(".main::after { border-radius: 0; }", mobile)

    @staticmethod
    def _token(block: str, name: str) -> str:
        return block[block.index(f"{name}: ") + len(name) + 2 : block.index(";", block.index(f"{name}: "))].strip()

    @classmethod
    def _luminance(cls, block: str, name: str) -> float:
        hex_colour = cls._token(block, name)
        assert hex_colour.startswith("#") and len(hex_colour) == 7, name
        channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    def test_collapsed_upload_fields_stay_reachable(self) -> None:
        # The upload form is taller than the viewport, so a block that opens at
        # its bottom is invisible unless the dialog fits the screen and the new
        # section is scrolled into view.
        source = self.modules()["upload.js"]
        self.assertRegex(source, r"scrollIntoView\(\{[^}]*block:\s\"nearest\"")

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".modal:has(.modal-scroll)", css)
        self.assertIn("grid-template-rows: auto minmax(0, 1fr) auto", css)
        self.assertIn(".modal-root { align-items: safe center; }", css)

    def test_feed_filters_reach_the_items_endpoint(self) -> None:
        # All/Images/Videos, search and sort travel as a query string. The plain
        # feed takes that string as its first argument while group/tag endpoints
        # take an id first: mixing the signatures silently drops every filter.
        source = self.modules()["feed.js"]
        self.assertRegex(source, r"api\.items\(params\)", "the feed must pass its query string to /api/items")
        self.assertNotIn("api.items(context.id", source)

        sent = set(re.findall(r'params\.set\("([a-z_]+)"', source))
        self.assertTrue({"type", "sort", "q", "limit", "offset"} <= sent, sent)

        endpoint = (Path(__file__).resolve().parents[1] / "app" / "api" / "items.py").read_text(encoding="utf-8")
        understood = set(re.findall(r'request\.(?:query|int_query|query_list)\("([a-z_]+)"', endpoint))
        for name in sorted(sent):
            self.assertIn(name, understood, f"the feed sends ?{name}= but the items endpoint ignores it")

        for scope in ("groupItems", "tagItems"):
            self.assertRegex(source, rf"api\.{scope}\(context\.id, params\)")

    def test_home_page_groups_are_curated_from_the_settings(self) -> None:
        # The home feed shows only the ticked groups; an empty selection means an
        # empty home page, and Favorites steps outside the curation with ?home=all.
        panels = self.modules()["panels.js"]
        self.assertIn('body.append(el("div", { class: "settings-grid" }, [appearanceCard, libraryCard,', panels)
        self.assertIn('await api.groups("limit=500&sort=name")', panels)
        self.assertIn("api.saveSettings({ home_group_ids: chosen })", panels)
        self.assertIn('el("div", { class: "home-list" })', panels)
        self.assertIn("emit(EVENTS.requestReload, {})", panels)

        feed = self.modules()["feed.js"]
        self.assertIn('params.set("home", "all")', feed)
        self.assertIn("state.settings.home_group_ids", feed)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        for selector in (".home-list {", ".home-row {", ".home-name {"):
            self.assertIn(selector, css, f"{selector} is missing from the stylesheet")

        endpoint = (Path(__file__).resolve().parents[1] / "app" / "api" / "system.py").read_text(encoding="utf-8")
        self.assertIn("home_group_ids", endpoint)

    def test_materials_without_a_group_stay_reachable(self) -> None:
        # The home page is curated by group and the Groups page lists groups, so a
        # material that was never filed would be invisible: it gets a tile, a route
        # and a feed filter of its own.
        self.assertIn(r'{ name: "ungrouped", pattern: /^\/groups\/none\/?$/ }', self.modules()["router.js"])

        panels = self.modules()["panels.js"]
        self.assertIn("function ungroupedTile(materials)", panels)
        self.assertIn('navigate("/groups/none")', panels)
        self.assertIn("ungroupedTile(stats.ungrouped)", panels)

        feed = self.modules()["feed.js"]
        self.assertIn('params.set("no_group", "1")', feed)
        self.assertIn('scope === "ungrouped"', feed)

        main = self.modules()["main.js"]
        self.assertIn('openFeed({ scope: "ungrouped", id: null }, "ungrouped")', main)

        endpoint = (Path(__file__).resolve().parents[1] / "app" / "api" / "items.py").read_text(encoding="utf-8")
        self.assertIn('request.query("no_group")', endpoint)
        system = (Path(__file__).resolve().parents[1] / "app" / "api" / "system.py").read_text(encoding="utf-8")
        self.assertIn('"ungrouped":', system)

    def test_upload_form_keeps_only_the_core_fields_up_front(self) -> None:
        # The form is meant to ask for two prompts and a group; the remaining
        # inputs live in a collapsed block so a quick drop stays a two-field job.
        source = self.modules()["upload.js"]
        core = source[source.index('el("div", { class: "form-grid" }') : source.index('class: "advanced-head"')]
        self.assertIn("fields.prompt.wrap", core)
        self.assertIn("fields.negative_prompt.wrap", core)
        self.assertIn("groupField", core)

        advanced = source[source.index('class: "form-grid", id: "upload-advanced"') : source.index("session.root.append(")]
        self.assertTrue(advanced)
        for secondary in ("fields.description.wrap", "tagFieldWrap", "fields.model_name.wrap", "fields.seed.wrap", "fields.extra_parameters.wrap", "favorite.wrap"):
            self.assertIn(secondary, advanced, f"{secondary} belongs to the collapsed block")
            self.assertNotIn(secondary, core, f"{secondary} must not sit in the core grid")
        self.assertIn("advancedGrid.hidden = true", source)
        self.assertIn('"aria-expanded"', source)
        self.assertIn("session.advancedNote", source)

    def test_batch_adding_keeps_each_file_parameters(self) -> None:
        # A single form serves the whole upload queue. Copying file A's metadata
        # into it must not push those values onto file B when the queue is saved:
        # only what the user typed by hand is shared, the rest is filled per file.
        source = self.modules()["upload.js"]
        self.assertIn("touched: new Set()", source)
        self.assertIn('field.input.addEventListener("input", () => session.touched.add(key))', source)
        self.assertIn(
            'const value = (key) => (session.touched.has(key) ? session.controls[key].value.trim() : "");',
            source,
        )
        self.assertNotIn("const value = (key) => session.controls[key].value.trim();", source)
        self.assertIn("if (pendingCount(session) > 1) dropAutoFilled(session);", source)
        self.assertIn("const single = pendingCount(session) <= 1;", source)

        hint = re.search(r'const BATCH_HINT = "([^"]+)"', source)
        self.assertIsNotNone(hint, "the form must explain that parameters stay per file")
        self.assertIn("each file's own parameters", hint.group(1))

    def test_the_settings_page_can_clear_the_library(self) -> None:
        # A purge is the one mutation that can empty everything, so the client and
        # the server must agree on the shape of the request, and a full wipe has to
        # be typed rather than merely clicked.
        api = self.modules()["api.js"]
        self.assertIn('clearLibrary: (values) => request("POST", "/api/library/clear", { body: values })', api)

        panels = self.modules()["panels.js"]
        self.assertIn("function clearCard()", panels)
        self.assertIn("serverCard, homeCard, clearCard(), backupsCard()", panels)
        self.assertIn('addRow("No group", stats.ungrouped, ["none"])', panels)
        self.assertIn("{ group_ids: picked.flatMap((row) => row.ids), backup: copyFirst.checked }", panels)
        self.assertIn("{ all: true, backup: copyFirst.checked }", panels)
        self.assertIn('confirmWord: "clear"', panels)
        self.assertIn("action.disabled = unlock.value.trim().toLowerCase() !== confirmWord;", panels)

        endpoint = (Path(__file__).resolve().parents[1] / "app" / "api" / "library.py").read_text(encoding="utf-8")
        self.assertIn('app.router.add("POST", "/api/library/clear", clear_library)', endpoint)
        self.assertIn('"none"', endpoint)
        app = (Path(__file__).resolve().parents[1] / "app" / "app.py").read_text(encoding="utf-8")
        self.assertIn("library_api.register(self)", app)

    def test_settings_cards_fill_the_rows_in_order(self) -> None:
        # Four compact cards share the first row edge to edge, and every card that
        # owns a list (home groups, clear, backups) spans the whole row itself.
        panels = self.modules()["panels.js"]
        self.assertIn(
            'body.append(el("div", { class: "settings-grid" }, [appearanceCard, libraryCard, storageCard, serverCard, homeCard, clearCard(), backupsCard()]));',
            panels,
        )
        for title in ("Home page", "Clear library", "Backups"):
            self.assertIn(f'{{ class: "card-block wide" }}, [el("h3", {{ text: "{title}" }})', panels)
        for title in ("Storage", "Server"):
            self.assertIn(f'{{ class: "card-block" }}, [el("h3", {{ text: "{title}" }})', panels)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".settings-grid { display: grid; gap: 18px; grid-template-columns: repeat(4, minmax(0, 1fr)); }", css)
        self.assertIn(".settings-grid > .card-block.wide { grid-column: 1 / -1; }", css)
        self.assertIn(".settings-grid > .card-block.wide .home-list { grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); }", css)
        self.assertIn(".settings-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }", css)
        self.assertIn(".settings-grid { grid-template-columns: minmax(0, 1fr); }", css)

    def test_the_dialog_content_is_an_inset_card(self) -> None:
        # A frame drawn as an inset shadow leaves the content corners square, and a
        # title row painted over that frame shows a stripe of the card colour where
        # it crosses the wall. The wall is the container's own background and the
        # content sits on a card inset by --dialog-frame, like .main on the page.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        for selector in (".modal {\n", ".login {\n"):
            block = css[css.index(selector) : css.index("}", css.index(selector))]
            self.assertIn("background: var(--rail-bg);", block, f"{selector} must be the wall")
            self.assertIn("border-radius: var(--panel-radius);", block)
            self.assertIn("border: 0;", block)
            self.assertIn("box-shadow: var(--shadow-strong);", block)
            self.assertIn("padding: 0 var(--dialog-frame) var(--dialog-frame);", block)
            self.assertNotIn("inset 0 0 0", block)

        at = css.index(".modal > .modal-body,\n.modal > .modal-scroll,\n.login > .modal-body {")
        card = css[at : css.index("}", at)]
        self.assertIn("background: var(--bg-elevated);", card)
        self.assertIn("border-radius: var(--dialog-inner-radius);", card)
        self.assertIn("padding: var(--modal-pad);", card)
        # Rows around the card are wall, so their text clears the frame width.
        self.assertIn(
            ".modal > .modal-head:first-child,\n"
            ".modal > .modal-actions:last-child,\n"
            ".login > h2:first-child { padding: 12px var(--modal-pad); }",
            css,
        )
        # No hairline strokes are left inside a dialog panel.
        self.assertNotIn("border-top: 1px solid var(--border); }", css)

    def test_every_dialog_hands_over_one_content_block(self) -> None:
        # The card is a real element now, so every builder has to pass its fields
        # as one block: loose children would end up painted on the wall itself.
        modules = self.modules()
        joined = "\n".join(modules[name] for name in ("main.js", "panels.js", "upload.js", "viewer.js", "setup.js"))
        roots = (
            joined.count('{ class: "modal"')
            + joined.count('{ class: "modal ')
            + joined.count('{ class: "login"')
        )
        bodies = joined.count('class: "modal-body"') + joined.count('class: "modal-scroll')
        self.assertEqual(11, roots)
        self.assertEqual(roots, bodies)
        # The cover of the group dialog joins the card, not the wall.
        self.assertIn("body.insertBefore(coverSection(), errorEl)", joined)
        self.assertNotIn("node.insertBefore(coverSection()", joined)

    def test_the_first_run_window_answers_for_the_instance(self) -> None:
        # An unconfigured instance serves one window and nothing else, so the shell
        # has to open that window instead of an empty feed or a sign-in form it
        # cannot satisfy. The fields are the ones POST /api/setup reads (spec §14).
        modules = self.modules()
        boot = modules["main.js"]
        self.assertIn("session.setup_required", boot)
        self.assertIn("openSetup()", boot)

        # A window with nothing behind it must not be dismissed by Escape.
        at = boot.index('if (event.key === "Escape")')
        self.assertIn("isSetupOpen()", boot[at : at + 400])

        window = modules["setup.js"]
        sent = window[window.index("async function submitAnswers") :]
        for field in (
            "username",
            "password",
            "password_confirm",
            "auth_enabled",
            "data_dir",
            "backup_dir",
            "backup_auto_enabled",
            "backup_time",
            "backup_keep",
            "items_per_page",
            "thumbnail_max_edge",
            "host",
            "port",
        ):
            self.assertIn(field, sent, f"the window never sends {field}")
        self.assertIn("api.saveSetup(values)", sent)
        self.assertIn("api.setupStatus()", window, "the window starts from what the server suggests")
        self.assertIn("dismissible: false", window)
        self.assertIn('class: "modal setup"', window, "the window is framed like every other dialog")

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".setup-body {", css)
        # A time input is a control like any other: same radius, same height.
        self.assertIn('.field input[type="time"],', css)

    def test_the_backdrop_belongs_to_the_chrome(self) -> None:
        # A neutral black scrim around a framed dialog reads like a screenshot of
        # another app, so the backdrop carries the chrome tint. It is its own
        # token because --overlay is also the surface of badges and the stage bar.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        light = css[css.index(':root,\n:root[data-theme="light"] {') : css.index(':root[data-theme="dark"] {')]
        dark = css[css.index(':root[data-theme="dark"] {') : css.index("html, body {")]
        self.assertIn("--scrim: ", light)
        self.assertIn("--scrim: ", dark)

        at = css.index(".modal-root {")
        root = css[at : css.index("}", at)]
        self.assertIn("background: var(--scrim);", root)
        # The mobile drawer dim is the same backdrop, not a second recipe.
        at = css.index("body.nav-open::after {")
        drawer = css[at : css.index("}", at)]
        self.assertIn("background: var(--scrim);", drawer)

    def test_the_viewer_is_framed_like_the_page(self) -> None:
        # The app is a strip of chrome around a rounded content panel. The viewer
        # used to be one flat surface with a hairline, which made it read as a
        # different product; now the shell is chrome and each half of the dialog
        # carries the panel surface and the corners that close it.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn("--dialog-frame: 10px;", css)
        self.assertIn("--dialog-inner-radius: calc(var(--panel-radius) - var(--dialog-frame));", css)
        # The viewer carries its own inset: the wall, the gutter between the halves
        # and the gap around the parameter card are one number, so the image and the
        # card sit equally far from the edge of the dialog.
        self.assertIn("--viewer-frame: 20px;", css)
        self.assertIn("--viewer-radius: calc(var(--viewer-frame) + var(--dialog-inner-radius));", css)

        viewer = css[css.index(".viewer {\n") : css.index(".viewer-stage {")]
        self.assertIn("background: var(--rail-bg);", viewer)
        self.assertIn("padding: var(--viewer-frame);", viewer)
        self.assertIn("border-radius: var(--viewer-radius);", viewer)
        # The halves are separated by a strip of the wall, not by a drawn line.
        self.assertIn("gap: var(--viewer-frame);", viewer)
        self.assertNotIn("border: 1px solid", viewer)
        self.assertNotIn("--dialog-frame", viewer)

        stage = css[css.index(".viewer-stage {") : css.index(".viewer-stage-scroll {")]
        self.assertIn("border-radius: var(--dialog-inner-radius);", stage)

        side = css[css.index(".viewer-side {\n") : css.index(".viewer-head {")]
        self.assertIn("background: var(--rail-bg);", side)
        self.assertIn("border-radius: var(--dialog-inner-radius);", side)
        # A second inset here would push the card further from the edge than the
        # image, so the half itself stays flush with the shell.
        self.assertIn("padding: 0;", side)
        self.assertNotIn("border-left", side)

        # The parameters are a card inset in that wall, which is what rounds the
        # corners of the block next to the title.
        head = css[css.index(".viewer-head {") : css.index(".viewer-head h2")]
        self.assertNotIn("background:", head)
        self.assertIn("padding: 12px calc(var(--viewer-frame) + 14px);", head)
        body = css[css.index(".viewer-body {") : css.index(".viewer-section {")]
        self.assertIn("background: var(--bg-elevated);", body)
        self.assertIn("border-radius: var(--dialog-inner-radius);", body)

        # Stacked, the same gutter runs across, so no seam reappears.
        mobile = css[css.index("@media (max-width: 900px) {") :]
        at = mobile.index(".viewer-side {")
        self.assertNotIn("border-top", mobile[at : mobile.index("}", at)])

    def test_viewer_media_fits_the_stage_and_only_the_side_scrolls(self) -> None:
        # Auto grid rows let the parameter panel size the only row, so
        # `overflow: hidden` clipped both columns: tall media ran out of the
        # dialog and the panel had nothing left to scroll in.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        viewer = css[css.index(".viewer {\n") : css.index(".viewer-stage {")]
        self.assertIn("grid-template-rows: minmax(0, 1fr)", viewer)
        # A definite height is what makes the percentage caps on media resolve.
        self.assertIn("height: min(var(--viewer-height-dvh), calc(100dvh - 36px));", viewer)

        stage = css[css.index(".viewer-stage {") : css.index(".viewer-stage-bar {")]
        track = stage[: stage.index(".viewer-stage img")]
        # An auto track sizes to the intrinsic image height, which turns the
        # percentage cap into a no-op and clips portrait media instead of fitting.
        self.assertIn("grid-template-columns: minmax(0, 1fr);", track)
        self.assertIn("grid-template-rows: minmax(0, 1fr);", track)
        media = stage[stage.index(".viewer-stage img") : stage.index(".viewer-stage.is-zoomed")]
        zoom = stage[stage.index(".viewer-stage.is-zoomed") :]
        self.assertIn(".viewer-stage.is-zoomed .viewer-stage-scroll {", zoom)
        self.assertNotIn(".viewer-stage.is-zoomed {", css)
        self.assertIn("overflow: auto;", zoom)
        self.assertIn("align-items: start;", zoom)
        self.assertIn("justify-items: start;", zoom)
        self.assertIn("max-width: 100%;", media)
        self.assertIn("max-height: 100%;", media)
        self.assertIn("width: auto;", media)
        self.assertNotIn("max-height: 94vh", stage)
        self.assertNotIn("max-height: 55vh", css)
        self.assertIn("overflow: hidden;", track)

        side = css[css.index(".viewer-side {") : css.index(".viewer-head {")]
        self.assertIn("min-height: 0", side)

        body = css[css.index(".viewer-body {") : css.index(".viewer-section {")]
        self.assertIn("flex: 1", body)
        self.assertIn("min-height: 0", body)
        self.assertIn("overflow: auto", body)

    def test_stage_controls_stay_put_while_zoomed(self) -> None:
        # An absolutely positioned overlay inside the scrolling box travels with
        # the zoomed media, so the nav/zoom/download bar drifts off the stage.
        source = self.modules()["viewer.js"]
        self.assertIn('const scroll = el("div", { class: "viewer-stage-scroll" })', source)
        for tag in ("image", "video"):
            self.assertIn(f"scroll.append({tag});", source)
            self.assertNotIn(f"stage.append({tag});", source)
        self.assertIn("stage.append(scroll);", source)
        bar = source[source.index('el("div", { class: "viewer-stage-bar" }') :]
        self.assertIn("return stage;", bar)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        stage = css[css.index(".viewer-stage {") : css.index(".viewer-stage img")]
        self.assertIn("overflow: hidden;", stage)
        bar = css[css.index(".viewer-stage-bar {") : css.index(".viewer-stage-bar .icon-button")]
        self.assertIn("position: absolute;", bar)

    def test_the_viewer_hands_over_the_stored_comfyui_graph(self) -> None:
        # ComfyUI keeps its whole workflow inside the exported file. The detail
        # payload only says the graph exists and how big it is, so the block shows
        # up exactly where a copy or a download is possible, and the text itself is
        # fetched unchanged instead of being parsed and rewritten.
        viewer = self.modules()["viewer.js"]
        self.assertIn("function workflowSection", viewer)
        self.assertIn("workflowSection(item)", viewer)
        self.assertIn("if (!stored) return null;", viewer)
        self.assertIn("api.workflowText(", viewer)
        self.assertIn("/workflow?download=1", viewer)

        # Copying has one place: the labelled button. A second icon in the block
        # header would offer the same action twice without saying anything new.
        section = viewer[viewer.index("function workflowSection") : viewer.index("async function copyWorkflow")]
        self.assertIn('el("header", {}, [el("h3", { text: label })])', section)
        self.assertEqual(1, section.count("copyWorkflow(item)"))

        api = self.modules()["api.js"]
        self.assertIn('workflowText: (id) => request("GET", `/api/items/${id}/workflow`, { raw: true })', api)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".prompt-block p {", css)

    def test_zoomed_media_can_be_dragged_around(self) -> None:
        # A zoomed image usually overflows one axis only, so its scrollbars
        # cannot reach the rest of it: a left-button drag pans both axes.
        source = self.modules()["viewer.js"]
        for event in ("pointerdown", "pointermove", "pointerup", "pointercancel"):
            self.assertIn(f'scroll.addEventListener("{event}"', source)
        self.assertIn("scroll.scrollLeft = gesture.left - dx;", source)
        self.assertIn("scroll.scrollTop = gesture.top - dy;", source)
        self.assertIn('stage.classList.add("is-panning")', source)
        self.assertIn('stage.classList.remove("is-panning")', source)
        self.assertIn("if (pan.consumeDrag()) return;", source)
        self.assertIn('draggable: "false"', source)
        self.assertRegex(source, r"if \(!zoomed\) \{[\s\S]{0,160}scrollLeft = 0;")

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        zoom = css[css.index(".viewer-stage.is-zoomed .viewer-stage-scroll {") : css.index(".viewer-stage.is-zoomed img")]
        self.assertIn("overflow: auto;", zoom)
        self.assertIn("touch-action: none;", zoom)
        panning = css[css.index(".viewer-stage.is-panning {") : css.index(".viewer-stage.is-panning img")]
        self.assertIn("user-select: none;", panning)
        self.assertIn("cursor: grabbing;", panning)

    def test_the_viewer_halves_are_equal_and_bounded(self) -> None:
        # The viewer is wide enough that the parameter card matches the image,
        # which is what makes a long prompt readable; the upload dialog keeps the
        # narrower footprint it was shrunk to, and both stay capped by the window.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn("--viewer-width: 1280px;", css)
        viewer = css[css.index(".viewer {") : css.index(".viewer-stage {")]
        self.assertIn("grid-template-columns: minmax(0, 1fr) minmax(360px, 1fr);", viewer)
        self.assertIn(".upload-modal { width: min(100%, 570px); }", css)
        self.assertIn("--dialog-height-dvh: calc((100dvh - 36px) * 0.75);", css)
        self.assertNotIn("width: min(100%, 1420px);", css)
        self.assertNotIn("width: min(100%, 760px);", css)
        self.assertNotIn("minmax(0, 1.4fr)", css)

    def test_the_viewer_describes_the_file_and_folds_the_run(self) -> None:
        # One ComfyUI run can dump dozens of keys into extra_parameters. The card
        # answers what the file is; how it was generated — seed, steps, CFG, the
        # sampler, its scheduler under either spelling, and every key under
        # "sampler." — folds behind one control, since a double sampler alone
        # produces eight of them.
        viewer = self.modules()["viewer.js"]
        self.assertIn("const LORA_KEYS =", viewer)
        self.assertIn("const SAMPLING_PREFIX = \"sampler.\";", viewer)
        self.assertIn('const SCHEDULER_HINTS = ["schedu", "shedu"];', viewer)
        self.assertIn("const sampling = rest.filter(([key]) => isSamplingKey(key) && !isSchedulerKey(key));", viewer)
        self.assertIn("const others = rest.filter(([key]) => !isSamplingKey(key) && !isSchedulerKey(key));", viewer)
        self.assertIn('if (lora) rows.push(["LoRA", lora]);', viewer)
        self.assertIn('foldSection("Sampling parameters", run)', viewer)
        self.assertIn('foldSection("Extra parameters", others)', viewer)
        self.assertNotIn('text: "Extra parameters"', viewer)

        folded = viewer[viewer.index("const run = [];") : viewer.index("const blocks = [definitionList(rows)];")]
        for needle in (
            'run.push(["Seed", String(item.seed)]);',
            'run.push(["Steps", String(item.steps)]);',
            'run.push(["CFG scale", String(item.cfg_scale)]);',
            'run.push(["Sampler", item.sampler]);',
            "run.push(...schedulerRows(schedulers));",
            "run.push(...sampling);",
        ):
            self.assertIn(needle, folded)
        sampler_at = folded.index('run.push(["Sampler"')
        scheduler_at = folded.index("run.push(...schedulerRows(schedulers));")
        self.assertLess(sampler_at, scheduler_at, "the scheduler reads next to the sampler")
        self.assertIn("Scheduler ${digits[0]}", viewer)

        # nothing of the run stays inline, and nothing is shown inline on a limit
        for needle in ('rows.push(["Seed"', 'rows.push(["Steps"', 'rows.push(["Sampler"', "INLINE_SAMPLING_LIMIT"):
            self.assertNotIn(needle, viewer)

        fold = viewer[viewer.index("function foldSection") : viewer.index("function metaSection")]
        self.assertIn('"aria-expanded": "false"', fold)
        self.assertIn('"aria-controls": id', fold)
        self.assertIn("list.hidden = true;", fold)
        self.assertIn('class: "button small ghost advanced-toggle"', fold)

        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".meta-stack { display: grid; gap: 10px; }", css)
        self.assertIn(".meta-fold { display: grid; gap: 6px; }", css)
        self.assertIn(".meta-fold .advanced-toggle { justify-self: start; }", css)

    def test_topbar_controls_share_one_height_and_radius(self) -> None:
        # Search, sort, filters and the action buttons sat on different heights
        # and radii, which made the panel row look assembled from three toolkits.
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        self.assertIn("--control-height: 38px;", css)
        self.assertIn("--control-radius: 999px;", css)

        shape = css[css.index("The sort chips define") : css.index("The Add control is icon-only")]
        for selector in (
            ".topbar-menu.icon-button",
            ".topbar-actions .icon-button",
            ".filters .button",
            ".search",
            ".segmented",
            ".select select",
        ):
            self.assertIn(selector, shape, f"{selector} must join the shared shape rule")
        self.assertIn("height: var(--control-height);", shape)
        self.assertIn("border-radius: var(--control-radius);", shape)

        # The Add control is icon-only: a square of the same height, no label.
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        add = html[html.index('<button class="button primary" id="add-button"') : html.index("</button>", html.index('id="add-button"'))]
        self.assertIn('aria-label="Add material"', add)
        self.assertNotIn("<span>", add)
        self.assertIn("width: var(--control-height);", css)

    def test_form_controls_echo_the_topbar_shape(self) -> None:
        css = (WEB_DIR / "styles" / "app.css").read_text(encoding="utf-8")
        selectors = [
            '.field input[type="text"],',
            ".chip-input {",
            ".panel-search,\n.panel-select {",
            '.upload-item input[type="text"] {',
            "\n.button {",
            "\n.icon-button {",
        ]
        for block in selectors:
            body = css[css.index(block) : css.index("}", css.index(block))]
            self.assertIn("border-radius: var(--control-radius);", body, f"{block} keeps its own radius")

        textarea = css[css.index(".field textarea {") : css.index(".field input:focus")]
        self.assertIn("border-radius: var(--control-radius-tall);", textarea)
        self.assertIn("min-height: 92px", textarea)

        field = css[css.index('.field input[type="text"],') : css.index(".field textarea {")]
        self.assertIn("min-height: var(--control-height);", field)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
