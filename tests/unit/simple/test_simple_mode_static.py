"""简易模式的页面约定：藏对东西、面板铺满、留得下回专业模式的路。"""
import re
import unittest

from tsov.webapp import config

STATIC = config.STATIC_DIR


def _tag(html: str, element_id: str) -> str:
    found = re.search(r'<[^>]*\bid="' + re.escape(element_id) + r'"[^>]*>', html)
    assert found, element_id
    return found.group(0)


class SimpleModeStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")

    def test_professional_controls_are_hidden_but_the_way_back_is_not(self):
        for element_id in ("btn-simple", "btn-keys", "save-state", "set-locations-group"):
            self.assertIn("pro-only", _tag(self.html, element_id), element_id)
        for group in ("transport", "metro-group", "editor-group"):
            self.assertRegex(self.html, rf'class="group {group} pro-only"')
        for element_id in ("btn-mode", "btn-theme", "btn-menu-set", "project-select", "set-llm-status"):
            self.assertNotIn("pro-only", _tag(self.html, element_id), element_id)

    def test_every_region_is_pinned_to_the_single_column(self):
        # 少写一个 grid-column，浏览器会自动排成两列，整页缩到左上角
        for region in ("topbar", "layout", "dock", "statusbar", "dlg-simple"):
            rule = re.search(r'body\[data-mode="simple"\] #' + region + r" \{([^}]*)\}", self.css)
            self.assertIsNotNone(rule, region)
            self.assertIn("grid-column: 1", rule.group(1), region)


if __name__ == "__main__":
    unittest.main()
